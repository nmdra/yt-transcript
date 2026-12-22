import pytest

from yt_transcript.downloader import select_caption_track, validate_youtube_url
from yt_transcript.errors import TranscriptError

ID = "abcdefghijk"


@pytest.mark.parametrize(
    "url",
    [
        f"https://youtu.be/{ID}",
        f"http://m.youtube.com/watch?v={ID}&list=abc",
        f"https://youtube.com/shorts/{ID}",
        f"https://www.youtube.com/embed/{ID}",
    ],
)
def test_urls(url):
    assert validate_youtube_url(url) == f"https://www.youtube.com/watch?v={ID}"


@pytest.mark.parametrize(
    "url",
    [
        "abcdefghijk",
        "https://youtube.com.evil/watch?v=abcdefghijk",
        "https://user@youtube.com/watch?v=abcdefghijk",
        "https://@youtube.com/watch?v=abcdefghijk",
        "https://:@youtube.com/watch?v=abcdefghijk",
        "https://youtube.com/playlist?list=abc",
        "https://youtube.com/channel/abc",
        "ftp://youtu.be/abcdefghijk",
        "https://youtu.be/abcdefghijk/extra",
    ],
)
def test_bad_urls(url):
    with pytest.raises(TranscriptError):
        validate_youtube_url(url)


@pytest.mark.parametrize("first_available", range(6))
def test_caption_priority_order(first_available):
    ordered = [
        ("subtitles", "en"),
        ("subtitles", "en-GB"),
        ("automatic_captions", "en-orig"),
        ("automatic_captions", "en-GB-orig"),
        ("automatic_captions", "en"),
        ("automatic_captions", "en-GB"),
    ]
    info = {"subtitles": {}, "automatic_captions": {}}
    for source, language in reversed(ordered[first_available:]):
        info[source][language] = [{"ext": "vtt"}]
    track = select_caption_track(info)
    source, language = ordered[first_available]
    assert track.language == language
    assert track.automatic == (source == "automatic_captions")


def test_caption_priority_preserves_case_and_lexical_ties():
    formats = [{"ext": "vtt"}]
    assert (
        select_caption_track(
            {"subtitles": {"en-US": formats, "en-GB": formats}}
        ).language
        == "en-GB"
    )
    assert (
        select_caption_track({"subtitles": {"en": formats, "EN": formats}}).language
        == "EN"
    )


@pytest.mark.parametrize(
    "key,pattern",
    [("en", "^en$"), ("fr-en", "^fr-en$"), ("zh-Hans", "^zh-Hans$")],
)
def test_real_upstream_selection(key, pattern):
    from typing import Any, cast

    from yt_dlp import YoutubeDL

    from yt_transcript.downloader import retry_delay

    assert [retry_delay(n) for n in range(5)] == [1, 2, 4, 4, 4]
    with YoutubeDL(
        cast(
            Any,
            {
                "quiet": True,
                "writesubtitles": True,
                "subtitleslangs": [pattern],
                "subtitlesformat": "vtt",
                "cachedir": False,
            },
        )
    ) as ydl:
        selected = ydl.process_subtitles(
            ID, {key: [{"ext": "vtt", "url": "synthetic"}]}, {}
        )
    assert selected is not None and selected[key]["ext"] == "vtt"


