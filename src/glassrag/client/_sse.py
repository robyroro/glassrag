"""Incremental parser for ``text/event-stream`` (the WHATWG server-sent events format)."""

from __future__ import annotations

import re
from dataclasses import dataclass

_LINE_END = re.compile(r"\r\n|\r|\n")


@dataclass(frozen=True)
class ServerEvent:
    event: str
    data: str


class SseParser:
    """Feed decoded text as it arrives; complete events come back in order.

    ``id`` and ``retry`` fields and comment lines are ignored. An event left incomplete when
    the stream ends is dropped, as the format specifies.
    """

    def __init__(self) -> None:
        self._buffer = ""
        self._event = ""
        self._data: list[str] = []

    def feed(self, text: str) -> list[ServerEvent]:
        data = self._buffer + text
        # A trailing "\r" may be the first half of "\r\n"; keep it for the next chunk.
        hold = data.endswith("\r")
        if hold:
            data = data[:-1]
        lines = _LINE_END.split(data)
        self._buffer = lines.pop() + ("\r" if hold else "")
        events: list[ServerEvent] = []
        for line in lines:
            event = self._line(line)
            if event is not None:
                events.append(event)
        return events

    def _line(self, line: str) -> ServerEvent | None:
        if line == "":
            if not self._data:
                self._event = ""
                return None
            event = ServerEvent(self._event or "message", "\n".join(self._data))
            self._event, self._data = "", []
            return event
        if line.startswith(":"):
            return None
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "event":
            self._event = value
        elif name == "data":
            self._data.append(value)
        return None
