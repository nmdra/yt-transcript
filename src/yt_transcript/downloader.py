"""Validated YouTube URLs and ranked caption VTT tracks."""

import re
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

from yt_dlp import YoutubeDL

from .chapters import snapshot_chapters
from .config import validate_language_tag
from .errors import (
    AppError,
    ErrorInfo,
    TranscriptError,
    WarningCollector,
    classify_ytdlp_error,
)
from .language_tags import normalize_track_language, target_matches
from .metadata import VideoMetadata, extract_video_metadata


@dataclass(frozen=True)
class CaptionTrack:
    key: str
    language: str
    automatic: bool
    translated: bool | None
    label: str | None
    formats: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class CaptionTrackList:
    video_id: str
    tracks: tuple[CaptionTrack, ...]


def validate_youtube_url(url: str) -> str:
    def invalid():
        return TranscriptError(
            ErrorInfo(
                "INVALID_URL",
                "Expected a YouTube video URL.",
                "Use an HTTP(S) watch, shorts, embed, or youtu.be URL.",
                "config",
            )
        )

    if len(url) > 4096 or any(ord(c) <= 32 for c in url):
        raise invalid()
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in ("http", "https")
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port is not None
        ):
            raise invalid()
        if parsed.hostname not in (
            "youtube.com",
            "www.youtube.com",
            "m.youtube.com",
            "youtu.be",
        ):
            raise invalid()
        if parsed.hostname == "youtu.be":
            video_id = parsed.path[1:]
        elif parsed.path == "/watch":
            ids = parse_qs(parsed.query).get("v", [])
            if len(ids) != 1:
                raise invalid()
            video_id = ids[0]
        else:
            match = re.fullmatch(
                r"/(?:shorts|embed)/([A-Za-z0-9_-]{11})/?", parsed.path
            )
            if not match:
                raise invalid()
            video_id = match[1]
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            raise invalid()
    except ValueError:
        raise invalid() from None
    return f"https://www.youtube.com/watch?v={video_id}"


def _track_label(formats: tuple[dict[str, Any], ...]) -> str | None:
    for item in formats:
        label = item.get("name")
        if isinstance(label, str) and label.strip():
            return label
    return None


def _caption_candidates(
    info: Mapping[str, Any], target: str, *, strict: bool = False
) -> tuple[list[tuple[int, int, str, str, CaptionTrack]], bool]:
    """Rank tracks for a target language using normalized track languages.

    A normal scan accepts the target tag and its region, script, or `-orig` extensions.
    A strict scan accepts only the target tag and its `-orig` marker, so a fallback never
    substitutes a different variant, such as `zh-Hans` for a `zh-Hant` request.
    """
    candidates: list[tuple[int, int, str, str, CaptionTrack]] = []
    matched = False
    for automatic, source in ((False, "subtitles"), (True, "automatic_captions")):
        tracks = info.get(source) or {}
        if not isinstance(tracks, Mapping):
            continue
        for language_key, formats in tracks.items():
            if not isinstance(language_key, str) or not isinstance(
                formats, list | tuple
            ):
                continue
            translated = uses_translated_track(formats)
            normalized = normalize_track_language(language_key, formats)
            if normalized is None:
                # Last-resort fallback applies only when the raw key itself matches
                # an explicit request. Curated listings omit underivable tracks.
                if target_matches(language_key, target, strict=strict):
                    normalized = normalize_track_language(
                        language_key, formats, fallback=target
                    )
                    if normalized is None:
                        continue
                else:
                    continue
            normalized_lower = normalized.lower()
            if not target_matches(normalized_lower, target, strict=strict):
                continue
            matched = True
            usable = tuple(f for f in formats if isinstance(f, dict))
            vtt = tuple(f for f in usable if f.get("ext") == "vtt")
            if not vtt:
                continue
            is_translated = translated is True
            if is_translated:
                rank = 6
            elif not automatic:
                rank = 0 if normalized_lower == target else 1
            elif normalized_lower == target + "-orig":
                rank = 2
            elif normalized_lower.endswith("-orig"):
                rank = 3
            elif normalized_lower == target:
                rank = 4
            else:
                rank = 5
            track = CaptionTrack(
                language_key,
                normalized,
                automatic,
                translated,
                _track_label(usable),
                vtt,
            )
            candidates.append(
                (
                    rank,
                    int(automatic) if rank == 6 else 0,
                    normalized_lower,
                    language_key,
                    track,
                )
            )
    return candidates, matched