def test_download_orchestration(monkeypatch):
    from pathlib import Path

    import yt_transcript.downloader as module

    calls = []
    roots = []

    class FakeDL:
        def __init__(self, params):
            self.params = params
            roots.append(Path(params["outtmpl"]).parent)
            assert params["socket_timeout"] == 30
            assert params["retries"] == params["extractor_retries"] == 3
            assert params["skip_download"] and params["cachedir"] is False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, url, **kwargs):
            calls.append(("extract", kwargs))
            return {
                "id": ID,
                "duration": 10,
                "chapters": [{"title": "Original", "start_time": 0}],
                "description": "Extracted description",
                "automatic_captions": {
                    "en-orig": [{"ext": "vtt", "url": "synthetic"}, {"ext": "srt"}]
                },
                "subtitles": {},
            }

        def process_ie_result(self, info, **kwargs):
            calls.append(("process", kwargs))
            assert info["description"] == "Extracted description"
            assert "chapters" not in info
            info["chapters"] = [{"title": "<Untitled Chapter 1>", "start_time": 0}]
            assert not info["subtitles"]
            assert list(info["automatic_captions"]) == ["en-orig"]
            assert len(info["automatic_captions"]["en-orig"]) == 1
            assert (
                self.params["writeautomaticsub"] and not self.params["writesubtitles"]
            )
            path = roots[0] / "captions.en-orig.vtt"
            path.write_bytes(b"WEBVTT\r\n\r\n00:00.000 --> 00:01.000\r\nhello\r\n")
            return {
                **info,
                "requested_subtitles": {
                    "en-orig": {"ext": "vtt", "filepath": str(path)}
                },
                "description": "Processed description\nhttps://example.test/\n",
            }

    monkeypatch.setattr(module, "ensure_deno", lambda: None)
    monkeypatch.setattr(module, "YoutubeDL", FakeDL)
    result = module.download_caption_vtt(f"https://youtu.be/{ID}")
    assert result.vtt.endswith(b"hello\r\n")
    assert result.metadata.chapters[0].title == "Original"
    assert (
        result.metadata.description == "Processed description\nhttps://example.test/\n"
    )
    assert calls == [
        ("extract", {"download": False, "process": False}),
        ("process", {"download": True}),
    ]
    assert not roots[0].exists()


def test_list_caption_tracks_ranks_without_download(monkeypatch):
    import yt_transcript.downloader as module

    calls = []

    class FakeDL:
        def __init__(self, params):
            assert params["skip_download"] and params["cachedir"] is False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, url, **kwargs):
            calls.append((url, kwargs))
            return {
                "id": ID,
                "subtitles": {"en": [{"ext": "vtt", "url": "https://example.test/en"}]},
                "automatic_captions": {
                    "en": [{"ext": "vtt", "url": "https://example.test/en-auto"}],
                    "es": [{"ext": "vtt", "url": "https://example.test/es?tlang=es"}],
                    "de": [{"ext": "srt", "url": "https://example.test/de"}],
                },
            }

    monkeypatch.setattr(module, "ensure_deno", lambda: None)
    monkeypatch.setattr(module, "YoutubeDL", FakeDL)
    listing = module.list_caption_tracks(f"https://youtu.be/{ID}")
    assert listing.video_id == ID
    assert [
        (track.language, track.automatic, track.translated) for track in listing.tracks
    ] == [("en", False, False)]
    translated = module.list_caption_tracks(
        f"https://youtu.be/{ID}", include_translated=True
    )
    assert [
        (track.language, track.automatic, track.translated)
        for track in translated.tracks
    ] == [("en", False, False), ("es", True, True)]
    canonical = f"https://www.youtube.com/watch?v={ID}"
    assert calls == [
        (canonical, {"download": False, "process": False}),
        (canonical, {"download": False, "process": False}),
    ]


@pytest.fixture
def fake_download(monkeypatch, tmp_path):
    from pathlib import Path
    from types import SimpleNamespace

    from yt_transcript import downloader as module

    state = SimpleNamespace(
        info={
            "id": ID,
            "subtitles": {"en": [{"ext": "vtt"}]},
            "automatic_captions": {},
        },
        failure=None,
        path_mode="normal",
        processed=0,
        root=None,
        params=None,
        warning=None,
    )

    class FakeDL:
        def __init__(self, params):
            self.params = params
            state.params = params
            state.root = Path(params["outtmpl"]).parent

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, *args, **kwargs):
            if state.warning:
                self.params["logger"].warning(state.warning)
            return state.info

        def process_ie_result(self, info, **kwargs):
            state.processed += 1
            assert "chapters" not in info
            if state.failure:
                raise state.failure
            language = next(iter(info["subtitles"] or info["automatic_captions"]))
            path = state.root / "captions.en.vtt"
            if state.path_mode == "outside":
                path = tmp_path / "outside.vtt"
            if state.path_mode != "missing":
                path.write_bytes(b"" if state.path_mode == "empty" else b"WEBVTT\n")
            if state.path_mode == "multiple":
                (state.root / "extra.vtt").write_bytes(b"WEBVTT\n")
            return {
                **info,
                "requested_subtitles": {
                    language: {
                        "filepath": str(path),
                        "ext": "srt" if state.path_mode == "nonvtt" else "vtt",
                    }
                },
            }

    monkeypatch.setattr(module, "ensure_deno", lambda: None)
    monkeypatch.setattr(module, "YoutubeDL", FakeDL)
    return state


