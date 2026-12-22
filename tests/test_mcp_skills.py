from pathlib import Path

from yt_transcript.mcp_skills import SKILL_NAMES, skill_catalog

ROOT = Path(__file__).resolve().parents[1] / "src" / "yt_transcript" / "skills"


def test_catalog_matches_directories():
    skills = skill_catalog()
    assert [skill.name for skill in skills] == list(SKILL_NAMES)
    for skill in skills:
        assert (ROOT / skill.name).is_dir()
        assert "SKILL.md" in skill.files
        assert skill.description
        assert len(skill.files["SKILL.md"]) > 200
        assert skill.files["SKILL.md"].decode("utf-8").startswith("---\n")


def test_skill_names_and_descriptions_follow_the_spec():
    for skill in skill_catalog():
        assert skill.name.replace("-", "").isalnum()
        assert skill.name == skill.name.lower()
        assert 1 <= len(skill.description) <= 1024


def _skill_text(name):
    return (ROOT / name / "SKILL.md").read_text(encoding="utf-8")


def test_every_skill_has_self_contained_retrieval_fallback():
    required = (
        'language="auto"',
        "client supports elicitation",
        "get_transcript_page",
        "next_cursor",
        "has_more",
        "CACHE_UNAVAILABLE",
        "CACHE_CURSOR_EXPIRED",
        'get_transcript(mode="full", output_format="plain_text")',
        "CACHE_CURSOR_INVALID",
        "cursor=null",
        "MCP_RESPONSE_LIMIT",
        "search_transcript",
        "get_transcript_segment",
        "incomplete",
        "Mention the retrieval fallback only when it materially affects the result",
    )
    for name in SKILL_NAMES:
        text = _skill_text(name)
        for phrase in required:
            assert phrase in text, (name, phrase)


def test_chaptered_summary_reconstructs_topics_without_delegation():
    text = _skill_text("chaptered-summary")
    assert (
        "YouTube supplied no chapters; the topics below are reconstructed from captions."
        in text
    )
    assert "3-8 contiguous topics" in text
    assert "reconstructed topics" in text
    assert "use `timestamped-lecture-notes` and build" not in text
    assert "pages and segments provide time ranges" not in text.lower()
    assert "not timestamp links" in text
    assert "no links" in text


def test_obsidian_note_handles_preferences_compact_mode_and_save_reporting():
    text = _skill_text("obsidian-video-note")
    assert "never add" in text and "&t=" in text
    assert "compact mode" in text.lower()
    assert "3-6 short topic sections" in text
    assert "three key takeaways" in text
    assert "flowchart LR" in text and "flowchart TD" in text
    assert "label it as synthesized" in text
    assert "without dumping the" in text
    assert "presenter" in text and "event" in text
    assert "when stated in metadata or explicitly in the captions" in text


def test_timestamped_lecture_notes_supports_no_timestamp_links():
    text = _skill_text("timestamped-lecture-notes")
    assert "asks for no timestamp links" in text
    assert "plain timestamps" in text
    assert "Do not add `&t=` links" in text


def test_youtube_notes_describes_metadata_and_asr_caution():
    text = _skill_text("youtube-video-notes")
    assert "and timestamp links." not in text
    assert "cold request still fetches" in text
    assert "caption_source: manual" in text
    assert "does not guarantee clean technical terms" in text
    assert "Never silently normalize them" in text