def select_caption_track(info: Mapping[str, Any], language: str = "en") -> CaptionTrack:
    requested = validate_language_tag(language).lower()
    candidates, matched = _caption_candidates(info, requested)
    if not candidates and "-" in requested:
        # A region or script request falls back to its primary subtag, and only to that
        # exact normalized tag. Asking for "en-US" reaches "en" or "en-orig" instead of
        # failing, and asking for "zh-Hant" never returns "zh-Hans".
        candidates, fallback_matched = _caption_candidates(
            info, requested.split("-", 1)[0], strict=True
        )
        matched = matched or fallback_matched
    if not candidates:
        code = "NO_VTT" if matched else "NO_CAPTIONS"
        message = (
            f"no VTT captions found for requested language: {language}"
            if matched
            else f"no captions found for requested language: {language}"
        )
        raise TranscriptError(
            ErrorInfo(
                code,
                message,
                "No matching captions were returned; availability is not guaranteed.",
                "caption_select",
            )
        )
    return min(candidates, key=lambda candidate: candidate[:4])[4]


def uses_translated_track(formats: object) -> bool | None:
    """Report caption provenance from the selected format URLs, never key shape."""
    if not isinstance(formats, (list, tuple)):
        return None
    usable = False
    for item in formats:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or not url:
            continue
        try:
            query = parse_qs(urlsplit(url).query, keep_blank_values=True)
        except ValueError:
            continue
        usable = True
        if "tlang" in query:
            return True
    return False if usable else None


@dataclass(frozen=True)
class DownloadedCaptions:
    vtt: bytes
    language: str
    automatic: bool
    metadata: VideoMetadata
    translated: bool | None = None


def retry_delay(n: int) -> int:
    # yt-dlp 2026.8.19 calls sleep_func with count - 1.
    return 2 ** min(max(n, 0), 2)


def ensure_deno() -> None:
    executable = shutil.which("deno")
    if not executable:
        raise TranscriptError(
            ErrorInfo(
                "RUNTIME_MISSING",
                "Deno is required for YouTube extraction.",
                "Install Deno >=2.3.0 and run --doctor.",
                "runtime_check",
            )
        )
    try:
        with TemporaryDirectory() as cwd:
            result = subprocess.run(
                [executable, "--version"],
                cwd=cwd,
                capture_output=True,
                timeout=5,
                check=False,
            )
        match = re.search(rb"deno (\d+)\.(\d+)\.(\d+)", result.stdout)
        if (
            result.returncode
            or not match
            or tuple(int(x) for x in match.groups()) < (2, 3, 0)
        ):
            raise ValueError
        from importlib.metadata import PackageNotFoundError, requires, version

        try:
            installed = version("yt-dlp-ejs")
            pins = [
                re.match(r"yt-dlp-ejs==([0-9.]+)(?:;|$)", requirement)
                for requirement in (requires("yt-dlp") or [])
            ]
            if any(pin and pin[1] != installed for pin in pins):
                raise ValueError
        except PackageNotFoundError:
            raise ValueError from None
    except OSError, ValueError, subprocess.TimeoutExpired:
        raise TranscriptError(
            ErrorInfo(
                "RUNTIME_INCOMPATIBLE",
                "Deno or EJS setup is not compatible.",
                "Install compatible Deno/EJS components and run --doctor.",
                "runtime_check",
            )
        ) from None


