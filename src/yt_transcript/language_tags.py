"""Caption track language normalization and compatibility helpers."""

from collections.abc import Iterator, Mapping
from urllib.parse import parse_qs, urlsplit

from .config import validate_language_tag
from .errors import AppError


def _valid_tag(value: object) -> str | None:
    try:
        return validate_language_tag(value)
    except AppError:
        return None


def _url_values(formats: object, parameter: str) -> Iterator[str]:
    if not isinstance(formats, (list, tuple)):
        return
    for item in formats:
        if not isinstance(item, Mapping):
            continue
        url = item.get("url")
        if not isinstance(url, str) or not url:
            continue
        try:
            query = parse_qs(urlsplit(url).query, keep_blank_values=True)
        except ValueError:
            continue
        yield from query.get(parameter, [])


def _url_language(formats: object, parameter: str) -> str | None:
    for value in _url_values(formats, parameter):
        tag = _valid_tag(value)
        if tag is not None:
            return tag
    return None


def _strip_source_suffix(value: str, source: str | None) -> str | None:
    """Remove the source key yt-dlp appends to translated manual tracks."""
    if source is None:
        return None
    parts = value.split("-")
    source_parts = source.lower().split("-")
    for index in range(1, len(parts) - len(source_parts) + 1):
        if [
            part.lower() for part in parts[index : index + len(source_parts)]
        ] == source_parts:
            candidate = _valid_tag("-".join(parts[:index]))
            if candidate is not None:
                return candidate
    return None


def normalize_track_language(
    raw_key: str,
    formats: object,
    *,
    fallback: str | None = None,
) -> str | None:
    """Derive one strict BCP-47 language tag for an upstream caption track."""
    source = _url_language(formats, "lang")
    for value in _url_values(formats, "tlang"):
        target = _strip_source_suffix(value, source)
        if target is not None:
            return target
        translated = _valid_tag(value)
        if translated is not None:
            return translated
    if isinstance(raw_key, str):
        target = _strip_source_suffix(raw_key, source)
        if target is not None:
            return target
    valid_key = _valid_tag(raw_key)
    if valid_key is not None:
        return valid_key
    if source is not None:
        return source
    if isinstance(raw_key, str):
        parts = raw_key.split("-")
        for end in range(len(parts) - 1, 0, -1):
            candidate = _valid_tag("-".join(parts[:end]))
            if candidate is not None:
                return candidate
    if fallback is not None:
        return _valid_tag(fallback)
    return None


def target_matches(language: str, target: str, *, strict: bool = False) -> bool:
    """Return whether a normalized language matches one request target."""
    normalized, requested = language.lower(), target.lower()
    if strict:
        return normalized == requested or normalized == requested + "-orig"
    return normalized == requested or normalized.startswith(requested + "-")


def language_compatible(cached: str, requested: str) -> bool:
    """Match a stored caption language against a paging request's target."""
    normalized, target = cached.lower(), requested.lower()
    if normalized == target or normalized.startswith(target + "-"):
        return True
    if "-" in target:
        primary = target.split("-", 1)[0]
        return normalized == primary or normalized == primary + "-orig"
    return False
