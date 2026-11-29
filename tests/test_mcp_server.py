import asyncio
import json

import pytest
from mcp.types import TextContent
from mcp_client import Client

from yt_transcript.config import AppConfig
from yt_transcript.errors import AppError, ErrorInfo
from yt_transcript.mcp_server import create_server
from yt_transcript.metadata import VideoMetadata
from yt_transcript.service import CleanedTranscript


def text_content(result):
    content = result.content[0]
    assert isinstance(content, TextContent)
    return content.text


class Runner:
    def __init__(self, description=None):
        self.calls = []
        self.description = description

    async def close(self):
        pass

    async def run(self, payload, *, on_progress=None):
        self.calls.append(payload)
        if payload.get("url") == "invalid":
            raise AppError(
                ErrorInfo(
                    "INVALID_URL", "Expected a YouTube video URL.", phase="config"
                )
            )
        cleaned = CleanedTranscript(
            "hello world",
            VideoMetadata(
                "https://www.youtube.com/watch?v=abcdefghijk",
                "abcdefghijk",
                description=self.description,
            ),
            "en",
            False,
        )
        return {
            "format": "plain_text",
            "document": cleaned.body,
            "metadata": cleaned.mapping(),
            "character_count": 11,
        }


@pytest.mark.parametrize(
    "description", [None, '  SDK_DESCRIPTION_SENTINEL\nquote" 😀\n']
)
def test_tools_schemas_and_success(description):
    async def check():
        runner = Runner(description)
        async with Client(
            create_server(AppConfig(mode="raw", model="saved"), runner=runner),
        ) as client:
            tools = await client.list_tools()
            assert [tool.name for tool in tools] == [
                "get_transcript",
                "get_video_info",
                "list_caption_tracks",
                "get_transcript_segment",
                "search_transcript",
                "get_transcript_page",
                "get_transcript_batch",
            ]
            assert set(tools[0].input_schema["properties"]) == {
                "url",
                "mode",
                "output_format",
                "language",
            }
            assert not runner.calls
            tool = tools[0]
            assert tool.output_schema
            assert (
                tool.annotations is not None and tool.annotations.read_only_hint is True
            )
            result = await client.call_tool(
                "get_transcript", {"url": "https://youtu.be/abcdefghijk"}
            )
            assert result.structured_content["character_count"] == 11
            assert result.structured_content["document"] == "hello world"
            assert result.structured_content["metadata"]["description"] == description
            assert json.loads(text_content(result)) == result.structured_content
            import jsonschema

            jsonschema.validate(result.structured_content, tool.output_schema)
            missing = dict(result.structured_content["metadata"])
            del missing["description"]
            for invalid in (
                missing,
                {**result.structured_content["metadata"], "description": 7},
            ):
                with pytest.raises(jsonschema.ValidationError):
                    jsonschema.validate(
                        {**result.structured_content, "metadata": invalid},
                        tool.output_schema,
                    )
            resources = await client.list_resources()
            assert resources and all(
                str(resource.uri).startswith("skill://") for resource in resources
            )
            assert not await client.list_prompts()

    asyncio.run(check())


def test_server_configures_markdown_deadline(monkeypatch):
    from yt_transcript import mcp_server
    from yt_transcript.config import MCPConfig

    created = []

    class CapturingRunner(Runner):
        def __init__(self, **kwargs):
            super().__init__()
            created.append(kwargs)

    monkeypatch.setattr(mcp_server, "WorkerRunner", CapturingRunner)

    async def check():
        for timeout in (1800, 300):
            server = create_server(AppConfig(mcp=MCPConfig(timeout)))
            async with Client(server) as client:
                await client.call_tool(
                    "get_transcript", {"url": "https://youtu.be/abcdefghijk"}
                )
        assert created == [
            {"markdown_timeout_seconds": 1800},
            {"markdown_timeout_seconds": 300},
        ]

    asyncio.run(check())


def test_schema_errors_never_echo_arguments(caplog):
    async def check():
        runner = Runner()
        async with Client(create_server(AppConfig(), runner=runner)) as client:
            secret = "Bearer private-key cookie=private signed?token=value /home/private caption excerpt"
            for name, arguments in [
                ("get_transcript", {"url": {"Authorization": secret}}),
                ("get_transcript", {"url": [secret]}),
                (
                    "get_transcript",
                    {"url": "https://youtu.be/abcdefghijk", "extra": secret},
                ),
                ("doctor", {"private": secret}),
                ("preview_transcript", {"url": secret}),
                ("private-token-name", {}),
            ]:
                result = await client.call_tool(name, arguments)
                assert result.is_error
                assert "CONFIG_INVALID" in text_content(result)
                assert secret not in text_content(result)
            assert not runner.calls

    asyncio.run(check())
    assert "private-key" not in caplog.text
    assert "/home/private" not in caplog.text


