"""Agent Skills published over MCP. Files are package data, read at startup."""

from fastmcp import Skill
from fastmcp.skills.provider import SkillCatalogProvider

SKILL_NAMES = (
    "youtube-video-notes",
    "chaptered-summary",
    "timestamped-lecture-notes",
    "obsidian-video-note",
)


def skill_catalog() -> list[Skill]:
    return [
        Skill.from_package("yt_transcript", f"skills/{name}") for name in SKILL_NAMES
    ]


def skill_provider() -> SkillCatalogProvider:
    return SkillCatalogProvider(skill_catalog())
