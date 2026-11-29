"""Batch lifecycle events. The extension is optional and emission is best effort."""

from pydantic import BaseModel

try:
    from fastmcp_events import EventsExtension
except ModuleNotFoundError:  # pragma: no cover - the mcp extra installs it
    EventsExtension = None


class BatchStarted(BaseModel):
    """A transcript batch started."""

    batch_id: str
    total: int

    def for_subscription(self, batch_id: str | None = None) -> BatchStarted | None:
        return None if batch_id is not None and self.batch_id != batch_id else self


class BatchItemFinished(BaseModel):
    """One video in a transcript batch finished."""

    batch_id: str
    url: str
    ok: bool
    error_code: str | None

    def for_subscription(self, batch_id: str | None = None) -> BatchItemFinished | None:
        return None if batch_id is not None and self.batch_id != batch_id else self


class BatchFinished(BaseModel):
    """A transcript batch finished."""

    batch_id: str
    succeeded: int
    failed: int

    def for_subscription(self, batch_id: str | None = None) -> BatchFinished | None:
        return None if batch_id is not None and self.batch_id != batch_id else self


class BatchEvents:
    """One extension per server; every server needs its own instance."""

    def __init__(self):
        self.extension = None
        if EventsExtension is None:
            return
        self.extension = EventsExtension()
        self.extension.event("batch.started")(BatchStarted)
        self.extension.event("batch.item_finished")(BatchItemFinished)
        self.extension.event("batch.finished")(BatchFinished)

    async def emit(self, payload: BaseModel, *, event_id: str) -> None:
        if self.extension is None:
            return
        try:
            await self.extension.emit(payload, event_id=event_id)
        except Exception:
            # An event delivery failure must not fail the transcript work.
            return


def error_code(text: str | None) -> str | None:
    if not text or not text.startswith("["):
        return None
    return text[1:].split("]", 1)[0] or None
