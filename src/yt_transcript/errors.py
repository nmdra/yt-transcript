"""Safe application errors. Upstream text is classification input, never output."""

import errno
import re
import socket
import ssl
from dataclasses import dataclass, replace
from typing import Any

CODES = frozenset(
    "INVALID_URL CONFIG_INVALID RUNTIME_MISSING RUNTIME_INCOMPATIBLE NO_CAPTIONS NO_VTT INTERRUPTED NO_ENGLISH_CAPTIONS NO_ENGLISH_VTT YOUTUBE_ACCESS_LIMITED VIDEO_UNAVAILABLE AUTH_REQUIRED AGE_RESTRICTED GEO_RESTRICTED UNSUPPORTED_LIVESTREAM REMOTE_RATE_LIMITED REMOTE_ACCESS_DENIED NETWORK_FAILED YOUTUBE_EXTRACT_FAILED SUBTITLE_DOWNLOAD_FAILED SUBTITLE_INVALID EMPTY_TRANSCRIPT PI_NOT_FOUND PI_LAUNCH_FAILED PI_INCOMPATIBLE PI_AUTH_FAILED PI_MODEL_UNAVAILABLE PI_RATE_LIMITED PI_QUOTA_EXCEEDED PI_CONTEXT_LIMIT PI_CONTEXT_MUTATED PI_OUTPUT_INCOMPLETE PI_TIMEOUT PI_ABORTED PI_FAILED PI_PROTOCOL_INVALID PI_OUTPUT_INVALID PI_OUTPUT_LIMIT CHUNK_LIMIT_EXCEEDED OUTPUT_EXISTS OUTPUT_FAILED MCP_BUSY MCP_TIMEOUT MCP_RESPONSE_LIMIT SEGMENT_RANGE_INVALID SEARCH_QUERY_INVALID CAPTION_TRACK_REQUIRED MCP_CONFIRMATION_REQUIRED CACHE_CURSOR_INVALID CACHE_CURSOR_EXPIRED CACHE_UNAVAILABLE INTERNAL_ERROR OPENROUTER_NOT_CONFIGURED OPENROUTER_AUTH_FAILED OPENROUTER_LIMITED OPENROUTER_FAILED OPENROUTER_OUTPUT_INVALID OPENROUTER_OUTPUT_INCOMPLETE OPENROUTER_TIMEOUT OPENROUTER_CONTEXT_LIMIT DEEPSEEK_NOT_CONFIGURED DEEPSEEK_AUTH_FAILED DEEPSEEK_LIMITED DEEPSEEK_FAILED DEEPSEEK_OUTPUT_INVALID DEEPSEEK_OUTPUT_INCOMPLETE DEEPSEEK_TIMEOUT DEEPSEEK_CONTEXT_LIMIT".split()
)
PHASES = frozenset(
    "config runtime_check metadata_extract caption_select subtitle_download vtt_parse pi_start pi_response output mcp_worker openrouter_start openrouter_response deepseek_start deepseek_response".split()
)


@dataclass(frozen=True)
class ErrorInfo:
    code: str
    message: str
    hint: str | None = None
    phase: str = "runtime_check"
    retryable: bool = False
    chunk_index: int | None = None
    chunk_total: int | None = None
    summary_diagnostic: dict[str, Any] | None = None