def _base_options(logger: WarningCollector, template: str) -> dict[str, Any]:
    return {
        # Extraction is process=False; these flags surface omitted-track warnings.
        # Only the selected source remains enabled at the processing/download step.
        "writesubtitles": True,
        "writeautomaticsub": True,
        "skip_download": True,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "logger": logger,
        "outtmpl": template,
        "subtitlesformat": "vtt",
        "cachedir": False,
        "remote_components": set(),
        "ignoreerrors": False,
        "postprocessors": [],
        "writethumbnail": False,
        "writeinfojson": False,
        "socket_timeout": 30,
        "retries": 3,
        "extractor_retries": 3,
        "retry_sleep_functions": {"http": retry_delay, "extractor": retry_delay},
    }


_LIVE_MESSAGES = {
    "is_live": "active livestreams are not supported",
    "is_upcoming": "video has not started",
    "post_live": "livestream processing is incomplete; try again later",
}


def _reject_unsupported(info: Mapping[str, Any], phase: str) -> None:
    if info.get("_type", "video") != "video":
        raise TranscriptError(
            ErrorInfo(
                "YOUTUBE_EXTRACT_FAILED",
                "Expected one video result.",
                phase=phase,
            )
        )
    if info.get("live_status") in _LIVE_MESSAGES:
        raise TranscriptError(
            ErrorInfo(
                "UNSUPPORTED_LIVESTREAM",
                _LIVE_MESSAGES[str(info["live_status"])],
                phase=phase,
            )
        )


def list_caption_tracks(
    url: str, *, include_translated: bool = False
) -> CaptionTrackList:
    """List curated VTT-capable caption tracks without downloading captions."""
    if type(include_translated) is not bool:
        raise ValueError("Invalid translation listing option.")
    canonical = validate_youtube_url(url)
    video_id = canonical.split("v=", 1)[1]
    ensure_deno()
    logger = WarningCollector()
    phase = "metadata_extract"
    with TemporaryDirectory(prefix="yt-transcript-") as directory:
        root = Path(directory).resolve()
        options = _base_options(logger, str(root / "captions.%(ext)s"))
        try:
            with YoutubeDL(cast(Any, options)) as ydl:
                info: Any = ydl.extract_info(canonical, download=False, process=False)
                if not isinstance(info, dict):
                    raise ValueError
                _reject_unsupported(info, phase)
                phase = "caption_select"
                tracks = _unique_tracks(info, include_translated=include_translated)
                if not tracks and logger.access_limited:
                    raise TranscriptError(
                        ErrorInfo(
                            "YOUTUBE_ACCESS_LIMITED",
                            "Caption availability could not be fully verified.",
                            "Check permitted browser access and supported runtime setup.",
                            phase,
                        )
                    )
        except AppError:
            raise
        except Exception as exc:
            raise classify_ytdlp_error(exc, phase=phase) from None
    return CaptionTrackList(video_id, tracks)


def _unique_tracks(
    info: Mapping[str, Any], *, include_translated: bool = False
) -> tuple[CaptionTrack, ...]:
    """Keep one curated track per normalized language and provenance."""
    found: dict[str, tuple[tuple[bool, bool], CaptionTrack]] = {}
    for automatic, source in ((False, "subtitles"), (True, "automatic_captions")):
        tracks = info.get(source) or {}
        if not isinstance(tracks, Mapping):
            continue
        for language_key, formats in tracks.items():
            if not isinstance(language_key, str) or not isinstance(
                formats, list | tuple
            ):
                continue
            usable = tuple(f for f in formats if isinstance(f, dict))
            vtt = tuple(f for f in usable if f.get("ext") == "vtt")
            if not vtt:
                continue
            normalized = normalize_track_language(language_key, formats)
            if normalized is None:
                continue
            translated = uses_translated_track(formats)
            track = CaptionTrack(
                language_key,
                normalized,
                automatic,
                translated,
                _track_label(usable),
                vtt,
            )
            preference = (translated is True, automatic)
            key = normalized.lower()
            current = found.get(key)
            if current is None or preference < current[0]:
                found[key] = (preference, track)
    tracks = [entry[1] for entry in found.values()]
    native = [track for track in tracks if track.translated is not True]
    if not include_translated and native:
        tracks = native
    return tuple(
        sorted(
            tracks,
            key=lambda t: (
                t.automatic,
                t.translated is True,
                t.language.lower(),
                t.key,
            ),
        )
    )


