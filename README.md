# yt-transcript

Get YouTube transcripts in the caption language you choose, from the CLI or an AI agent over MCP. Save raw captions, edit them into clean Markdown, or summarize the whole video.

The tool reads captions only. It does not download audio or video and does not need FFmpeg. Raw captions, MCP plain text, and `--preview` never call a model; only Markdown output does.

<img width="2172" height="724" alt="yt-transcript Workflow Overview" src="https://github.com/user-attachments/assets/c556b444-b47f-4afa-88c4-0aca64639cae" />

### Start here

| Goal | Start with |
| --- | --- |
| Get raw captions without a model | [CLI quickstart](#get-captions-without-a-model) |
| Edit Markdown or summarize a video | [Set up a provider](#create-markdown-or-a-summary), then run the CLI |
| Use transcripts from an AI agent | [MCP quickstart](#mcp-quickstart) |

## Features

- **Caption languages:** strict BCP-47 output, native tracks ranked first, and explicit translation requests reported. MCP `list_caption_tracks` returns curated native tracks by default; `include_translated=true` adds translations. MCP `language = "auto"` asks the client to choose.
- **Model-free retrieval:** raw CLI output, MCP plain text, and the retrieval tools make no model calls.
- **Optional Markdown:** standard cleanup, focused editing, or whole-video summaries with preview, call caps, and publish-after-success file handling.
- **Context:** supplied chapters or timestamp blocks, video metadata, and time-range excerpts, search, and pagination.
- **SponsorBlock filtering:** on by default for MCP, opt-in for CLI, with full-caption fallback.
- **Agent tools:** transcript retrieval, metadata, curated track listing, segments, search, paging, and multi-video batches.
- **Skills over MCP:** four packaged playbooks for summaries, chapters, lecture notes, and Obsidian notes.
- **Local cache:** private caption snapshots shared by CLI and MCP, 24-hour default expiry, and recovery hints when storage fails.
- **Providers:** Pi by default, or direct OpenRouter and DeepSeek APIs.
- **Machine-readable output:** `--json` for doctor, preview, transcript, and errors.

## Install

Requirements: [uv](https://docs.astral.sh/uv/getting-started/installation/), Python **3.14.7 or newer**, and [Deno](https://docs.deno.com/runtime/getting_started/installation/) **2.3.0+** on `PATH` for yt-dlp caption extraction.
[yt-dlp](https://github.com/yt-dlp/yt-dlp) is installed automatically as a dependency. The minimum supported version is **2026.12.12**, also pinned in the v1.5.0 release lockfile.
Markdown also requires a configured model backend. Raw output and MCP plain text do not require one.

Install the pinned **v1.5.0** release with MCP support:

```sh
uv tool install --python 3.14.7 \
  'yt-transcript[mcp] @ git+https://github.com/nmdra/yt-transcript.git@v1.5.0'

yt-transcript --version
yt-transcript --doctor
```

> **Important:** Bare `uvx yt-transcript` and `uv tool install yt-transcript` select an unrelated PyPI project. Use this repository's pinned tag or verified release wheel.

Use the [installation guide](docs/installation.md) for verified assets, exact dependency versions, and updates.
For detailed agent setup instructions, use the [agent installation guide](docs/agent-install.md).

### Install with an AI agent

Copy this prompt into an agent that has local shell and file access:

```text
Install `nmdra/yt-transcript` latest version with MCP extra using exactly Python via isolated user-level `uv tool`. Follow official docs(https://github.com/nmdra/yt-transcript/tree/main/docs); use GitHub release assets, not PyPI, and verify wheel/source SHA256 and `uv.lock` dependencies. Stop on errors or ambiguity; require consent before installing tools, replacing installations, or changing settings, while preserving existing configuration, credentials, cache, and MCP servers. Configure only selected clients using official methods and absolute paths. Default to Pi; OpenRouter and Deepseek requires an explicit model ID and securely inherited API key. Run offline checks only, without retrieval or model calls, and report verified results without secrets.
```

## CLI quickstart

Replace `URL` with a YouTube video URL.
These examples use `--no-config` to ignore saved wrapper settings. Omit this option to use your configuration.

### Get captions without a model

```sh
# Save cleaned captions with YAML metadata
yt-transcript URL --no-config --raw -o transcript.txt

# Write only the transcript body to stdout
yt-transcript URL --no-config --raw

# Save unchanged caption VTT
yt-transcript URL --no-config --raw-vtt -o captions.vtt

# Select a caption language for one run
yt-transcript URL --no-config --raw --language en
```

`--language` overrides `[captions].language` for one run. The CLI rejects `auto`; use the MCP server to choose a track interactively.

### Create Markdown or a summary

Set up [Pi](https://pi.dev), the default backend, or follow the [provider guide](docs/providers.md) for OpenRouter or DeepSeek.

```sh
# Fetch captions and inspect the plan without a model call
yt-transcript URL --no-config --preview

# Create an edited transcript
yt-transcript URL --no-config --max-chunks 3 -o transcript.md

# Remove separable non-substantive passages
yt-transcript URL --no-config --editorial-mode focused --max-chunks 3 -o focused.md

# Create a whole-video summary
yt-transcript URL --no-config --editorial-mode summarized --max-chunks 3 -o summary.md
```

Markdown sends captions to the selected model and can incur charges.
`--max-chunks` limits planned model calls, including final synthesis for multi-chunk summaries.
Preview retrieves captions but never calls a model.
If a plan exceeds the limit, it fails before any model calls. The tool does not process only part of the video.

Raw and Markdown files written with `-o` include YAML metadata. Stdout contains only the body.
The tool does not automatically retry model calls, switch providers, or publish partial output.
Run `yt-transcript --doctor` to check runtime, configuration, provider, and cache readiness before spending model calls.
See the [CLI reference](docs/cli.md) for configuration, spelling-correction limits, preview details, and file safety.

## MCP quickstart

Connect the installed executable to your MCP client using the [MCP setup guide](docs/mcp.md).
Use the executable's absolute path and `--mcp`. Keep existing client configuration and server settings.

The primary tool returns model-free plain text by default:

```text
get_transcript(url="URL")                  # filtered, with SponsorBlock fallback
get_transcript(url="URL", mode="full")     # skip SponsorBlock
```

Plain text preserves chapters or timestamp context. Request `output_format="markdown"` only if you want model editing through the server-selected backend.

Every retrieval tool accepts an optional `language` tag:

```text
list_caption_tracks(url="URL")                          # curated native tracks
list_caption_tracks(url="URL", include_translated=true) # include translations
```

Set `language = "auto"` in `[captions].language` to have the server ask the client to choose from curated native tracks. The CLI rejects `auto`.

| Tool | Use |
| --- | --- |
| `get_transcript` | Get the complete transcript as plain text or explicit Markdown |
| `get_video_info` | Get video metadata |
| `list_caption_tracks` | List curated caption tracks and their translation status |
| `get_transcript_segment` | Get original cues for a time range |
| `search_transcript` | Find words or phrases with timestamp links |
| `get_transcript_page` | Read a stored transcript in pages |

The retrieval tools never call a model.
They share the local source-caption cache with `get_transcript`. Markdown still makes model calls on each explicit request.
See [tool contracts and cache settings](docs/mcp.md#retrieval-tools).

To use the four packaged skills, enable the Skills extension in your MCP client and see [Skills over MCP](docs/mcp.md#skills).

## Common problems

- Run `yt-transcript --doctor` to check runtime, configuration, provider, and cache health without fetching captions or calling a model.
- `CACHE_UNAVAILABLE` from paging means the snapshot could not be stored. Call `get_transcript(mode="full", output_format="plain_text")` with the same language.
- `CAPTION_TRACK_REQUIRED` means `auto` could not resolve a track. Call `list_caption_tracks` and retry with a concrete language.
- See [Troubleshooting](docs/troubleshooting.md) for error codes and recovery steps.

## Documentation

- [Installation](docs/installation.md): prerequisites, verified releases, updates, and uninstall
- [Agent installation prompt](docs/agent-install.md): safe setup through an AI agent
- [Model providers](docs/providers.md): Pi, OpenRouter, DeepSeek, API keys, thinking, and token limits
- [CLI reference](docs/cli.md): modes, configuration, preview, and file safety
- [MCP setup](docs/mcp.md): client configuration, tool results, and cache settings
- [Pi prompt example](docs/pi-prompt.md): `/yt` commands for summaries, concept explanations, and Obsidian notes
- [Transcript behavior](docs/behavior.md): chapters, cleanup, summaries, metadata, and filtering
- [Troubleshooting](docs/troubleshooting.md): error codes and recovery
- [Development and releases](docs/development.md): tests, live-check approval, and release workflow
- [Changelog](CHANGELOG.md)

## License

The code has an [MIT](LICENSE) license.
SponsorBlock data has a [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) license unless separate permission is granted.
