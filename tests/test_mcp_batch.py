import asyncio

from mcp.types import TextContent
from mcp_client import Client

from yt_transcript.config import AppConfig
from yt_transcript.errors import AppError, ErrorInfo
from yt_transcript.mcp_server import create_server
from yt_transcript.metadata import VideoMetadata
from yt_transcript.service import CleanedTranscript

URL = "https://youtu.be/abcdefghijk"
OTHER = "https://youtu.be/lmnopqrstuv"


def text_content(result):
    content = result.content[0]
    assert isinstance(content, TextContent)
    return content.text


class Runner:
    def __init__(self):
        self.calls = []

    async def close(self):
        pass

    async def run(self, payload, *, on_progress=None):
        self.calls.append(payload)
        if "fail" in payload["url"]:
            raise AppError(
                ErrorInfo(
                    "VIDEO_UNAVAILABLE", "The video is not available.", phase="config"
                )
            )
        video_id = payload["url"].rsplit("/", 1)[-1]
        cleaned = CleanedTranscript(
            "hello",
            VideoMetadata(payload["url"], video_id),
            "en",
            False,
        )
        return {
            "format": "plain_text",
            "document": cleaned.body,
            "metadata": cleaned.mapping(),
            "character_count": 5,
        }


async def yes(message, response_type, params, ctx):
    from fastmcp.client.elicitation import ElicitResult

    field = params.requested_schema["required"][0]
    return ElicitResult(action="accept", content={field: "yes"})


def test_batch_returns_ordered_per_video_results():
    async def check():
        runner = Runner()
        progress = []

        async def report(value, total, message):
            progress.append((value, total, message))

        async with Client(
            create_server(AppConfig(), runner=runner),
            mode="legacy",
            progress_handler=report,
        ) as client:
            result = await client.call_tool(
                "get_transcript_batch", {"urls": [URL, OTHER]}
            )
            assert not result.is_error
            payload = result.structured_content
            assert [item["url"] for item in payload["items"]] == [URL, OTHER]
            assert payload["succeeded"] == 2 and payload["failed"] == 0
            assert all(
                item["ok"] and item["error"] is None for item in payload["items"]
            )
        assert len(runner.calls) == 2
        assert [value for value, _, _ in progress] == [1, 2]

    asyncio.run(check())


def test_batch_keeps_going_after_one_failure():
    async def check():
        bad = "https://youtu.be/failfailxxx"
        async with Client(create_server(AppConfig(), runner=Runner())) as client:
            result = await client.call_tool(
                "get_transcript_batch", {"urls": [URL, bad], "confirm": True}
            )
            assert not result.is_error
            payload = result.structured_content
            assert [item["ok"] for item in payload["items"]] == [True, False]
            assert payload["succeeded"] == 1 and payload["failed"] == 1
            assert "VIDEO_UNAVAILABLE" in payload["items"][1]["error"]

    asyncio.run(check())


def test_batch_requires_confirmation_above_three():
    async def check():
        urls = [
            URL,
            OTHER,
            "https://youtu.be/zzzzzzzzzzz",
            "https://youtu.be/yyyyyyyyyyy",
        ]
        async with Client(
            create_server(AppConfig(), runner=Runner()), mode="legacy"
        ) as client:
            result = await client.call_tool("get_transcript_batch", {"urls": urls})
            assert result.is_error
            assert "MCP_CONFIRMATION_REQUIRED" in text_content(result)
            assert "confirm=true" in text_content(result)

    asyncio.run(check())


def test_batch_accepts_confirmation_without_a_prompt():
    async def check():
        urls = [
            URL,
            OTHER,
            "https://youtu.be/zzzzzzzzzzz",
            "https://youtu.be/yyyyyyyyyyy",
        ]
        async with Client(create_server(AppConfig(), runner=Runner())) as client:
            result = await client.call_tool(
                "get_transcript_batch", {"urls": urls, "confirm": True}
            )
            assert not result.is_error
            assert result.structured_content["succeeded"] == 4

    asyncio.run(check())


def test_batch_asks_on_modern_connection():
    async def check():
        urls = [
            URL,
            OTHER,
            "https://youtu.be/zzzzzzzzzzz",
            "https://youtu.be/yyyyyyyyyyy",
        ]
        async with Client(
            create_server(AppConfig(), runner=Runner()), elicitation_handler=yes
        ) as client:
            result = await client.call_tool("get_transcript_batch", {"urls": urls})
            assert not result.is_error
            assert result.structured_content["succeeded"] == 4

    asyncio.run(check())


def test_batch_rejects_eleven_urls():
    async def check():
        urls = [f"https://youtu.be/{index:011d}" for index in range(11)]
        async with Client(create_server(AppConfig(), runner=Runner())) as client:
            result = await client.call_tool("get_transcript_batch", {"urls": urls})
            assert result.is_error
            assert "CONFIG_INVALID" in text_content(result)

    asyncio.run(check())


def test_batch_rejects_auto_language():
    async def check():
        config = AppConfig()
        config = config.__class__(captions=config.captions.__class__(language="auto"))
        async with Client(create_server(config, runner=Runner())) as client:
            result = await client.call_tool("get_transcript_batch", {"urls": [URL]})
            assert result.is_error
            assert "concrete caption language" in text_content(result)

    asyncio.run(check())
