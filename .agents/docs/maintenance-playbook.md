# Maintenance playbook

Purpose: update dependencies, publish a release, and update the local installation.
Follow the steps in order. Each block is copy-paste ready.

## Facts

| Item | Value |
| --- | --- |
| Repository | `/home/nimendra/Documents/Projects/yt-transcript` |
| Version files | `pyproject.toml` (`[project].version`), `uv.lock` (editable entry), `CHANGELOG.md` |
| Tag format | `vX.Y.Z`, annotated |
| Release gate | `scripts/release.py` + GitHub Release workflow on tag push |
| Release assets | wheel, sdist, `SHA256SUMS` |
| Local install | `uv tool`, from the release wheel, extra `[mcp]` |
| Local release dir | `~/.local/share/yt-transcript/releases/vX.Y.Z/` |

Checks before any release:

- `pytest -m "not integration"` (expect about 1611 passed, 4 deselected)
- `ruff check .`, `ruff format --check .`
- `pyright` with `pyrightconfig.json`
- `scripts/release.py` validation

## Environment note

The repository pins Python 3.14.7 in `.python-version`, but the system Python may be
newer (for example 3.14.10). `uv` then fails with "No interpreter found for Python 3.14.7".
Do not edit `.python-version` during a release. Pass the installed version explicitly:

```sh
cd /home/nimendra/Documents/Projects/yt-transcript
uv python list | head -5   # find the installed 3.14.x
```

Use `--python 3.14.10` (or your installed version) on `uv lock`, `uv sync`, `uv run`.

## 1. Sync main and see what changed

```sh
git switch main
git pull --ff-only
git log --oneline vX.Y.Z-1..HEAD
```

Read the dependency changes only:

```sh
git diff vX.Y.Z-1..HEAD -- pyproject.toml .github/workflows
grep -n -A2 '^name = "yt-dlp"\|^name = "fastmcp"\|^name = "yt-dlp-ejs"' uv.lock
```

## 2. Choose the version

- Patch: dependency bumps, docs, small fixes.
- Minor: new tools, new flags, new behavior.
- Major: removed or incompatible behavior.

## 3. Bump and document

```sh
sed -i 's/^version = ".*"/version = "X.Y.Z"/' pyproject.toml
date +%F   # use this exact date in the changelog
```

Edit `CHANGELOG.md`:

- Keep `## [Unreleased]` at the top, empty.
- Add `## [X.Y.Z] - YYYY-MM-DD` below it with `### Added`, `### Changed`, `### Fixed`
  entries. Write user-facing lines, not commit titles.
- The date must be today. `scripts/release.py` does not check the date.

Update every pinned old tag and minimum version:

```sh
grep -rn "vOLD" README.md docs/
grep -rn "yt-dlp 20" README.md docs/
```

Replace the old tag in `README.md`, `docs/installation.md`, and any release
instructions. Update the minimum yt-dlp version in `README.md` and the locked
yt-dlp and yt-dlp-ejs versions in `docs/development.md` when they change.

## 4. Refresh the lock

```sh
UV_HTTP_TIMEOUT=180 uv lock --python 3.14.10
UV_HTTP_TIMEOUT=180 UV_CONCURRENT_DOWNLOADS=1 uv sync --locked --extra mcp --group dev --python 3.14.10
```

Confirm the editable entry moved:

```sh
grep -n -A2 'name = "yt-transcript"' uv.lock | head -3
```

## 5. Run checks once

```sh
uv run --locked --extra mcp --python 3.14.10 pytest -m "not integration" -q -W error::pytest.PytestUnraisableExceptionWarning
uv run --locked --extra mcp --python 3.14.10 ruff check .
uv run --locked --extra mcp --python 3.14.10 ruff format --check .
npx --yes pyright@1.1.412 --project pyrightconfig.json
```

Do not repeat these after the release commit: the commit changes only version
strings, docs, and the lock's editable entry. If a check fails, fix it and rerun
only the failed check plus the failing tests.

## 6. Validate with the release script

```sh
uv run --locked --extra mcp --python 3.14.10 python scripts/release.py vX.Y.Z \
  --notes /tmp/yt-notes.md --output /tmp/yt-out.txt
cat /tmp/yt-out.txt
```

It checks that the tag matches `pyproject.toml`, that `uv.lock` matches, and that
`CHANGELOG.md` has a dated section. It also writes the release notes.

## 7. Commit, push, tag

```sh
git add CHANGELOG.md README.md docs/ pyproject.toml uv.lock
git commit -m "chore(release): prepare vX.Y.Z"
git push origin main
git tag -a vX.Y.Z -m "vX.Y.Z"
git push origin vX.Y.Z
```

The tag must be annotated. The GitHub Release workflow publishes automatically
on the tag push. Never push the tag before the commit is on main and CI passed.