def validate_summary_diagnostic(value: object) -> dict[str, Any] | None:
    """Accept only fixed summary stages/reasons and bounded local counts."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {
        "stage",
        "reason",
        "actual_chars",
        "allowed_chars",
    }:
        raise ValueError("Invalid summary diagnostic")
    pairs = {
        "notes": {
            "raw_budget",
            "serialized_budget",
            "invalid_json",
            "invalid_schema",
            "invalid_reference",
        },
        "synthesis": {"capacity", "payload_budget"},
    }
    stage, reason = value["stage"], value["reason"]
    if (
        not isinstance(stage, str)
        or stage not in pairs
        or not isinstance(reason, str)
        or reason not in pairs[stage]
    ):
        raise ValueError("Invalid summary diagnostic")
    counts = (value["actual_chars"], value["allowed_chars"])
    if reason in {"raw_budget", "serialized_budget", "payload_budget"}:
        if (
            any(type(n) is not int or not 0 <= n <= 1048576 for n in counts)
            or counts[0] <= counts[1]
        ):
            raise ValueError("Invalid summary diagnostic counts")
    elif counts != (None, None):
        raise ValueError("Invalid summary diagnostic counts")
    return dict(value)


def _summary_hint(diagnostic: dict[str, Any]) -> str:
    if diagnostic["reason"] in {
        "raw_budget",
        "serialized_budget",
        "capacity",
        "payload_budget",
    }:
        return "Review formatting.summary_synthesis_chars and select a model with enough context for the synthesis input and prompts, or use --raw."
    return "The model must return strict JSON notes with the required schema and only source IDs supplied in the same call, or use --raw."


def summary_failure(
    stage: str,
    reason: str,
    *,
    actual_chars: int | None = None,
    allowed_chars: int | None = None,
    context: bool = False,
) -> FormattingError:
    diagnostic = validate_summary_diagnostic(
        {
            "stage": stage,
            "reason": reason,
            "actual_chars": actual_chars,
            "allowed_chars": allowed_chars,
        }
    )
    exc = classify_pi_failure(
        code="PI_CONTEXT_LIMIT" if context else "PI_OUTPUT_INVALID"
    )
    exc.info = replace(
        exc.info,
        message="Summary synthesis capacity is insufficient."
        if context
        else "The formatter returned invalid summary notes.",
        summary_diagnostic=diagnostic,
        hint=_summary_hint(diagnostic) if diagnostic is not None else exc.info.hint,
    )
    return exc


class AppError(Exception):
    def __init__(self, info: ErrorInfo, *, cause: BaseException | None = None):
        super().__init__(info.message)
        self.info = info
        self._cause = cause


class ConfigError(AppError):
    pass


class TranscriptError(AppError):
    pass


class FormattingError(AppError):
    pass


def error(code: str, message: str, *, phase: str, hint: str | None = None) -> AppError:
    return AppError(ErrorInfo(code, message, hint, phase))


def walk_causes(exc: BaseException):
    pending: list[tuple[Any, int]] = [(exc, 0)]
    seen = set()
    while pending:
        current, depth = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen or depth > 8:
            continue
        seen.add(id(current))
        yield current
        for name in ("__cause__", "__context__", "cause"):
            try:
                child = getattr(current, name, None)
            except Exception:
                child = None
            pending.append((child, depth + 1))
        try:
            info = getattr(current, "exc_info", None)
        except Exception:
            info = None
        if isinstance(info, (tuple, list)) and len(info) > 1:
            pending.append((info[1], depth + 1))


# Narrow synthetic recognizers for yt-dlp 2026.8.19 and Pi 1.0.4.
YOUTUBE_PATTERNS = (
    ("Sign in to confirm your age", "AGE_RESTRICTED"),
    ("Sign in to confirm you’re not a bot", "YOUTUBE_ACCESS_LIMITED"),
    ("Sign in to confirm you're not a bot", "YOUTUBE_ACCESS_LIMITED"),
    ("This video is private", "AUTH_REQUIRED"),
    ("Video unavailable", "VIDEO_UNAVAILABLE"),
    ("subtitles require a PO Token which was not provided", "YOUTUBE_ACCESS_LIMITED"),
    ("formats require a GVS PO Token which was not provided", "YOUTUBE_ACCESS_LIMITED"),
    ("PO Token required", "YOUTUBE_ACCESS_LIMITED"),
)
PI_PATTERNS = (
    ("No API key found for", "PI_AUTH_FAILED"),
    ("Model not found:", "PI_MODEL_UNAVAILABLE"),
    ("insufficient_quota", "PI_QUOTA_EXCEEDED"),
    ("rate_limit_exceeded", "PI_RATE_LIMITED"),
    ("context_length_exceeded", "PI_CONTEXT_LIMIT"),
    ("Unknown option: --no-", "PI_INCOMPATIBLE"),
)


def recognized_error(text: str, patterns, *, youtube: bool = False) -> str | None:
    """Match known error prefixes, not error-looking titles within a message."""
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text[:65536]).strip()
    text = re.sub(r"^(?:ERROR|Error):\s*", "", text)
    if youtube:
        text = re.sub(r"^\[youtube\]\s*", "", text)
        text = re.sub(r"^[A-Za-z0-9_-]{11}:\s*", "", text)
        if re.match(
            r"^(?:Some [A-Za-z0-9_-]+ client subtitles require a PO Token"
            r"|[A-Za-z0-9_-]+ client [A-Za-z0-9_-]+ formats require a GVS PO Token)"
            r" which was not provided(?:\.|$)",
            text,
        ):
            return "YOUTUBE_ACCESS_LIMITED"
    return next((code for pattern, code in patterns if text.startswith(pattern)), None)


HINTS = {
    "NETWORK_FAILED": "Check network access and certificates; keep TLS verification enabled.",
    "REMOTE_RATE_LIMITED": "Wait before another attempt.",
    "REMOTE_ACCESS_DENIED": "Verify permitted access and the supported runtime setup.",
    "YOUTUBE_ACCESS_LIMITED": "Caption availability could not be fully verified. Check permitted browser access.",
    "GEO_RESTRICTED": "Verify permitted access from your location.",
    "AGE_RESTRICTED": "Verify permitted browser and account access.",
    "AUTH_REQUIRED": "Verify permitted browser and account access.",
    "VIDEO_UNAVAILABLE": "Verify that the video is available through permitted browser access.",
}


def classify_ytdlp_error(exc: BaseException, *, phase: str) -> TranscriptError:
    from yt_dlp.networking.exceptions import HTTPError, TransportError
    from yt_dlp.utils import GeoRestrictedError

    code = None
    causes = list(walk_causes(exc))
    # Inspect all status/geo evidence before a less specific transport wrapper.
    for cause in causes:
        if isinstance(cause, GeoRestrictedError):
            code = "GEO_RESTRICTED"
            break
        if isinstance(cause, HTTPError):
            if cause.status == 429:
                code = "REMOTE_RATE_LIMITED"
            elif cause.status in (401, 403):
                code = "REMOTE_ACCESS_DENIED"
            if code:
                break
    if code is None and any(
        isinstance(
            cause,
            (
                TransportError,
                TimeoutError,
                ConnectionError,
                socket.gaierror,
                ssl.SSLError,
            ),
        )
        for cause in causes
    ):
        code = "NETWORK_FAILED"
    if code is None:
        for cause in causes:
            try:
                text = str(cause)[:65536]
            except Exception:
                text = ""
            code = recognized_error(text, YOUTUBE_PATTERNS, youtube=True)
            if code:
                break
    code = code or (
        "SUBTITLE_DOWNLOAD_FAILED"
        if phase == "subtitle_download"
        else "YOUTUBE_EXTRACT_FAILED"
    )
    return TranscriptError(
        ErrorInfo(
            code,
            "YouTube operation failed.",
            HINTS.get(
                code, "Check permitted access and supported yt-dlp/runtime setup."
            ),
            phase,
            code in ("NETWORK_FAILED", "REMOTE_RATE_LIMITED"),
        ),
        cause=exc,
    )


def classify_pi_failure(
    text: str = "",
    *,
    phase: str = "pi_response",
    code: str | None = None,
    chunk_index: int | None = None,
    chunk_total: int | None = None,
) -> FormattingError:
    code = code or recognized_error(text, PI_PATTERNS) or "PI_FAILED"
    messages = {
        "PI_NOT_FOUND": "Pi is required for Markdown formatting. Install Pi or use --raw.",
        "PI_INCOMPATIBLE": "Pi does not support the required isolated formatter interface.",
        "PI_LAUNCH_FAILED": "The Pi formatter process could not start.",
        "PI_AUTH_FAILED": "Pi provider authentication is not configured.",
        "PI_MODEL_UNAVAILABLE": "Pi could not select the requested or default model.",
        "PI_RATE_LIMITED": "The Pi provider reported a rate limit.",
        "PI_QUOTA_EXCEEDED": "The Pi provider reported insufficient quota.",
        "PI_ABORTED": "Pi formatting was aborted.",
        "PI_TIMEOUT": "Pi formatting exceeded the chunk deadline.",
        "PI_OUTPUT_INCOMPLETE": "Pi output stopped before completion.",
        "PI_CONTEXT_LIMIT": "Pi input exceeded a context or chunk-planning limit.",
        "PI_CONTEXT_MUTATED": "Pi attempted to change or summarize source context; complete formatting cannot be verified.",
        "PI_PROTOCOL_INVALID": "Pi did not return a valid settled JSON completion.",
        "PI_OUTPUT_INVALID": "Pi returned an invalid Markdown body.",
        "PI_OUTPUT_LIMIT": "Pi output exceeded the configured safety bound.",
        "CHUNK_LIMIT_EXCEEDED": "Transcript exceeds the configured chunk cap.",
    }
    hints = {
        "PI_NOT_FOUND": "Install Pi or use --raw.",
        "PI_INCOMPATIBLE": "Upgrade to a compatible Pi release or use --raw.",
        "PI_LAUNCH_FAILED": "Check Pi installation and executable permissions or use --raw.",
        "PI_AUTH_FAILED": "Configure the provider credentials directly in Pi or use --raw.",
        "PI_MODEL_UNAVAILABLE": "Check the selected or saved default model in Pi or use --raw.",
        "PI_RATE_LIMITED": "Wait before another attempt or use --raw.",
        "PI_QUOTA_EXCEEDED": "Check provider billing and quota or use --raw.",
        "PI_CONTEXT_LIMIT": "Smaller formatting.chunk_chars or a suitable model may help; smaller chunks increase calls. Or use --raw.",
        "PI_CONTEXT_MUTATED": "Review Pi/model compatibility. Smaller formatting.chunk_chars may help but increase calls. Or use --raw.",
        "PI_OUTPUT_INCOMPLETE": "Reduce formatting.chunk_chars in TOML, review the model choice, or use --raw.",
        "CHUNK_LIMIT_EXCEEDED": "Raise the chunk cap explicitly, or use raw/plain-text output.",
    }
    return FormattingError(
        ErrorInfo(
            code,
            messages.get(code, "Pi formatting failed."),
            hints.get(code, "Check Pi/provider/model setup or use --raw."),
            phase,
            code in ("PI_TIMEOUT", "PI_RATE_LIMITED"),
            chunk_index,
            chunk_total,
        )
    )


OPENROUTER_MESSAGES = {
    "OPENROUTER_NOT_CONFIGURED": "OpenRouter requires an explicit model and an API key.",
    "OPENROUTER_AUTH_FAILED": "OpenRouter rejected authentication or access.",
    "OPENROUTER_LIMITED": "OpenRouter reported a rate, credit, or budget limit.",
    "OPENROUTER_FAILED": "OpenRouter completion failed.",
    "OPENROUTER_OUTPUT_INVALID": "OpenRouter returned an invalid completion.",
    "OPENROUTER_OUTPUT_INCOMPLETE": "OpenRouter output stopped before completion.",
    "OPENROUTER_TIMEOUT": "OpenRouter formatting exceeded the call deadline.",
    "OPENROUTER_CONTEXT_LIMIT": "OpenRouter input exceeded a context or planning limit.",
}


def classify_openrouter_failure(
    code: str = "OPENROUTER_FAILED", *, phase: str = "openrouter_response"
) -> FormattingError:
    if code not in OPENROUTER_MESSAGES:
        raise ValueError("Invalid OpenRouter error code.")
    hint = "Check the selected model, OpenRouter access, and limits, or use --raw."
    if code == "OPENROUTER_NOT_CONFIGURED":
        hint = "Set OPENROUTER_API_KEY and an explicit model, or use --raw."
    elif code == "OPENROUTER_CONTEXT_LIMIT":
        hint = "Review formatting.chunk_chars and the selected model, or use --raw."
    return FormattingError(
        ErrorInfo(
            code,
            OPENROUTER_MESSAGES[code],
            hint,
            phase,
            code in ("OPENROUTER_TIMEOUT", "OPENROUTER_LIMITED"),
        )
    )


DEEPSEEK_MESSAGES = {
    "DEEPSEEK_NOT_CONFIGURED": "DeepSeek requires an explicit model and an API key.",
    "DEEPSEEK_AUTH_FAILED": "DeepSeek rejected authentication or access.",
    "DEEPSEEK_LIMITED": "DeepSeek reported a rate, credit, or budget limit.",
    "DEEPSEEK_FAILED": "DeepSeek completion failed.",
    "DEEPSEEK_OUTPUT_INVALID": "DeepSeek returned an invalid completion.",
    "DEEPSEEK_OUTPUT_INCOMPLETE": "DeepSeek output stopped before completion.",
    "DEEPSEEK_TIMEOUT": "DeepSeek formatting exceeded the call deadline.",
    "DEEPSEEK_CONTEXT_LIMIT": "DeepSeek input exceeded a context or planning limit.",
}


def classify_deepseek_failure(
    code: str = "DEEPSEEK_FAILED", *, phase: str = "deepseek_response"
) -> FormattingError:
    if code not in DEEPSEEK_MESSAGES:
        raise ValueError("Invalid DeepSeek error code.")
    hint = "Check the selected model, DeepSeek access, and limits, or use --raw."
    if code == "DEEPSEEK_NOT_CONFIGURED":
        hint = "Set DEEPSEEK_API_KEY and an explicit model, or use --raw."
    elif code == "DEEPSEEK_CONTEXT_LIMIT":
        hint = "Review formatting.chunk_chars and the selected model, or use --raw."
    return FormattingError(
        ErrorInfo(
            code,
            DEEPSEEK_MESSAGES[code],
            hint,
            phase,
            code in ("DEEPSEEK_TIMEOUT", "DEEPSEEK_LIMITED"),
        )
    )


_OUTPUT_REASONS = frozenset(
    {
        "completion_empty_text",
        "body_empty_text",
        "body_yaml_header",
        "body_outer_fence",
        "chapter_invalid_fence",
        "chapter_level_one_heading",
        "chapter_setext_heading",
        "chapter_unclosed_fence",
        "chapter_missing_headings",
        "chapter_heading_mismatch",
        "chapter_preamble",
        "chapter_empty_body",
        "chapter_invalid_json",
        "chapter_invalid_schema",
        "chapter_invalid_run_ids",
        "transcript_unexpected_omission",
        "transcript_empty_output",
        "summary_empty_output",
        "summary_unexpected_omission",
        "summary_invalid_structure",
        "summary_empty_evidence",
        "summary_private_id",
    }
)
_OUTPUT_MESSAGES = {
    "PI_OUTPUT_INVALID": "Pi returned an invalid Markdown body.",
    "OPENROUTER_OUTPUT_INVALID": OPENROUTER_MESSAGES["OPENROUTER_OUTPUT_INVALID"],
    "DEEPSEEK_OUTPUT_INVALID": DEEPSEEK_MESSAGES["DEEPSEEK_OUTPUT_INVALID"],
}
_OUTPUT_HINTS = {
    "completion": "Select a model that returns nonempty completion text, or use --raw.",
    "body": "The model must return a nonempty Markdown body without a YAML header or an outer code fence, or use --raw.",
    "chapter": "The model must return chapter-body JSON with all supplied run IDs in order and valid Markdown bodies; only focused omissions may have empty bodies, or use --raw.",
    "transcript": "The model must return the complete transcript without omissions, or use --raw.",
    "summary": "The model must return a nonempty summary with the required structure and evidence, without omissions or private source IDs, or use --raw.",
}


def _output_message(code: str, reason: str) -> str:
    return f"{_OUTPUT_MESSAGES[code]} Validation reason: {reason}."


def _output_hint(reason: str) -> str:
    return _OUTPUT_HINTS[reason.split("_", 1)[0]]


def _output_reason(info: ErrorInfo) -> str | None:
    """Recognize only a complete trusted message for its output-invalid code."""
    if info.code not in _OUTPUT_MESSAGES or not isinstance(info.message, str):
        return None
    return next(
        (
            reason
            for reason in _OUTPUT_REASONS
            if info.message == _output_message(info.code, reason)
        ),
        None,
    )


def output_failure(reason: str) -> FormattingError:
    """Report a fixed validation reason without including model output."""
    if not isinstance(reason, str) or reason not in _OUTPUT_REASONS:
        raise ValueError("Invalid output validation reason")
    exc = classify_pi_failure(code="PI_OUTPUT_INVALID")
    exc.info = replace(
        exc.info,
        message=_output_message(exc.info.code, reason),
        hint=_output_hint(reason),
    )
    return exc


def translate_formatting_error(exc: FormattingError, provider: str) -> FormattingError:
    mapping = {
        "PI_OUTPUT_INVALID": "OPENROUTER_OUTPUT_INVALID",
        "PI_OUTPUT_LIMIT": "OPENROUTER_OUTPUT_INVALID",
        "PI_CONTEXT_LIMIT": "OPENROUTER_CONTEXT_LIMIT",
    }
    if provider in {"openrouter", "deepseek"} and exc.info.code in mapping:
        safe = (
            classify_deepseek_failure(
                mapping[exc.info.code].replace("OPENROUTER_", "DEEPSEEK_")
            )
            if provider == "deepseek"
            else classify_openrouter_failure(mapping[exc.info.code])
        )
        diagnostic = validate_summary_diagnostic(exc.info.summary_diagnostic)
        message = safe.info.message
        reason = _output_reason(exc.info)
        if reason is not None:
            message = _output_message(safe.info.code, reason)
        if diagnostic is not None:
            message = (
                "Summary synthesis capacity is insufficient."
                if diagnostic["stage"] == "synthesis"
                else "The formatter returned invalid summary notes."
            )
        safe.info = replace(
            safe.info,
            message=message,
            hint=_summary_hint(diagnostic)
            if diagnostic is not None
            else _output_hint(reason)
            if reason is not None
            else safe.info.hint,
            chunk_index=exc.info.chunk_index,
            chunk_total=exc.info.chunk_total,
            summary_diagnostic=exc.info.summary_diagnostic,
        )
        return safe
    return exc


class WarningCollector:
    def __init__(self):
        self._warnings: list[str] = []
        self._size = 0

    def warning(self, message: str):
        text = str(message)[: max(0, 65536 - self._size)]
        self._size += len(text)
        if text:
            self._warnings.append(text)

    def debug(self, message: str):
        pass

    def error(self, message: str):
        self.warning(message)

    @property
    def access_limited(self) -> bool:
        return any(
            recognized_error(text, YOUTUBE_PATTERNS, youtube=True)
            == "YOUTUBE_ACCESS_LIMITED"
            for text in self._warnings
        )


def _is_formatting_failure(code: str) -> bool:
    return (
        code.startswith(("PI_", "OPENROUTER_", "DEEPSEEK_"))
        or code == "CHUNK_LIMIT_EXCEEDED"
    )


def _summary_diagnostic_text(info: ErrorInfo) -> str:
    try:
        diagnostic = validate_summary_diagnostic(info.summary_diagnostic)
    except ValueError:
        return ""
    if diagnostic is None:
        return ""
    return " ".join(
        f"{key}={value}" for key, value in diagnostic.items() if value is not None
    )


def render_cli_error(exc: AppError) -> str:
    info = exc.info
    position = (
        f" (chunk {info.chunk_index}/{info.chunk_total})" if info.chunk_index else ""
    )
    result = f"error[{info.code}]: {info.message}{position}\n"
    detail = _summary_diagnostic_text(info)
    if detail:
        result += f"diagnostic: {detail}\n"
    if info.hint:
        result += f"hint: {info.hint}\n"
    if _is_formatting_failure(info.code):
        result += "warning: No model-processed transcript was returned. Retry with --raw for plain text without an AI model.\n"
    return result


def render_mcp_error(info: ErrorInfo) -> str:
    position = ""
    if (
        type(info.chunk_index) is int
        and type(info.chunk_total) is int
        and 1 <= info.chunk_index <= info.chunk_total <= 100000
    ):
        position = f" (chunk {info.chunk_index}/{info.chunk_total})"
    # Adapt only trusted Pi recovery text, not unrelated hints such as --raw-vtt.
    formatting_failure = _is_formatting_failure(info.code)
    hint, message = info.hint, info.message
    if formatting_failure:
        hint = hint.replace("--raw", 'output_format="plain_text"') if hint else None
        message = message.replace("--raw", 'output_format="plain_text"')
    if info.code == "CHUNK_LIMIT_EXCEEDED":
        message = message.split("; use --preview", 1)[0]
        hint = 'Raise server formatting.max_chunks explicitly, or request output_format="plain_text".'
    result = f"[{info.code}] {message}{position}" + (f"; hint: {hint}" if hint else "")
    detail = _summary_diagnostic_text(info)
    if detail:
        result += f"; diagnostic: {detail}"
    if formatting_failure:
        result += '; warning: No model-processed transcript was returned. Retry get_transcript with output_format="plain_text" for plain text without an AI model.'
    elif info.code == "MCP_TIMEOUT":
        result += '; warning: No transcript was returned. If Markdown was requested, retry with output_format="plain_text" to skip model processing.'
    return result


def decode_worker_error(payload: object) -> ErrorInfo:
    """Validate the private error envelope, never forward arbitrary child text."""
    if not isinstance(payload, dict) or set(payload) != set(
        ErrorInfo.__dataclass_fields__
    ):
        raise ValueError("Invalid worker error envelope")
    if payload["code"] not in CODES or payload["phase"] not in PHASES:
        raise ValueError("Invalid worker error code")
    for key in ("chunk_index", "chunk_total"):
        value = payload[key]
        if value is not None and (type(value) is not int or not 1 <= value <= 100000):
            raise ValueError("Invalid worker chunk position")
    index, total = payload["chunk_index"], payload["chunk_total"]
    if (index is None) != (total is None) or (index is not None and index > total):
        raise ValueError("Invalid worker chunk position")
    if type(payload["retryable"]) is not bool:
        raise ValueError("Invalid worker retry flag")
    messages = {
        "Expected a YouTube video URL.",
        "YouTube operation failed.",
        "Caption availability could not be fully verified.",
        "Expected one video result.",
        "Extracted video ID does not match the requested video.",
        # Retained so a worker and server from adjacent releases stay compatible.
        "no English VTT subtitles found",
        "no English subtitles found",
        "empty transcript",
        "active livestreams are not supported",
        "video has not started",
        "livestream processing is incomplete; try again later",
        "Missing WebVTT header.",
        "Captions are not valid UTF-8.",
        "Deno is required for YouTube extraction.",
        "Deno or EJS setup is not compatible.",
        "MCP Markdown output requires POSIX process supervision.",
        "Document exceeds the MCP size limit.",
        "Result exceeds the MCP size limit.",
        "Invalid private worker request.",
        "Invalid transcript segment range.",
        "Invalid transcript search query.",
        "Invalid transcript page cursor.",
        "Transcript page snapshot is no longer available.",
        "Transcript paging requires available snapshot storage.",
        "Invalid transcript page size.",
        "Worker operation failed.",
    }
    message = payload["message"]
    if not isinstance(message, str) or (
        message not in messages
        and not re.fullmatch(
            r"Invalid (?:caption block|timing in block) [0-9]+\.", message
        )
        and not re.fullmatch(
            r"no (?:VTT )?captions found for requested language: [A-Za-z0-9-]{1,64}",
            message,
        )
    ):
        message = "Worker operation failed."
    hints = set(HINTS.values()) | {
        "Use an HTTP(S) watch, shorts, embed, or youtu.be URL.",
        "Check permitted access and supported yt-dlp/runtime setup.",
        "Check permitted browser access and supported runtime setup.",
        "No matching captions were returned; availability is not guaranteed.",
        "Use --raw-vtt to inspect captions separately.",
        "Install Deno >=2.3.0 and run --doctor.",
        "Install compatible Deno/EJS components and run --doctor.",
        "Use the deterministic CLI for larger transcripts.",
        "Use plain_text output on this platform.",
        'Use get_transcript(mode="full", output_format="plain_text") with the same language.',
        'Use get_transcript(mode="full", output_format="plain_text"); check cache settings or run --doctor.',
        "Verify the same URL, mode, and language, then restart with cursor=null; if it fails again, use plain text.",
        "The snapshot was evicted or replaced; retry from the first page or use plain text.",
    }
    hint = (
        payload["hint"]
        if isinstance(payload["hint"], str) and payload["hint"] in hints
        else None
    )
    code = payload["code"]
    diagnostic = validate_summary_diagnostic(payload["summary_diagnostic"])
    if diagnostic is not None and code not in {
        "PI_OUTPUT_INVALID",
        "PI_CONTEXT_LIMIT",
        "OPENROUTER_OUTPUT_INVALID",
        "OPENROUTER_CONTEXT_LIMIT",
        "DEEPSEEK_OUTPUT_INVALID",
        "DEEPSEEK_CONTEXT_LIMIT",
    }:
        raise ValueError("Invalid summary diagnostic code")
    if diagnostic is not None and (diagnostic["stage"] == "synthesis") != code.endswith(
        "CONTEXT_LIMIT"
    ):
        raise ValueError("Invalid summary diagnostic stage")
    if _is_formatting_failure(code):
        safe = (
            classify_deepseek_failure(code)
            if code.startswith("DEEPSEEK_")
            else classify_openrouter_failure(code)
            if code.startswith("OPENROUTER_")
            else classify_pi_failure(code=code)
        ).info
        message, hint = safe.message, safe.hint
        reason = _output_reason(replace(safe, message=payload["message"]))
        if reason is not None:
            message, hint = _output_message(code, reason), _output_hint(reason)
        if code == "CHUNK_LIMIT_EXCEEDED" and isinstance(payload["message"], str):
            counts = re.fullmatch(
                r"formatting requires ([1-9][0-9]{0,5}) (?:chunks|model calls), exceeding max-chunks "
                r"([1-9][0-9]{0,3}); use --preview, --raw, or explicitly raise the cap",
                payload["message"],
            )
            if counts:
                try:
                    required, cap = int(counts[1]), int(counts[2])
                except ValueError:
                    pass
                else:
                    if cap <= 1000 and cap < required <= 100000:
                        message = payload["message"]
    if diagnostic is not None:
        hint = _summary_hint(diagnostic)
        message = (
            "Summary synthesis capacity is insufficient."
            if diagnostic["stage"] == "synthesis"
            else "The formatter returned invalid summary notes."
        )
    return ErrorInfo(
        code,
        message,
        hint,
        payload["phase"],
        payload["retryable"],
        payload["chunk_index"],
        payload["chunk_total"],
        diagnostic,
    )


def safe_diagnostic_fields(exc: AppError, **fields: Any) -> dict[str, str]:
    """Return only fields with constrained vocabularies; discard arbitrary caller text."""
    safe = {
        "code": exc.info.code if exc.info.code in CODES else "INTERNAL_ERROR",
        "phase": exc.info.phase if exc.info.phase in PHASES else "mcp_worker",
    }
    for key in ("chunk_index", "chunk_total"):
        value = getattr(exc.info, key)
        if value is not None:
            safe[key] = str(value)
    for key in ("http_status", "retry_count", "line"):
        value = fields.get(key)
        if type(value) is int and 0 <= value <= 100000:
            safe[key] = str(value)
    for key in ("library_version", "pi_version"):
        value = fields.get(key)
        if isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", value):
            safe[key] = value
    value = fields.get("stop_reason")
    if value in (
        "stop",
        "length",
        "error",
        "aborted",
        "pending",
        "toolUse",
        "deferred",
    ):
        safe["stop_reason"] = value
    value = fields.get("errno")
    if type(value) is int and value in errno.errorcode:
        safe["errno"] = errno.errorcode[value]
    detail = _summary_diagnostic_text(exc.info)
    if detail:
        safe["summary"] = detail
    elif exc.info.summary_diagnostic is None:
        reason = _output_reason(exc.info)
        if reason is not None:
            safe["validation_reason"] = reason
    return safe


def render_diagnostics(exc: AppError, **fields: Any) -> str:
    safe = safe_diagnostic_fields(exc, **fields)
    return "diagnostic: " + " ".join(f"{k}={v}" for k, v in safe.items()) + "\n"
