import asyncio

from mcp_client import Client

import yt_transcript.mcp_events as mcp_events
from yt_transcript.config import AppConfig
from yt_transcript.mcp_events import BatchFinished, BatchItemFinished
from yt_transcript.mcp_server import create_server
from yt_transcript.metadata import VideoMetadata
from yt_transcript.service import CleanedTranscript

URL = "https://youtu.be/abcdefghijk"
OTHER = "https://youtu.be/lmnopqrstuv"


class Runner:
    async def close(self):
        pass

    async def run(self, payload, *, on_progress=None):
        video_id = payload["url"].rsplit("/", 1)[-1]
        cleaned = CleanedTranscript(
            "hello", VideoMetadata(payload["url"], video_id), "en", False
        )
        return {
            "format": "plain_text",
            "document": cleaned.body,
            "metadata": cleaned.mapping(),
            "character_count": 5,
        }


def test_batch_emits_lifecycle_events(monkeypatch):
    emitted = []

    async def fake_emit(self, payload, *, event_id):
        emitted.append((event_id, payload))

    monkeypatch.setattr(mcp_events.BatchEvents, "emit", fake_emit)

    async def check():
        async with Client(create_server(AppConfig(), runner=Runner())) as client:
            result = await client.call_tool(
                "get_transcript_batch", {"urls": [URL, OTHER]}
            )
            assert not result.is_error

    asyncio.run(check())
    batch_id = emitted[0][0].split(":", 1)[0]
    assert [event_id for event_id, _ in emitted] == [
        f"{batch_id}:started",
        f"{batch_id}:0",
        f"{batch_id}:1",
        f"{batch_id}:finished",
    ]
    assert [type(payload).__name__ for _, payload in emitted] == [
        "BatchStarted",
        "BatchItemFinished",
        "BatchItemFinished",
        "BatchFinished",
    ]
    assert emitted[-1][1].succeeded == 2


def test_events_filter_by_batch():
    event = BatchItemFinished(batch_id="one", url=URL, ok=True, error_code=None)
    assert event.for_subscription(batch_id="one") is event
    assert event.for_subscription(batch_id="two") is None
    assert event.for_subscription() is event
    finished = BatchFinished(batch_id="one", succeeded=1, failed=0)
    assert finished.for_subscription(batch_id="two") is None


def test_error_code_reads_rendered_errors():
    assert mcp_events.error_code("[VIDEO_UNAVAILABLE] missing") == "VIDEO_UNAVAILABLE"
    assert mcp_events.error_code("plain text") is None
    assert mcp_events.error_code(None) is None