## 8. Watch the release

```sh
sleep 10
gh run list --workflow release.yml --limit 1
gh run watch RUN_ID --interval 20 --exit-status
gh release view vX.Y.Z --json tagName,isDraft,isPrerelease,assets \
  --jq '{tag:.tagName,draft:.isDraft,prerelease:.isPrerelease,assets:[.assets[].name]}'
```

Expect a non-draft, non-prerelease release with wheel, sdist, and `SHA256SUMS`.

## 9. Update the local installation

```sh
D="$HOME/.local/share/yt-transcript/releases/vX.Y.Z"
mkdir -p "$D" && cd "$D"
gh release download vX.Y.Z --repo nmdra/yt-transcript \
  --pattern 'SHA256SUMS' --pattern 'yt_transcript-X.Y.Z-py3-none-any.whl' --clobber
sha256sum -c <(grep 'yt_transcript-X.Y.Z-py3-none-any.whl' SHA256SUMS)
uv tool install --force --python 3.14.10 \
  "yt-transcript[mcp] @ file://$D/yt_transcript-X.Y.Z-py3-none-any.whl"
yt-transcript --version
yt-transcript --doctor
```

`--doctor` must end with `overall: ok`. The tool environment resolves the
dependency ranges again, so `yt-dlp` may be newer than the lock. That is expected
if it is at or above the new minimum.

Check the MCP surface offline. Use the tool environment's interpreter, because the
system `python` does not have FastMCP installed:

```sh
TOOL_PY="$(uv tool dir)/yt-transcript/bin/python"
cd /tmp && "$TOOL_PY" - <<'EOF'
import asyncio
from fastmcp import Client
from fastmcp.skills.client import SkillsClientExtension
config = {"mcpServers": {"yt": {"command": "/home/nimendra/.local/bin/yt-transcript",
          "args": ["--mcp", "--no-config"]}}}
async def main():
    async with Client(config, extensions=[SkillsClientExtension()]) as c:
        print("tools:", len(await c.list_tools()))
        print("skills:", len(await c.list_skills()))
        print("resources:", len(await c.list_resources()))
asyncio.run(main())
EOF
```

Expect `tools: 7`, `skills: 4`, `resources: 8`. Update these numbers in this
playbook when the server surface changes.

## Failure recipes

**`uv lock` times out.** Retry with `UV_HTTP_TIMEOUT=180 UV_CONCURRENT_DOWNLOADS=1`.
Do not use `--offline` for a real bump: it fails when a new wheel is not cached.

**`uv lock --offline` cannot resolve pyyaml.** The lock is fine. Run `uv lock`
online once. Offline resolution is only safe for version-only edits.

**PR cannot merge (conflicts in `pyproject.toml` and `uv.lock`).** Merge
`origin/main` into the branch. Resolve `pyproject.toml` by hand: keep the branch's
`mcp` extra and dev additions, take the newer dependency pins. Then run
`uv lock --python 3.14.10` and re-run checks.

**Changelog date is wrong before tagging.** Cancel the workflow, delete the tag
locally and remotely, fix the date, amend the commit, force-push with
`--force-with-lease`, and push the tag again:

```sh
gh run cancel RUN_ID
git tag -d vX.Y.Z && git push origin :refs/tags/vX.Y.Z
# fix CHANGELOG.md
git commit --amend --no-edit
git push --force-with-lease origin main
git tag -a vX.Y.Z -m "vX.Y.Z" && git push origin vX.Y.Z
```

Do this only before the release is published. After publication, fix the note in
the next release instead of moving a public tag.

**Release script rejects the tag.** Check, in order: tag format `vX.Y.Z`, version
in `pyproject.toml`, editable version in `uv.lock`, and a `## [X.Y.Z] - date`
section in `CHANGELOG.md`.

**`uv tool install` picks an unexpected Python.** Pass `--python 3.14.10`
explicitly. `uv tool install --force` replaces the old tool environment.

## Token rules for agents

- Read only this playbook, `pyproject.toml`, `CHANGELOG.md`, and the files named
  in the failing step. Do not explore the repository again.
- Use `git log --oneline`, `git diff --stat`, and `gh ... --jq` to keep output small.
- Run the full test suite once per release, not after every edit.
- Never call live transcript tools during a release. They need network and do not
  prove the release is correct.
- Do not restate these commands in the final report. Report the version, the
  commit and tag, the release URL, and the `--doctor` result.

## Done checklist

- [ ] `CHANGELOG.md` has a dated section for the new version
- [ ] `pyproject.toml` and `uv.lock` show the new version
- [ ] docs and README use the new tag
- [ ] checks pass
- [ ] commit on `main`, annotated tag pushed
- [ ] release workflow succeeded, release is not a draft
- [ ] local tool reports the new version, `--doctor` is ok
- [ ] MCP surface counts match
