import subprocess
from collections import namedtuple
from types import SimpleNamespace

from yt_transcript import doctor
from yt_transcript.config import CacheConfig


def test_all_checks_mocked(monkeypatch):
    calls = []
    monkeypatch.setattr(doctor.shutil, "which", lambda name: name)
    monkeypatch.setattr(
        doctor.metadata,
        "version",
        lambda name: "0.8.0" if name == "yt-dlp-ejs" else "2.3.0",
    )
    monkeypatch.setattr(
        doctor.metadata,
        "requires",
        lambda name: ['yt-dlp-ejs==0.8.0; extra == "default"'],
    )

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(
            argv, 0, "deno 2.3.0" if argv[0] == "deno" else "1.0.4", ""
        )

    monkeypatch.setattr(doctor.subprocess, "run", run)
    report = doctor.run_doctor(cache=CacheConfig(enabled=False))
    assert report.healthy
    assert len(calls) == 2
    assert "--offline" in calls[1][0] and "--no-extensions" in calls[1][0]
    assert all(call[1]["timeout"] == 5 for call in calls)
    calls.clear()
    assert doctor.run_doctor(include_pi=False, cache=CacheConfig(enabled=False)).healthy
    assert len(calls) == 1 and calls[0][0][0] == "deno"


def test_user_selected_python_baseline(monkeypatch):
    version = namedtuple("Version", "major minor micro")
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    monkeypatch.setattr(doctor.metadata, "version", lambda name: "0.8.0")
    monkeypatch.setattr(doctor.metadata, "requires", lambda name: [])
    for micro, expected in [(6, "error"), (7, "ok")]:
        monkeypatch.setattr(
            doctor, "sys", SimpleNamespace(version_info=version(3, 14, micro))
        )
        report = doctor.run_doctor(include_pi=False, cache=CacheConfig(enabled=False))
        assert report.checks[0].name == "Python"
        assert report.checks[0].status == expected


def test_multiple_failures(monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)

    def missing(name):
        raise doctor.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(doctor.metadata, "version", missing)
    monkeypatch.setattr(doctor.metadata, "requires", missing)
    report = doctor.run_doctor(cache=CacheConfig(enabled=False))
    assert not report.healthy
    assert sum(check.status == "error" for check in report.checks) >= 5
    assert "overall: error" in doctor.render_doctor(report)


def test_cache_check_disabled_and_writable_roundtrip_cleanup(tmp_path):
    disabled = doctor._cache_check(CacheConfig(enabled=False))
    assert (disabled.name, disabled.status, disabled.detail) == (
        "Cache",
        "ok",
        "disabled",
    )
    target = tmp_path / "cache" / "transcripts.db"
    assert not (tmp_path / "cache").exists()
    check = doctor._cache_check(CacheConfig(path=str(target)))
    assert (check.status, check.detail) == ("ok", "roundtrip verified")
    assert not target.exists() and not (tmp_path / "cache").exists()

    existing = tmp_path / "existing"
    existing.mkdir(mode=0o700)
    check = doctor._cache_check(CacheConfig(path=str(existing / "transcripts.db")))
    assert (check.status, check.detail) == ("ok", "roundtrip verified")
    assert existing.is_dir() and list(existing.iterdir()) == []


def test_cache_check_broken_paths_are_safe(tmp_path):
    blocked = tmp_path / "private" / "blocked"
    blocked.parent.mkdir(mode=0o700)
    blocked.write_text("file")
    check = doctor._cache_check(CacheConfig(path=str(blocked / "transcripts.db")))
    assert (check.status, check.detail) == ("error", "storage unavailable")
    assert "private" not in check.detail

    unsafe = tmp_path / "unsafe"
    unsafe.mkdir()
    if __import__("os").name == "posix":
        unsafe.chmod(0o755)
        check = doctor._cache_check(CacheConfig(path=str(unsafe / "transcripts.db")))
        assert (check.status, check.detail) == ("error", "storage unavailable")
        assert "unsafe" not in check.detail

    directory = tmp_path / "cache-dir"
    directory.mkdir(mode=0o700)
    check = doctor._cache_check(CacheConfig(path=str(directory)))
    assert (check.status, check.detail) == ("error", "storage unavailable")

    corrupt = tmp_path / "corrupt.db"
    corrupt.write_text("not a database")
    if __import__("os").name == "posix":
        corrupt.chmod(0o600)
    check = doctor._cache_check(CacheConfig(path=str(corrupt)))
    assert (check.status, check.detail) == ("error", "storage unavailable")