def download_caption_vtt(
    url: str, *, language: str = "en", verbose: bool = False
) -> DownloadedCaptions:
    canonical = validate_youtube_url(url)
    ensure_deno()
    logger = WarningCollector()
    phase = "metadata_extract"
    with TemporaryDirectory(prefix="yt-transcript-") as directory:
        root = Path(directory).resolve()
        options = _base_options(logger, str(root / "captions.%(ext)s"))
        try:
            with YoutubeDL(cast(Any, options)) as ydl:
                info: Any = ydl.extract_info(canonical, download=False, process=False)
                if not isinstance(info, dict) or info.get("_type", "video") != "video":
                    raise TranscriptError(
                        ErrorInfo(
                            "YOUTUBE_EXTRACT_FAILED",
                            "Expected one video result.",
                            phase=phase,
                        )
                    )
                messages = {
                    "is_live": "active livestreams are not supported",
                    "is_upcoming": "video has not started",
                    "post_live": "livestream processing is incomplete; try again later",
                }
                if info.get("live_status") in messages:
                    raise TranscriptError(
                        ErrorInfo(
                            "UNSUPPORTED_LIVESTREAM",
                            messages[info["live_status"]],
                            phase=phase,
                        )
                    )
                phase = "caption_select"
                try:
                    track = select_caption_track(info, language)
                except TranscriptError:
                    if logger.access_limited:
                        raise TranscriptError(
                            ErrorInfo(
                                "YOUTUBE_ACCESS_LIMITED",
                                "Caption availability could not be fully verified.",
                                "Check permitted browser access and supported runtime setup.",
                                phase,
                            )
                        ) from None
                    raise
                chapter_input = snapshot_chapters(info.get("chapters"))
                narrowed = dict(info)
                narrowed.pop("chapters", None)
                narrowed["subtitles"] = (
                    {} if track.automatic else {track.key: list(track.formats)}
                )
                narrowed["automatic_captions"] = (
                    {track.key: list(track.formats)} if track.automatic else {}
                )
                ydl.params.update(
                    writesubtitles=not track.automatic,
                    writeautomaticsub=track.automatic,
                    subtitleslangs=["^" + re.escape(track.key) + "$"],
                )
                phase = "subtitle_download"
                processed = ydl.process_ie_result(cast(Any, narrowed), download=True)
                requested = processed.get("requested_subtitles") or {}
                if set(requested) != {track.key}:
                    raise ValueError
                selected = requested[track.key]
                path = Path(selected["filepath"])
                resolved = path.resolve(strict=True)
                if (
                    selected.get("ext") != "vtt"
                    or not resolved.is_relative_to(root)
                    or resolved.suffix.lower() != ".vtt"
                    or not resolved.is_file()
                ):
                    raise ValueError
                files = list(root.glob("*.vtt"))
                if len(files) != 1 or files[0].resolve() != resolved:
                    raise ValueError
                raw = resolved.read_bytes()
                if not raw:
                    raise ValueError
                metadata = extract_video_metadata(
                    processed, canonical_url=canonical, chapter_input=chapter_input
                )
                return DownloadedCaptions(
                    raw,
                    track.language,
                    track.automatic,
                    metadata,
                    track.translated,
                )
        except AppError:
            raise
        except Exception as exc:
            raise classify_ytdlp_error(exc, phase=phase) from None
