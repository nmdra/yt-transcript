import asyncio

from fastmcp import Client
from fastmcp_tasks import call_tool_task
from fastmcp_tasks.client import TasksClientExtension

from yt_transcript.config import AppConfig
from yt_transcript.mcp_server import create_server
from yt_transcript.metadata import VideoMetadata
from yt_transcript.service import CleanedTranscript

URL = "https://youtu.be/abcdefghijk"


class Runner:
    def __init__(self):
        self.calls = []

    async def close(self):
        pass

    async def run(self, payload, *, on_progress=None):
        self.calls.append(payload)
        cleaned = CleanedTranscript(
            "hello", VideoMetadata(URL, "abcdefghijk"), "en", False
        )
        return {
            "format": "plain_text",
            "document": cleaned.body,
            "metadata": cleaned.mapping(),
            "character_count": 5,
        }


def test_transcript_runs_as_a_background_task():
    async def check():
        runner = Runner()
        async with Client(
            create_server(AppConfig(), runner=runner),
            extensions=[TasksClientExtension()],
        ) as client:
            task = await call_tool_task(client, "get_transcript", {"url": URL})
            done = await task.wait(state="completed", timeout=10)
            assert done.status == "completed"
            result = await task.result()
            assert not result.is_error
            assert result.structured_content is not None
            assert result.structured_content["document"] == "hello"
        assert len(runner.calls) == 1

    asyncio.run(check())


def test_batch_runs_as_a_background_task():
    async def check():
        runner = Runner()
        async with Client(
            create_server(AppConfig(), runner=runner),
            extensions=[TasksClientExtension()],
        ) as client:
            task = await call_tool_task(client, "get_transcript_batch", {"urls": [URL]})
            done = await task.wait(state="completed", timeout=10)
            assert done.status == "completed"
            result = await task.result()
            assert not result.is_error
            assert result.structured_content is not None
            assert result.structured_content["succeeded"] == 1

    asyncio.run(check())
