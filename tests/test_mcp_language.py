import asyncio
from dataclasses import replace

from mcp.types import TextContent
from mcp_client import Client

from yt_transcript.config import AppConfig
from yt_transcript.mcp_server import create_server
from yt_transcript.metadata import VideoMetadata
from yt_transcript.service import CleanedTranscript

URL = "https://youtu.be/abcdefghijk"
TRACKS = [
    {"language": "en", "automatic": False, "translated": False},
    {"language": "es", "automatic": True, "translated": True},
]


def text_content(result):
    content = result.content[0]
    assert isinstance(content, TextContent)
    return content.text


def auto_config() -> AppConfig:
    config = AppConfig()
    return replace(config, captions=replace(config.captions, language="auto"))


class Runner:
    def __init__(self, tracks=TRACKS):
        self.requests = []
        self.tracks = tracks

    async def close(self):
        pass

    async def run(self, payload, *, on_progress=None):
        self.requests.append(payload)
        if payload["operation"] == "list_caption_tracks":
            return {"video_id": "abcdefghijk", "tracks": self.tracks}
        cleaned = CleanedTranscript(
            "hello world",
            VideoMetadata(URL, "abcdefghijk"),
            "en",
            False,
        )
        return {
            "format": "plain_text",
            "document": cleaned.body,
            "metadata": cleaned.mapping(),
            "character_count": 11,
        }


def answer(value):
    async def handler(message, response_type, params, ctx):
        from fastmcp.client.elicitation import ElicitResult

        field = params.requested_schema["required"][0]
        return ElicitResult(action="accept", content={field: value})

    return handler


def test_list_caption_tracks_tool():
    async def check():
        runner = Runner()
        async with Client(create_server(AppConfig(), runner=runner)) as client:
            result = await client.call_tool("list_caption_tracks", {"url": URL})
            assert not result.is_error
            assert result.structured_content == {
                "video_id": "abcdefghijk",
                "tracks": TRACKS,
            }
        request = runner.requests[0]
        assert request["operation"] == "list_caption_tracks"
        assert request["language"] == "en"

    asyncio.run(check())


def test_auto_with_one_track_skips_elicitation():
    async def check():
        runner = Runner(TRACKS[:1])
        async with Client(create_server(auto_config(), runner=runner)) as client:
            result = await client.call_tool("get_transcript", {"url": URL})
            assert not result.is_error
        assert [r["operation"] for r in runner.requests] == [
            "list_caption_tracks",
            "get_transcript",
        ]
        assert runner.requests[-1]["language"] == "en"

    asyncio.run(check())


def test_auto_asks_on_modern_connection():
    async def check():
        runner = Runner()
        async with Client(
            create_server(auto_config(), runner=runner),
            elicitation_handler=answer("es"),
        ) as client:
            result = await client.call_tool("get_transcript", {"url": URL})
            assert not result.is_error
        assert runner.requests[-1]["operation"] == "get_transcript"
        assert runner.requests[-1]["language"] == "es"

    asyncio.run(check())


def test_auto_asks_on_handshake_connection():
    async def check():
        runner = Runner()
        async with Client(
            create_server(auto_config(), runner=runner),
            mode="legacy",
            elicitation_handler=answer("es"),
        ) as client:
            result = await client.call_tool("get_transcript", {"url": URL})
            assert not result.is_error
        assert runner.requests[-1]["language"] == "es"

    asyncio.run(check())


def test_auto_without_elicitation_returns_the_track_list():
    async def check():
        runner = Runner()
        async with Client(
            create_server(auto_config(), runner=runner), mode="legacy"
        ) as client:
            result = await client.call_tool("get_transcript", {"url": URL})
            assert result.is_error
            text = text_content(result)
            assert "CAPTION_TRACK_REQUIRED" in text
            assert "es" in text and "en" in text
        assert [r["operation"] for r in runner.requests] == ["list_caption_tracks"]

    asyncio.run(check())


def test_explicit_language_skips_the_list():
    async def check():
        runner = Runner()
        async with Client(create_server(AppConfig(), runner=runner)) as client:
            result = await client.call_tool(
                "get_transcript", {"url": URL, "language": "es"}
            )
            assert not result.is_error
        request = runner.requests[0]
        assert request["operation"] == "get_transcript"
        assert request["language"] == "es"

    asyncio.run(check())