@pytest.mark.parametrize(
    "status,accepted",
    [
        ("is_live", False),
        ("is_upcoming", False),
        ("post_live", False),
        ("was_live", True),
        ("not_live", True),
        (None, True),
        ("unknown", True),
    ],
)
def test_livestream_guard(fake_download, status, accepted):
    from yt_transcript.downloader import download_caption_vtt

    fake_download.info["live_status"] = status
    if accepted:
        download_caption_vtt(f"https://youtu.be/{ID}")
        assert fake_download.processed == 1
    else:
        with pytest.raises(TranscriptError) as exc:
            download_caption_vtt(f"https://youtu.be/{ID}")
        assert exc.value.info.code == "UNSUPPORTED_LIVESTREAM"
        assert fake_download.processed == 0
    assert not fake_download.root.exists()


@pytest.mark.parametrize("mode", ["missing", "empty", "outside", "multiple", "nonvtt"])
def test_file_validation(fake_download, mode):
    from yt_transcript.downloader import download_caption_vtt

    fake_download.path_mode = mode
    with pytest.raises(TranscriptError) as exc:
        download_caption_vtt(f"https://youtu.be/{ID}")
    assert exc.value.info.code == "SUBTITLE_DOWNLOAD_FAILED"
    assert not fake_download.root.exists()


@pytest.mark.parametrize(
    "warning,code",
    [
        ("ordinary secret warning", "NO_CAPTIONS"),
        (
            "Some web client subtitles require a PO Token which was not provided. private secret",
            "YOUTUBE_ACCESS_LIMITED",
        ),
    ],
)
def test_warning_missing_captions(fake_download, warning, code):
    from yt_transcript.downloader import download_caption_vtt

    fake_download.info["subtitles"] = {}
    fake_download.warning = warning
    with pytest.raises(TranscriptError) as exc:
        download_caption_vtt(f"https://youtu.be/{ID}")
    assert exc.value.info.code == code
    assert fake_download.processed == 0


@pytest.mark.parametrize(
    "chapters", ["bad", [None], [{"title": "x", "start_time": True}]]
)
def test_optional_malformed_chapters_do_not_reach_processor(fake_download, chapters):
    from yt_transcript.downloader import download_caption_vtt

    fake_download.info["chapters"] = chapters
    result = download_caption_vtt(f"https://youtu.be/{ID}")
    assert result.metadata.chapter_status == "invalid"
    assert not result.metadata.chapters and fake_download.processed == 1


def test_manual_options_and_valid_warning(fake_download):
    from yt_transcript.downloader import download_caption_vtt

    fake_download.warning = "unknown secret warning"
    download_caption_vtt(f"https://youtu.be/{ID}")
    assert fake_download.params["writesubtitles"]
    assert not fake_download.params["writeautomaticsub"]
    assert fake_download.params["subtitleslangs"] == ["^en$"]
    assert fake_download.params["remote_components"] == set()
    assert not fake_download.root.exists()


def test_subtitle_failure_no_retry(fake_download):
    from yt_dlp.utils import DownloadError

    from yt_transcript.downloader import download_caption_vtt

    fake_download.failure = DownloadError("private secret")
    with pytest.raises(TranscriptError) as exc:
        download_caption_vtt(f"https://youtu.be/{ID}")
    assert exc.value.info.code == "SUBTITLE_DOWNLOAD_FAILED"
    assert fake_download.processed == 1
    assert not fake_download.root.exists()


