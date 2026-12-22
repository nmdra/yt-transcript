"""Offline readiness checks. No network, authentication, or video requests."""

import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
from dataclasses import asdict, dataclass
from importlib import metadata
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from .config import CacheConfig


@dataclass(frozen=True)
class DoctorCheck:
    name: str
    status: Literal["ok", "warning", "error"]
    detail: str


@dataclass(frozen=True)
class DoctorReport:
    checks: tuple[DoctorCheck, ...]

    @property
    def healthy(self) -> bool:
        return all(check.status != "error" for check in self.checks)


def _tool(name: str, minimum: tuple[int, int, int], flags: list[str]) -> DoctorCheck:
    executable = shutil.which(name)
    if not executable:
        return DoctorCheck(name, "error", "not installed; install a compatible version")
    try:
        with TemporaryDirectory(prefix="yt-transcript-doctor-") as cwd:
            result = subprocess.run(
                [executable, *flags, "--version"],
                cwd=cwd,
                capture_output=True,
                timeout=5,
                encoding="utf-8",
                errors="strict",
            )
        match = re.search(r"(?<!\d)(\d+)\.(\d+)\.(\d+)(?!\d)", result.stdout[:65536])
        if result.returncode or not match:
            return DoctorCheck(name, "error", "version could not be verified")
        version = tuple(int(part) for part in match.groups())
        if version < minimum:
            return DoctorCheck(name, "error", "upgrade to a compatible version")
        return DoctorCheck(name, "ok", ".".join(match.groups()))
    except OSError, UnicodeError, subprocess.TimeoutExpired:
        return DoctorCheck(name, "error", "version check failed")


def _missing_ancestors(path: Path) -> list[Path]:
    missing: list[Path] = []
    current = path
    while not current.exists() and not current.is_symlink():
        missing.append(current)
        if current.parent == current:
            break
        current = current.parent
    return missing


def _cache_check(config: CacheConfig | None) -> DoctorCheck:
    from .cleaner import Cue
    from .metadata import VideoMetadata
    from .service import CleanedTranscript
    from .sponsorblock import SponsorBlockLookup
    from .transcript_cache import TranscriptCache

    selected = config or CacheConfig()
    if not selected.enabled:
        return DoctorCheck("Cache", "ok", "disabled")
    probe_path: Path | None = None
    missing: list[Path] = []
    try:
        base = TranscriptCache(**asdict(selected)).path
        try:
            info = base.lstat()
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(info.st_mode) or (
                os.name == "posix"
                and (
                    info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) & 0o077
                    or not info.st_mode & stat.S_IWUSR
                )
            ):
                return DoctorCheck("Cache", "error", "storage unavailable")
            connection = sqlite3.connect(base.as_uri() + "?mode=ro", uri=True)
            try:
                connection.execute("PRAGMA quick_check").fetchone()
            except sqlite3.Error:
                return DoctorCheck("Cache", "error", "storage unavailable")
            finally:
                connection.close()
        directory = base.parent
        missing = _missing_ancestors(directory)
        probe_path = directory / f".yt-transcript-doctor-{os.urandom(8).hex()}.db"
        key = "0" * 64
        lookup = SponsorBlockLookup(False, "disabled")
        source = CleanedTranscript(
            "probe",
            VideoMetadata(
                "https://www.youtube.com/watch?v=abcdefghijk",
                "abcdefghijk",
                sponsorblock=lookup,
            ),
            "en",
            False,
            (Cue(0, 1000, "probe"),),
        )
        cache = TranscriptCache(
            probe_path,
            ttl_hours=selected.ttl_hours,
            max_size_mb=selected.max_size_mb,
            enabled=True,
        )
        outcome = cache.retain(key, source)
        if outcome.failure is not None or outcome.snapshot_id is None:
            return DoctorCheck("Cache", "error", "storage unavailable")
        restored = cache.get_exact(key, outcome.snapshot_id)
        if (
            type(restored) is not CleanedTranscript
            or restored.body != source.body
            or restored.language != source.language
            or restored.metadata != source.metadata
            or restored.fragments != source.fragments
        ):
            return DoctorCheck("Cache", "error", "snapshot roundtrip failed")
        connection = sqlite3.connect(probe_path)
        try:
            row = connection.execute(
                "SELECT typeof(payload) FROM snapshots WHERE cache_key = ?", (key,)
            ).fetchone()
        finally:
            connection.close()
        if row != ("blob",):
            return DoctorCheck("Cache", "error", "snapshot storage failed")
        return DoctorCheck("Cache", "ok", "roundtrip verified")
    except Exception:
        return DoctorCheck("Cache", "error", "storage unavailable")
    finally:
        if probe_path is not None:
            for suffix in ("", "-journal", "-wal", "-shm"):
                path = Path(str(probe_path) + suffix)
                try:
                    if path.exists() or path.is_symlink():
                        path.unlink()
                except OSError:
                    pass
        for path in missing:
            try:
                path.rmdir()
            except OSError:
                pass


