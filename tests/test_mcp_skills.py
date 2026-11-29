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
