"""Mid-call choices on both MCP protocol eras, with a deterministic fallback."""

from fastmcp import Context
from mcp.types import (
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
)

from .errors import AppError, ErrorInfo

MODERN_PROTOCOL = "2026-07-28"
TRACK_KEY = "caption_track"
CONFIRM_KEY = "confirm"
MAX_TRACK_OPTIONS = 8


def _modern(ctx: Context) -> bool:
    context = ctx.request_context
    if context is None:
        # A background task has no session; use the multi-round guard instead.
        return True
    version = getattr(context, "protocol_version", None)
    return isinstance(version, str) and version >= MODERN_PROTOCOL


def _supports_elicitation(ctx: Context) -> bool:
    try:
        session = ctx.session
    except RuntimeError:
        # A background task cannot inspect the session; the guard still works.
        return True
    if session is None:
        return True
    capabilities = getattr(session, "client_capabilities", None)
    return capabilities is not None and capabilities.elicitation is not None


def _ask(key: str, message: str, field: str, options: list[str]) -> InputRequiredResult:
    return InputRequiredResult(
        result_type="input_required",
        input_requests={
            key: ElicitRequest(
                method="elicitation/create",
                params=ElicitRequestFormParams(
                    message=message,
                    requested_schema={
                        "type": "object",
                        "properties": {
                            field: {"type": "string", "enum": list(options)}
                        },
                        "required": [field],
                    },
                ),
            )
        },
    )


def _answer(ctx: Context, key: str, field: str) -> str | None:
    answer = (ctx.input_responses or {}).get(key)
    if not isinstance(answer, ElicitResult) or answer.action != "accept":
        return None
    value = (answer.content or {}).get(field)
    return value if isinstance(value, str) else None


def _track_required(languages: list[str]) -> AppError:
    shown = languages[:MAX_TRACK_OPTIONS]
    if not shown:
        hint = "The video reported no caption tracks. Try another video."
    elif len(languages) > MAX_TRACK_OPTIONS:
        hint = (
            f"Retry with language='{shown[0]}' or one of: {', '.join(shown)}; "
            "call list_caption_tracks for more choices."
        )
    elif len(shown) == 1:
        hint = f"Retry with language='{shown[0]}'."
    else:
        hint = f"Retry with language='{shown[0]}' or one of: {', '.join(shown)}."
    return AppError(
        ErrorInfo(
            "CAPTION_TRACK_REQUIRED",
            "A caption track must be selected explicitly.",
            hint,
            "config",
        )
    )


async def choose_track(ctx: Context, languages: list[str]) -> str | InputRequiredResult:
    """Return the only track, the client's choice, or an ask on a modern connection."""
    if not languages:
        raise _track_required(languages)
    if len(languages) == 1:
        return languages[0]
    if len(languages) > MAX_TRACK_OPTIONS:
        raise _track_required(languages)
    if not _supports_elicitation(ctx):
        raise _track_required(languages)

    message = "Multiple caption tracks are available. Which language should I use?"
    if _modern(ctx):
        if ctx.input_responses is None:
            return _ask(TRACK_KEY, message, "language", languages)
        answer = _answer(ctx, TRACK_KEY, "language")
        if answer in languages:
            return answer
        raise _track_required(languages)

    try:
        result = await ctx.elicit(message, response_type=languages)
    except Exception:
        raise _track_required(languages) from None
    if result.action == "accept" and result.data in languages:
        return result.data
    raise _track_required(languages)


async def confirm(ctx: Context, message: str) -> bool | None | InputRequiredResult:
    """Return the answer, None when unsupported or declined, or an ask."""
    if not _supports_elicitation(ctx):
        return None
    if _modern(ctx):
        if ctx.input_responses is None:
            return _ask(CONFIRM_KEY, message, CONFIRM_KEY, ["yes", "no"])
        return _answer(ctx, CONFIRM_KEY, CONFIRM_KEY) == "yes"

    try:
        result = await ctx.elicit(message, response_type=["yes", "no"])
    except Exception:
        return None
    return result.action == "accept" and result.data == "yes"