def test_ranking():
    vtt = [{"ext": "vtt", "url": "private"}]
    info = {
        "subtitles": {"en-z": vtt, "en-a": vtt, "en": vtt},
        "automatic_captions": {"en-orig": vtt, "en": vtt},
    }
    assert select_caption_track(info).language == "en"
    del info["subtitles"]["en"]
    assert select_caption_track(info).language == "en-a"
    info["subtitles"] = {}
    assert select_caption_track(info).language == "en-orig"
    del info["automatic_captions"]["en-orig"]
    info["automatic_captions"]["en-GB-orig"] = vtt
    assert select_caption_track(info).language == "en-GB-orig"
    del info["automatic_captions"]["en-GB-orig"]
    assert select_caption_track(info).language == "en"


@pytest.mark.parametrize(
    "info,code",
    [
        ({"subtitles": {"english": [{"ext": "vtt"}]}}, "NO_CAPTIONS"),
        ({"subtitles": {"en": [{"ext": "srt"}]}}, "NO_VTT"),
    ],
)
def test_missing(info, code):
    with pytest.raises(TranscriptError) as exc:
        select_caption_track(info)
    assert exc.value.info.code == code


def test_language_ranking_mirrors_english_order():
    formats = [{"ext": "vtt"}]
    ordered = [
        ("subtitles", "fr"),
        ("subtitles", "fr-CA"),
        ("automatic_captions", "fr-orig"),
        ("automatic_captions", "fr-CA-orig"),
        ("automatic_captions", "fr"),
        ("automatic_captions", "fr-en"),
    ]
    for first_available in range(len(ordered)):
        info = {"subtitles": {}, "automatic_captions": {}}
        for source, key in reversed(ordered[first_available:]):
            info[source][key] = formats
        track = select_caption_track(info, "fr")
        source, key = ordered[first_available]
        assert track.language == key
        assert track.automatic == (source == "automatic_captions")


def test_language_selection_is_case_insensitive_and_ignores_others():
    formats = [{"ext": "vtt"}]
    info = {
        "subtitles": {"de": formats, "EN": formats},
        "automatic_captions": {"fr": formats},
    }
    assert select_caption_track(info, "en").language == "EN"
    assert select_caption_track(info, "FR").language == "fr"


@pytest.mark.parametrize("tag", ["zh-Hans", "pt-BR", "yue"])
def test_region_and_script_language_tags(tag):
    info = {"subtitles": {tag: [{"ext": "vtt"}]}, "automatic_captions": {}}
    assert select_caption_track(info, tag).language == tag
    assert select_caption_track(info, tag.lower()).language == tag


@pytest.mark.parametrize(
    "info,code",
    [
        ({"subtitles": {"de": [{"ext": "vtt"}]}}, "NO_CAPTIONS"),
        ({"subtitles": {"fr": [{"ext": "srt"}]}}, "NO_VTT"),
    ],
)
def test_missing_requested_language(info, code):
    with pytest.raises(TranscriptError) as exc:
        select_caption_track(info, "fr")
    assert exc.value.info.code == code
    assert "fr" in exc.value.info.message


def test_translation_provenance_reads_tlang_only():
    from yt_transcript.downloader import uses_translated_track

    assert (
        uses_translated_track([{"ext": "vtt", "url": "https://x.test/a?lang=en"}])
        is False
    )
    assert (
        uses_translated_track([{"ext": "vtt", "url": "https://x.test/a?tlang=fr"}])
        is True
    )
    assert uses_translated_track([{"ext": "vtt"}]) is None
    assert uses_translated_track([{"ext": "vtt", "url": 1}]) is None
    assert uses_translated_track("not-a-list") is None
    assert uses_translated_track([{"ext": "vtt", "url": "http://[::1"}]) is None


