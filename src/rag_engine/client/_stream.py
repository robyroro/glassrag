"""Turn the server's query events into QueryEvents, and failures into StreamError."""

from __future__ import annotations

import json
from typing import Any, Literal, cast

from rag_engine.client._sse import ServerEvent
from rag_engine.client.errors import StreamError
from rag_engine.core.models import Answer, AssembledContext, QueryEvent, RetrievalResult

EventType = Literal["retrieval", "context", "delta", "answer"]


class StreamState:
    """What a query stream has delivered so far; shared by the sync and async clients."""

    def __init__(self, request_id: str | None) -> None:
        self.request_id = request_id
        self.retrieval: RetrievalResult | None = None
        self.context: AssembledContext | None = None
        self.answer: Answer | None = None
        self._text: list[str] = []

    @property
    def text(self) -> str:
        return "".join(self._text)

    def handle(self, event: ServerEvent) -> QueryEvent | None:
        """Parse one server event; None for event types this client does not know."""
        if event.event == "error":
            payload = self._loads(event.data)
            body = payload if isinstance(payload, dict) else {}
            raise self.error(
                str(body.get("code") or "stream_error"), str(body.get("message") or event.data)
            )
        value: Any
        if event.event == "retrieval":
            self.retrieval = RetrievalResult.model_validate(self._loads(event.data), extra="ignore")
            value = self.retrieval
        elif event.event == "context":
            self.context = AssembledContext.model_validate(self._loads(event.data), extra="ignore")
            value = self.context
        elif event.event == "delta":
            value = str(self._loads(event.data))
            self._text.append(value)
        elif event.event == "answer":
            self.answer = Answer.model_validate(self._loads(event.data), extra="ignore")
            value = self.answer
        else:
            return None
        return QueryEvent(cast(EventType, event.event), value)

    def error(self, code: str, message: str) -> StreamError:
        return StreamError(
            code,
            message,
            request_id=self.request_id,
            retrieval=self.retrieval,
            context=self.context,
            text=self.text,
        )

    def finish(self) -> Answer:
        if self.answer is None:
            raise self.error("stream_incomplete", "the stream ended before the final answer")
        return self.answer

    def _loads(self, data: str) -> Any:
        try:
            return json.loads(data)
        except ValueError as exc:
            raise self.error(
                "invalid_event", f"the server sent an event that is not JSON: {data[:80]!r}"
            ) from exc