def test_invalid_description_does_not_reach_sdk(caplog):
    class InvalidRunner(Runner):
        async def run(self, payload, *, on_progress=None):
            result = await super().run(payload)
            if len(self.calls) == 1:
                result["metadata"]["description"] = {
                    "PRIVATE_DESCRIPTION_SENTINEL": "data"
                }
            return result

    async def check():
        runner = InvalidRunner()
        async with Client(create_server(AppConfig(), runner=runner)) as client:
            result = await client.call_tool(
                "get_transcript", {"url": "https://youtu.be/abcdefghijk"}
            )
            assert result.is_error and result.structured_content is None
            assert "INTERNAL_ERROR" in text_content(result)
            assert "PRIVATE_DESCRIPTION_SENTINEL" not in text_content(result)
            success = await client.call_tool(
                "get_transcript", {"url": "https://youtu.be/abcdefghijk"}
            )
            assert not success.is_error
            assert len(runner.calls) == 2

    asyncio.run(check())
    assert "PRIVATE_DESCRIPTION_SENTINEL" not in caplog.text


def test_unexpected_worker_error_is_safe(caplog):
    class BrokenRunner(Runner):
        async def run(self, payload, *, on_progress=None):
            raise RuntimeError("Bearer private-key caption excerpt")

    async def check():
        async with Client(create_server(AppConfig(), runner=BrokenRunner())) as client:
            result = await client.call_tool(
                "get_transcript", {"url": "https://youtu.be/abcdefghijk"}
            )
            assert result.is_error and "INTERNAL_ERROR" in text_content(result)

    asyncio.run(check())
    assert "private-key" not in caplog.text


def test_response_limit_has_no_partial_result_or_source_leak(caplog):
    class LimitedRunner(Runner):
        async def run(self, payload, *, on_progress=None):
            result = await super().run(payload)
            if len(self.calls) == 1:
                raise AppError(
                    ErrorInfo(
                        "MCP_RESPONSE_LIMIT",
                        "Tool result exceeds the MCP size limit.",
                        "Use the deterministic CLI for larger transcripts.",
                        "mcp_worker",
                    )
                ) from ValueError(self.description)
            return result

    async def check():
        runner = LimitedRunner("PRIVATE_DESCRIPTION_SENTINEL")
        async with Client(create_server(AppConfig(), runner=runner)) as client:
            result = await client.call_tool(
                "get_transcript", {"url": "https://youtu.be/abcdefghijk"}
            )
            assert result.is_error and result.structured_content is None
            assert "MCP_RESPONSE_LIMIT" in text_content(result)
            assert "PRIVATE_DESCRIPTION_SENTINEL" not in text_content(result)
            assert len(result.content) == 1
            success = await client.call_tool(
                "get_transcript", {"url": "https://youtu.be/abcdefghijk"}
            )
            assert not success.is_error
            assert (
                success.structured_content["metadata"]["description"]
                == runner.description
            )
            assert len(runner.calls) == 2

    asyncio.run(check())
    assert "PRIVATE_DESCRIPTION_SENTINEL" not in caplog.text


def test_expected_failure_and_server_reuse():
    async def check():
        async with Client(create_server(AppConfig(), runner=Runner())) as client:
            failure = await client.call_tool("get_transcript", {"url": "invalid"})
            assert failure.is_error and "INVALID_URL" in text_content(failure)
            success = await client.call_tool(
                "get_transcript", {"url": "https://youtu.be/abcdefghijk"}
            )
            assert not success.is_error

    asyncio.run(check())


@pytest.mark.parametrize(
    "name,arguments,code",
    [
        (
            "get_transcript_segment",
            {"start_seconds": True, "end_seconds": 3},
            "SEGMENT_RANGE_INVALID",
        ),
        (
            "get_transcript_segment",
            {"start_seconds": float("nan"), "end_seconds": 3},
            "SEGMENT_RANGE_INVALID",
        ),
        (
            "search_transcript",
            {"query": "x", "max_results": True},
            "SEARCH_QUERY_INVALID",
        ),
        ("search_transcript", {"query": "PRIVATE_QUERY" * 20}, "SEARCH_QUERY_INVALID"),
        ("get_transcript_page", {"max_chars": True}, "CONFIG_INVALID"),
        ("get_transcript_page", {"cursor": "PRIVATE_CURSOR"}, "CACHE_CURSOR_INVALID"),
        ("get_video_info", {"provider": "PRIVATE_PROVIDER"}, "CONFIG_INVALID"),
    ],
)
def test_helper_invalid_arguments_are_safe_before_worker(name, arguments, code, caplog):
    async def check():
        runner = Runner()
        async with Client(create_server(AppConfig(), runner=runner)) as client:
            result = await client.call_tool(
                name, {"url": "https://youtu.be/abcdefghijk", **arguments}
            )
            assert result.is_error and result.structured_content is None
            assert code in text_content(result)
            assert "PRIVATE" not in text_content(result)
            assert runner.calls == []

    asyncio.run(check())
    assert "PRIVATE" not in caplog.text