@pytest.mark.parametrize("language", ["f", "12", "fr EN", "en--US", "en-" + "a" * 64])
def test_invalid_language_is_rejected(language):
    from yt_transcript.errors import AppError

    with pytest.raises(AppError):
        select_caption_track({"subtitles": {"en": [{"ext": "vtt"}]}}, language)


def test_region_request_falls_back_to_primary_subtag():
    formats = [{"ext": "vtt"}]
    info = {
        "subtitles": {},
        "automatic_captions": {
            "en": formats,
            "en-orig": formats,
            "pt": formats,
            "pt-PT": formats,
        },
    }
    assert select_caption_track(info, "en-US").language == "en-orig"
    assert select_caption_track(info, "en-GB").language == "en-orig"
    assert select_caption_track(info, "pt-BR").language == "pt"


def test_exact_tag_wins_over_primary_subtag_fallback():
    formats = [{"ext": "vtt"}]
    info = {"subtitles": {"pt-PT": formats}, "automatic_captions": {"pt": formats}}
    assert select_caption_track(info, "pt-PT").language == "pt-PT"
    assert select_caption_track(info, "pt-BR").language == "pt"


def test_script_tag_never_substitutes_a_sibling_script():
    formats = [{"ext": "vtt"}]
    info = {"subtitles": {"zh-Hans": formats}, "automatic_captions": {"zh": formats}}
    assert select_caption_track(info, "zh-Hans").language == "zh-Hans"
    assert select_caption_track(info, "zh-Hant").language == "zh"


def test_fallback_never_substitutes_a_region_variant():
    formats = [{"ext": "vtt"}]
    info = {"subtitles": {}, "automatic_captions": {"pt-PT": formats}}
    with pytest.raises(TranscriptError) as exc:
        select_caption_track(info, "pt-BR")
    assert exc.value.info.code == "NO_CAPTIONS"
    assert "pt-BR" in exc.value.info.message


def test_fallback_failure_reports_the_requested_language():
    info = {"subtitles": {"de": [{"ext": "vtt"}]}, "automatic_captions": {}}
    with pytest.raises(TranscriptError) as exc:
        select_caption_track(info, "en-US")
    assert exc.value.info.code == "NO_CAPTIONS"
    assert "en-US" in exc.value.info.message


def test_fallback_distinguishes_no_vtt_from_no_captions():
    info = {"subtitles": {"en": [{"ext": "srt"}]}, "automatic_captions": {}}
    with pytest.raises(TranscriptError) as exc:
        select_caption_track(info, "en-GB")
    assert exc.value.info.code == "NO_VTT"


