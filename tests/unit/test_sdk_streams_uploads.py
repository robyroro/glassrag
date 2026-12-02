"""Multipart parts, the incremental SSE parser and the query stream state."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from rag_engine.client._sse import ServerEvent, SseParser
from rag_engine.client._stream import StreamState
from rag_engine.client._uploads import multipart
from rag_engine.client.errors import StreamError


def test_parts_from_paths_tuples_and_open_files(tmp_path: Path) -> None:
    path = tmp_path / "errors.md"
    path.write_bytes(b"# Errors")
    named = io.BytesIO(b"a,b")
    named.name = str(tmp_path / "table.csv")
    files = [("files", path), ("files", ("notes.unknownext", b"hi")), ("files", named)]
    with multipart(files) as parts:
        names = [(field, name) for field, (name, _content, _kind) in parts]
        kinds = [kind for _field, (_name, _content, kind) in parts]
        opened = parts[0][1][1]
        assert not opened.closed  # type: ignore[union-attr]
    assert names == [("files", "errors.md"), ("files", "notes.unknownext"), ("files", "table.csv")]
    # Types come from the platform's MIME table; the server picks the parser by extension.
    assert kinds[1] == "application/octet-stream"
    assert opened.closed  # type: ignore[union-attr]
    assert not named.closed  # the caller's file stays open


def test_bytes_and_nameless_files_are_refused(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="pass \\(name, data\\)"), multipart([("files", b"x")]):
        pass
    with pytest.raises(ValueError, match="needs a name"), multipart([("files", io.BytesIO(b"x"))]):
        pass


def test_paths_opened_before_a_refusal_are_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "a.md"
    path.write_bytes(b"a")
    handles: list[io.BufferedReader] = []
    real_open = Path.open

    def spy(self: Path, *args: object, **kwargs: object) -> io.BufferedReader:
        handle = real_open(self, *args, **kwargs)  # type: ignore[call-overload]
        handles.append(handle)
        return handle  # type: ignore[no-any-return]

    monkeypatch.setattr(Path, "open", spy)
    with pytest.raises(TypeError), multipart([("files", path), ("files", b"raw")]):
        pass
    assert len(handles) == 1 and handles[0].closed


def test_sse_events_split_across_chunks() -> None:
    parser = SseParser()
    chunks = [
        "event: re",
        'trieval\ndata: {"a"',
        ": 1}\n",
        "\n: comment\n\nevent: delta\r",
        '\ndata: "x"\n\n',
    ]
    events = [event for chunk in chunks for event in parser.feed(chunk)]
    assert events == [ServerEvent("retrieval", '{"a": 1}'), ServerEvent("delta", '"x"')]


def test_sse_multiline_data_and_defaults() -> None:
    parser = SseParser()
    events = parser.feed("data: one\ndata:two\nid: 7\nretry: 10\n\n\n")
    assert events == [ServerEvent("message", "one\ntwo")]


def _event(kind: str, data: object) -> ServerEvent:
    return ServerEvent(kind, json.dumps(data))


def test_stream_state_collects_text_and_reports_errors_with_it() -> None:
    state = StreamState("r1")
    first = state.handle(_event("delta", "Hel"))
    assert first is not None and (first.type, first.data) == ("delta", "Hel")
    state.handle(_event("delta", "lo"))
    assert state.handle(_event("progress", {})) is None  # unknown events are skipped
    with pytest.raises(StreamError) as caught:
        state.handle(
            _event("error", {"code": "generation_error", "message": "the model timed out"})
        )
    error = caught.value
    assert (error.code, error.message, error.text, error.request_id) == (
        "generation_error",
        "the model timed out",
        "Hello",
        "r1",
    )


def test_a_stream_without_its_answer_is_incomplete() -> None:
    state = StreamState(None)
    state.handle(_event("delta", "partial"))
    with pytest.raises(StreamError) as caught:
        state.finish()
    assert caught.value.code == "stream_incomplete" and caught.value.text == "partial"
    with pytest.raises(StreamError) as invalid:
        state.handle(ServerEvent("delta", "not json"))
    assert invalid.value.code == "invalid_event"