def run_doctor(
    *,
    include_pi: bool = True,
    include_mcp: bool = False,
    provider: str = "pi",
    model: str | None = None,
    cache: CacheConfig | None = None,
) -> DoctorReport:
    checks = [
        DoctorCheck(
            "Python",
            "ok" if sys.version_info >= (3, 14, 7) else "error",
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        )
    ]
    for name in ("yt-transcript", "yt-dlp", "PyYAML", "yt-dlp-ejs") + (
        ("mcp",) if include_mcp else ()
    ):
        try:
            value = metadata.version(name)
            # Metadata is local, but report only a version-shaped value.
            detail = (
                value
                if re.fullmatch(r"\d+(?:\.\d+){1,3}", value)
                else "installed (version unverified)"
            )
            checks.append(DoctorCheck(name, "ok", detail))
        except metadata.PackageNotFoundError:
            checks.append(DoctorCheck(name, "error", "not installed"))
    try:
        requirements = metadata.requires("yt-dlp") or []
        pins = [
            re.match(r"yt-dlp-ejs==([0-9.]+)(?:;|$)", requirement)
            for requirement in requirements
        ]
        pins = [pin for pin in pins if pin]
        if pins:
            expected = pins[0][1]
            compatible = metadata.version("yt-dlp-ejs") == expected
            checks.append(
                DoctorCheck(
                    "EJS requirement",
                    "ok" if compatible else "error",
                    f"requires {expected}",
                )
            )
        else:
            checks.append(
                DoctorCheck(
                    "EJS requirement", "warning", "compatibility could not be verified"
                )
            )
    except metadata.PackageNotFoundError:
        checks.append(
            DoctorCheck("EJS requirement", "error", "required package is missing")
        )
    checks.append(_cache_check(cache))
    checks.append(_tool("deno", (2, 3, 0), []))
    if include_pi:
        flags = [
            "--no-tools",
            "--no-session",
            "--no-extensions",
            "--no-mcp",
            "--no-skills",
            "--no-prompt-templates",
            "--no-context-files",
            "--no-themes",
            "--no-approve",
            "--offline",
        ]
        checks.append(_tool("pi", (1, 0, 4), flags))
    else:
        checks.append(DoctorCheck("Pi", "ok", "not required"))
    if provider in ("openrouter", "deepseek"):
        label, key_name = (
            ("DeepSeek", "DEEPSEEK_API_KEY")
            if provider == "deepseek"
            else ("OpenRouter", "OPENROUTER_API_KEY")
        )
        for name, present in (
            (f"{label} model", bool(model and model.strip())),
            (f"{label} key", bool(os.environ.get(key_name, "").strip())),
        ):
            checks.append(
                DoctorCheck(
                    name,
                    "ok" if present else "error",
                    "configured (not verified)" if present else "not configured",
                )
            )
    return DoctorReport(tuple(checks))


def render_doctor(report: DoctorReport) -> str:
    lines = [f"{check.name}: {check.status}: {check.detail}" for check in report.checks]
    lines.append("overall: " + ("ok" if report.healthy else "error"))
    lines.append(
        "Local readiness only; access, authentication, and model accuracy are not verified."
    )
    return "\n".join(lines) + "\n"