def test_normalize_track_language_order_and_derivation():
    from yt_transcript.language_tags import normalize_track_language

    def vtt(url=None):
        item = {"ext": "vtt"}
        if url is not None:
            item["url"] = url
        return [item]

    # A valid tlang is authoritative for translated tracks, even over a valid key.
    assert (
        normalize_track_language("fr-en", vtt("https://x.test/a?tlang=fr&lang=en"))
        == "fr"
    )
    assert normalize_track_language("en-en", vtt("https://x.test/a?tlang=en")) == "en"
    # yt-dlp appends the source key to manual translation tlang values and keys.
    assert (
        normalize_track_language(
            "af-en-7jQRn4PZiBI",
            vtt("https://x.test/a?lang=en&tlang=af-en-7jQRn4PZiBI"),
        )
        == "af"
    )
    assert (
        normalize_track_language("af-en", vtt("https://x.test/a?lang=en&tlang=af-en"))
        == "af"
    )
    assert (
        normalize_track_language(
            "zh-Hans-en-7jQRn4PZiBI",
            vtt("https://x.test/a?lang=en&tlang=zh-Hans-en-7jQRn4PZiBI"),
        )
        == "zh-Hans"
    )
    assert (
        normalize_track_language("en-en-7jQRn4PZiBI", vtt("https://x.test/a?lang=en"))
        == "en"
    )
    assert normalize_track_language("af-en", vtt("https://x.test/a?lang=en")) == "af"
    # A valid raw key is preserved before lang or prefix derivation.
    for tag in ("en", "en-orig", "en-US", "zh-Hans", "zh-Hant", "pt-PT", "yue"):
        assert normalize_track_language(tag, vtt("https://x.test/a?lang=en")) == tag
    # The lang query parameter recovers the source language.
    assert (
        normalize_track_language("en-7jQRn4PZiBI", vtt("https://x.test/a?lang=en"))
        == "en"
    )
    assert (
        normalize_track_language("zh-7jQRn4PZiBI", vtt("https://x.test/a?lang=zh-Hans"))
        == "zh-Hans"
    )
    # The longest valid whole prefix is used without URL evidence.
    assert normalize_track_language("en-7jQRn4PZiBI", vtt()) == "en"
    assert normalize_track_language("zh-Hans-7jQRn4PZiBI", vtt()) == "zh-Hans"
    assert normalize_track_language("pt-PT-7jQRn4PZiBI", vtt()) == "pt-PT"
    # Malformed URLs and underivable keys never leak or guess.
    assert normalize_track_language("en-7jQRn4PZiBI", vtt("http://[::1")) == "en"
    assert normalize_track_language("a-7jQRn4PZiBI", vtt()) is None
    assert normalize_track_language("a-7jQRn4PZiBI", vtt(), fallback="en") == "en"
    assert normalize_track_language("a-7jQRn4PZiBI", vtt(), fallback="1x") is None


def test_observed_manual_key_selects_normalized_language():
    from caption_fixtures import synthetic_caption_info

    info = synthetic_caption_info()
    track = select_caption_track(info, "en")
    assert track.key == "en-7jQRn4PZiBI"
    assert track.language == "en"
    assert track.automatic is False
    assert track.translated is False
    assert track.label == "English (manual)"
    # Region requests fall back to normalized primary tags and en-orig.
    assert select_caption_track(info, "en-US").key == "en-7jQRn4PZiBI"
    without_manual = {"subtitles": {}, "automatic_captions": info["automatic_captions"]}
    assert select_caption_track(without_manual, "en-US").language == "en-orig"


def test_translated_tracks_rank_after_native_and_use_tlang():
    from caption_fixtures import synthetic_caption_info

    from yt_transcript.downloader import uses_translated_track

    info = synthetic_caption_info()
    only_auto = {"subtitles": {}, "automatic_captions": info["automatic_captions"]}
    native = select_caption_track(only_auto, "en")
    assert native.automatic is True
    assert native.language == "en-orig"
    assert native.translated is False
    assert uses_translated_track(native.formats) is False
    assert native.key == "en-orig"
    translated = select_caption_track(info, "af")
    assert translated.key == "af-en-7jQRn4PZiBI"
    assert translated.language == "af"
    assert translated.automatic is True
    assert translated.translated is True
    assert "tlang=af-en-7jQRn4PZiBI" in translated.formats[0]["url"]


def test_manual_translation_with_standard_source_key_normalizes_target():
    info = {
        "subtitles": {"en": [{"ext": "vtt", "url": "https://x.test/a?lang=en"}]},
        "automatic_captions": {
            "af-en": [
                {
                    "ext": "vtt",
                    "url": "https://x.test/a?lang=en&tlang=af-en",
                }
            ]
        },
    }
    translated = select_caption_track(info, "af")
    assert translated.language == "af"
    assert translated.translated is True


