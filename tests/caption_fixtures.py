"""Synthetic yt-dlp caption dictionaries for offline regression tests."""

from typing import Any

VIDEO_ID = "GO6j8jXP1qQ"
URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"


def _formats(
    name: str,
    *,
    lang: str | None = None,
    tlang: str | None = None,
    label: str | None = None,
) -> list[dict[str, Any]]:
    query = "&".join(
        f"{key}={value}"
        for key, value in (("lang", lang), ("tlang", tlang))
        if value is not None
    )
    url = f"https://example.test/captions/{name}.vtt"
    if query:
        url = f"{url}?{query}"
    item: dict[str, Any] = {"ext": "vtt", "url": url}
    if label is not None:
        item["name"] = label
    return [item]


def synthetic_caption_info(
    *, include_standard: bool = False, include_translations: bool = True
) -> dict[str, Any]:
    """Build a fresh caption dictionary mirroring the observed malformed-key video.

    Manual and standard tracks are in ``subtitles``; automatic original and
    translated tracks are in ``automatic_captions``. Translation URLs carry the
    authoritative ``tlang`` query parameter.
    """
    subtitles: dict[str, list[dict[str, Any]]] = {
        "en-7jQRn4PZiBI": _formats("manual-en", lang="en", label="English (manual)"),
    }
    automatic: dict[str, list[dict[str, Any]]] = {
        "en-orig": _formats("auto-en-orig", lang="en", label="English (Original)"),
        "en-en-7jQRn4PZiBI": _formats(
            "translated-en", lang="en", label="English from English"
        ),
    }
    if include_translations:
        automatic["af-en-7jQRn4PZiBI"] = _formats(
            "translated-af",
            lang="en",
            tlang="af-en-7jQRn4PZiBI",
            label="Afrikaans from English",
        )
    if include_standard:
        subtitles.update(
            {
                "en": _formats("manual-en-exact", lang="en"),
                "en-US": _formats("manual-en-US", lang="en-US"),
                "zh-Hans": _formats("manual-zh-Hans", lang="zh-Hans"),
                "zh-Hant": _formats("manual-zh-Hant", lang="zh-Hant"),
                "pt-PT": _formats("manual-pt-PT", lang="pt-PT"),
                "yue": _formats("manual-yue", lang="yue"),
            }
        )
    return {
        "id": VIDEO_ID,
        "title": "Synthetic caption fixture",
        "subtitles": subtitles,
        "automatic_captions": automatic,
    }