def test_curated_listing_deduplicates_and_hides_translations_by_default(monkeypatch):
    from caption_fixtures import synthetic_caption_info

    import yt_transcript.downloader as module

    info = synthetic_caption_info(include_standard=True, include_translations=True)
    info["subtitles"]["a-7jQRn4PZiBI"] = [{"ext": "vtt"}]
    info["subtitles"]["en-7jQRn4PZiBI"] = [
        {
            "ext": "vtt",
            "url": "https://example.test/captions/manual-en.vtt?lang=en",
        }
    ]

    class FakeDL:
        def __init__(self, params):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, url, **kwargs):
            return info

    monkeypatch.setattr(module, "ensure_deno", lambda: None)
    monkeypatch.setattr(module, "YoutubeDL", FakeDL)
    default = module.list_caption_tracks(f"https://youtu.be/{ID}")
    assert [
        (track.language, track.automatic, track.translated) for track in default.tracks
    ] == [
        ("en", False, False),
        ("en-US", False, False),
        ("pt-PT", False, False),
        ("yue", False, False),
        ("zh-Hans", False, False),
        ("zh-Hant", False, False),
        ("en-orig", True, False),
    ]
    including = module.list_caption_tracks(
        f"https://youtu.be/{ID}", include_translated=True
    )
    assert all(track.key != "a-7jQRn4PZiBI" for track in including.tracks)
    assert ("af", True, True) in [
        (track.language, track.automatic, track.translated)
        for track in including.tracks
    ]
    assert all(track.language != "en-7jQRn4PZiBI" for track in including.tracks)
    from typing import Any

    bad: Any = 1
    with pytest.raises(ValueError):
        module.list_caption_tracks(f"https://youtu.be/{ID}", include_translated=bad)


def test_translated_listing_is_used_when_no_native_track_exists(monkeypatch):
    from caption_fixtures import synthetic_caption_info

    import yt_transcript.downloader as module

    info = synthetic_caption_info(include_translations=True)
    info["subtitles"] = {}
    info["automatic_captions"] = {
        "af-en-7jQRn4PZiBI": info["automatic_captions"]["af-en-7jQRn4PZiBI"]
    }

    class FakeDL:
        def __init__(self, params):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, url, **kwargs):
            return info

    monkeypatch.setattr(module, "ensure_deno", lambda: None)
    monkeypatch.setattr(module, "YoutubeDL", FakeDL)
    listing = module.list_caption_tracks(f"https://youtu.be/{ID}")
    assert [
        (track.language, track.automatic, track.translated) for track in listing.tracks
    ] == [("af", True, True)]


def test_curated_listing_hundred_translations_keeps_only_native(monkeypatch):
    import yt_transcript.downloader as module

    automatic = {}
    for tag in (
        f"{first}{second}" for first in "abcdefghij" for second in "abcdefghij"
    ):
        automatic[f"{tag}-en-7jQRn4PZiBI"] = [
            {
                "ext": "vtt",
                "url": f"https://example.test/{tag}.vtt?lang=en&tlang={tag}",
            }
        ]

    class FakeDL:
        def __init__(self, params):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_info(self, url, **kwargs):
            return {
                "id": ID,
                "subtitles": {
                    "en-7jQRn4PZiBI": [
                        {
                            "ext": "vtt",
                            "url": "https://example.test/en.vtt?lang=en",
                        }
                    ]
                },
                "automatic_captions": automatic,
            }

    monkeypatch.setattr(module, "ensure_deno", lambda: None)
    monkeypatch.setattr(module, "YoutubeDL", FakeDL)
    default = module.list_caption_tracks(f"https://youtu.be/{ID}")
    assert [track.language for track in default.tracks] == ["en"]
    including = module.list_caption_tracks(
        f"https://youtu.be/{ID}", include_translated=True
    )
    assert len(including.tracks) == 101
    assert including.tracks[0].language == "en"


def test_download_uses_raw_key_and_returns_normalized_language(fake_download):
    from caption_fixtures import synthetic_caption_info

    from yt_transcript.downloader import download_caption_vtt

    fake_download.info = synthetic_caption_info(include_translations=False)
    fake_download.info["id"] = ID
    result = download_caption_vtt(f"https://youtu.be/{ID}")
    assert result.language == "en"
    assert result.automatic is False
    assert result.translated is False
    import re

    assert fake_download.params["subtitleslangs"] == [
        "^" + re.escape("en-7jQRn4PZiBI") + "$"
    ]
    assert not fake_download.root.exists()
