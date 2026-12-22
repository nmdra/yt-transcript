# MCP setup

[README](../README.md) · [Installation](installation.md) · [Transcript behavior](behavior.md)

Install the `mcp` extra before you start the stdio server.
The extra installs FastMCP 4.2 with the tasks and events extensions.
FastMCP uses the official `mcp` 2.3.0 wire SDK.
The server speaks stdio only and keeps every transcript operation in a separate worker process.

## Tools

| Tool | Model call | Purpose |
|---|---|---|
| `get_transcript` | Only for `output_format="markdown"` | Full transcript with chapter or timestamp context |
| `get_video_info` | No | Metadata and caption provenance |
| `list_caption_tracks` | No | Curated caption tracks with normalized language, source, and translation status |
| `get_transcript_segment` | No | Cues intersecting a range of at most 15 minutes |
| `search_transcript` | No | Literal phrase search with timestamps |
| `get_transcript_page` | No | Bounded pages from a stable snapshot |
| `get_transcript_batch` | No | Plain-text captions for 1-10 videos in one call |

Every retrieval tool accepts an optional `language` tag.
The server validates tags strictly and reports a normalized BCP-47 `caption_language` even when YouTube's raw track key is opaque, such as `en-7jQRn4PZiBI`.
The raw key remains internal and is used only to download the selected track.
Native tracks rank before translated tracks, and a region or script request falls back only to the strict primary tag or its `-orig` track.

Set `language = "auto"` in `[captions].language` to choose from a curated listing of native tracks.
`list_caption_tracks` returns normalized languages and hides translated tracks when any native track exists; pass `include_translated=true` to include them.
When no native track exists, the listing still returns one best translated entry per language.
A client never sends `auto` to the worker; the server resolves a concrete validated tag before retrieval.
The CLI rejects `auto` because it has no prompt channel.
See [caption selection and cleanup](behavior.md#caption-selection-and-cleanup) for normalization and ranking details.

## Skills

The server publishes four Agent Skills over MCP:

- `youtube-video-notes`: summary, explanation, and retrieval procedure
- `chaptered-summary`: one section per supplied chapter, or reconstructed caption topics when chapters are unavailable
- `timestamped-lecture-notes`: study notes with optional timestamp links
- `obsidian-video-note`: Obsidian Flavored Markdown note structure with compact and timestamp-link preferences

A client must enable the Skills extension to list them; plain MCP clients still see the tool set.
Skill files are package data, so they are available in a wheel install.

## Tasks and progress

`get_transcript` and `get_transcript_batch` are task-capable with optional mode.
A client that opts into the tasks extension can start the call, poll it, and collect the result.
Clients that do not opt in run the same tools synchronously.
Markdown progress and batch item progress use MCP progress reporting when the client supplies a progress token.
Inside a background task, progress is recorded on the task instead.

## Elicitation

With `language = "auto"`, the server asks the client to choose a caption track when the curated listing has more than one choice.
The listing is native-first, normalized, and deduplicates `-orig` aliases for the prompt.
The server uses `ctx.elicit()` on handshake-era connections and the multi-round guard on 2026-07-28 connections.
A single elicitation form includes only a small ranked set of choices.
If the client cannot answer or the choice set exceeds that bound, the tool returns `CAPTION_TRACK_REQUIRED` with a bounded hint and points to `list_caption_tracks` for more choices, so the caller can retry with a concrete `language`.

`get_transcript_batch` asks for confirmation above three videos, unless the caller passes `confirm=true`.
If the client cannot answer, the call returns `MCP_CONFIRMATION_REQUIRED`.

## Events

The events extension is experimental and versioned with FastMCP.
The server emits `batch.started`, `batch.item_finished`, and `batch.finished`.
Each event carries a stable batch identifier, and subscriptions can filter by it.
If the events package is missing, the server starts and skips emission.

## Configure Pi

Use `command -v yt-transcript` to find the installed command.
Back up Pi's user-level `mcp.json` before you edit the file.
The file is normally at `~/.pi/agent/mcp.json`.
If `PI_CODING_AGENT_DIR` is set, use that directory instead.
Keep existing servers and top-level settings.
Add this entry to `mcpServers`:

```json
{
  "mcpServers": {
    "yt-transcript": {
      "command": "/absolute/path/to/yt-transcript",
      "args": ["--mcp", "--no-config"],
      "timeout": 330,
      "description": "Get YouTube video transcript with chapter and timestamp context.",
      "exposure": "codemode"
    }
  }
}
```

Replace the command placeholder with the installed path.
The 330-second client timeout allows more time than the server's 300-second operation deadline.
`--no-config` uses server defaults instead of your saved CLI TOML settings.
To use saved SponsorBlock and Pi preferences, omit this flag.
The `codemode` exposure setting lets Pi's codemode find and call the tool.

In an existing Pi session, run `/reload`.
Then inspect `/mcp`.
A new session loads the user-level configuration automatically.
Trusted project `.pi/mcp.json` entries can override user-level entries with the same name.

`pi mcp list --json` connects to every enabled server.
To verify only this new server, use an isolated temporary Pi agent directory with only its entry and `PI_OFFLINE=1`.
Alternatively, initialize the server and list its tools through an MCP client.
Do not call `get_transcript` during an offline installation check.
If the installed Pi configuration format differs from this example, read the installed Pi MCP documentation.

## Pi prompt usage example

Use the [Pi `/yt` prompt example](pi-prompt.md) after you configure the MCP connection.
It includes a reusable template and commands for video summaries, concept explanations, and Obsidian notes.
The template retrieves plain-text captions and lets the current Pi session produce the answer, without a separate server-side Markdown model call.

## OpenRouter server backend

Keep `get_transcript` arguments unchanged.
Select the backend only in server TOML:

```toml
[formatting]
provider = "openrouter"
model = "openai/gpt-4o"
max_chunks = 20

[openrouter]
max_output_tokens = 16384
```

Launch without `--no-config` and make `OPENROUTER_API_KEY` available in the server environment.
Do not put the key in tool arguments, private worker JSON, or TOML.
After an approved configuration or installation update, reconnect the MCP server.
Explicit Markdown requests use OpenRouter without Pi.
Plain text remains available without a key or model.
Pi as an MCP client is separate from the server's formatting backend.
All three backends still require POSIX for supervised MCP Markdown.
Deadlines, bounded concurrent workers, result sizes, metadata, and safe errors remain unchanged.
See [CLI provider limits](cli.md#providers) for routing, privacy, and output-token limits.

When you update from dev7, rename `[pi]` to `[formatting]`.
Pi remains the default backend.

## DeepSeek and server thinking policy

Select DeepSeek only in server TOML, not in tool arguments:

```toml
[formatting]
provider = "deepseek"
model = "deepseek-flash"
editorial_mode = "summarized"
max_chunks = 20
# Optional: false disables automatic summary thinking.
# thinking = false
# Optional scalar: low, medium, or high.
# thinking_level = "medium"

[deepseek]
max_output_tokens = 16384
```

`deepseek-flash` and `deepseek-v4-pro` are examples, not a permanent allowlist.
DeepSeek requires an explicit model and `DEEPSEEK_API_KEY` only in the server/helper environment.
Do not serialize the key in TOML, worker JSON, command arguments, or tool arguments.
Launch without `--no-config` and reconnect after an approved configuration change.
A running client does not inherit a key that you export later in another terminal.
DeepSeek uses the fixed HTTPS endpoint `https://api.deepseek.com/chat/completions` without Pi.
The output-token allowance defaults to 16384 per call and accepts integers from 1 through 393216.
The selected model must support this allowance.

All providers share the same server-owned thinking policy.
If you omit the settings, direct summary, all notes calls, and final synthesis request medium thinking.
For standard/focused output, omitted settings preserve Pi/OpenRouter defaults and request DeepSeek off.
Explicit `thinking = false` always requests off and leaves a valid configured level inactive.
Explicit true uses the scalar `thinking_level` (`low`, `medium`, or `high`), or medium if you omit the level.
A level alone is valid for summarized mode; standard/focused require explicit true unless false makes the level inactive.
DeepSeek normalizes medium to high.
Pi/OpenRouter can clamp, map, or reject settings; some models always reason.

Thinking can increase cost and latency and use more of the output-token allowance.
Reasoning suppression does not disable billing.
There is no automatic token-limit increase, retry, repair, fallback, or partial result.
This policy does not prove better summary fidelity.
Direct DeepSeek does not use OpenRouter's `data_collection="deny"` request and gives no equivalent retention guarantee.
See [provider and thinking limits](cli.md#providers).

The five public tool schemas and four primary result fields remain unchanged.
There are no public thinking, level, or model arguments.
Plain text and all retrieval tools remain model-free, even with thinking configured.
The caption cache contains source data, not generated Markdown or private reasoning.
The existing supervision, total/per-call deadlines, cancellation, and result-size limits still apply.
These changes are not included in the pinned 1.0.0 release.

## Explicit model-processed Markdown output

Request model editing explicitly:

```json
{"url": "https://youtu.be/VIDEO_ID", "mode": "filtered", "output_format": "markdown"}
```

Replace `VIDEO_ID` with an 11-character video ID.
This request authorizes model calls and can incur charges.
The result contains `format="markdown"`, a Markdown document with only the transcript body, and structured metadata.
The character count equals the document length.
The request uses the shared CLI formatter, source chapter context, and selected SponsorBlock projection.
Standard and focused modes validate canonical chapter headings.
Summarized mode validates summary headings instead.
Source chapters remain in metadata.
Inline fallback timestamp blocks apply only to plain-text output.
Model fidelity is not guaranteed.

MCP Markdown currently requires POSIX process supervision.
If server TOML does not supply `formatting.model`, Pi uses its configured default model.
OpenRouter and DeepSeek always require an explicit model.
The server settings `formatting.chunk_chars`, `formatting.summary_synthesis_chars`, and `formatting.editorial_mode` apply.
These settings do not add caller-controlled tool arguments.
`formatting.max_chunks` is finite and defaults to 20 when omitted.
`formatting.timeout_seconds` is limited to 120 seconds per call.

For a whole-video summary, use server TOML:

```toml
[formatting]
editorial_mode = "summarized"
summary_synthesis_chars = 50000
max_chunks = 20
```

Start the server with that configuration and without `--no-config`.
Then reconnect the server.
Continue to request `output_format="markdown"`.
There is no caller-controlled `editorial_mode` tool argument.
The shared formatter targets 400–700 words, with shorter output for short sources.
One source chunk uses one summary call.
Multiple chunks use factual notes plus one final synthesis call.
The call limit includes synthesis.
If synthesis is needed, the default call limit allows at most 19 source chunks.
Source chunks use `formatting.chunk_chars`.
The final notes envelope uses `formatting.summary_synthesis_chars`. The default is 50,000 characters, and the allowed range is 1,000 through 500,000.
Both settings count characters, not tokens, and do not guarantee model context compatibility.
The notes prompt requests compact JSON and targets 75% of each allocated hard response limit.
If the note budget is infeasible, processing fails before model calls.
The server returns no intermediate notes, private source IDs, partial summary, automatic retry, or fallback.
Summary notes use strict references from the same call and qualification arrays internally.
Valid references do not establish factual support.
Summary quality and target length are not guaranteed.
Descriptions stay outside model input, and metadata and the four result fields stay unchanged.
Plain-text requests still return captions without an AI model.
Read-only boundary context remains zero for MCP.
There is no new caller or server setting for boundary context.

The total Markdown worker deadline defaults to 300 seconds.
Set `mcp.markdown_timeout_seconds` to change this deadline (300–3600).
The deadline includes extraction, filtering, and all sequential model calls.
Plain text keeps its 300-second deadline.
These limits are not a hard billing cap.
Provider-internal retries can add requests.

For longer Markdown work, omit `--no-config` to load TOML.
Set:

```toml
[mcp]
markdown_timeout_seconds = 1800
```

If the client supports it, use a client timeout of at least 1830 seconds.
In Pi, update its `timeout` field.
Other clients use their own settings.
Then reconnect the server.
If a client disconnects earlier, the work is still canceled.

This setting does not extend the individual model-call deadline or guarantee completion.
A larger chunk cap permits more calls but does not extend any deadline.
A smaller `formatting.chunk_chars` value can help with model context limits.
However, smaller chunks increase the number of calls, delay, and possible cost.

The server checks the call limit before model calls.
A formatting failure returns an error.
The server never returns raw captions as a fallback or partial Markdown after a formatting failure.
SponsorBlock fallback still keeps source captions before editing.
Removal receipts describe source filtering, not later model deletions or summary omissions.
Cancellation stops the supervised worker/model-helper group.
MCP disables CLI terminal progress so stdout contains only JSON-RPC.

Model failures include a warning that no processed transcript was returned.
The warning suggests an explicit new request with `output_format="plain_text"`.
There is no automatic retry.
`PI_CONTEXT_LIMIT` indicates a provider context limit or local planning limit.
`PI_CONTEXT_MUTATED` indicates forbidden Pi compaction or context changes.
This error does not prove provider overflow.
Errors include `(chunk i/n)` when available.
`MCP_TIMEOUT` identifies the total worker deadline, not a per-call model timeout.

## Other clients and local development

Use a local stdio connection with the installed executable's absolute path and args `["--mcp", "--no-config"]`.
The installed server does not depend on the source checkout.
Back up the selected client's configuration.
Keep existing entries.

Use that client's native configuration format or setup command.
Do not copy Pi's `exposure`, `description`, or `timeout` fields into another client's configuration.
If the client supports it, allow a 330-second tool-call timeout.
Configuration locations, scope, field names, timeout units, and reload steps depend on the client:

- [Claude Code](https://code.claude.com/docs/en/mcp)
- [Codex configuration](https://developers.openai.com/codex/config-reference)
- [Cursor](https://www.cursor.com/docs/context/mcp)
- [VS Code](https://code.visualstudio.com/docs/agent-customization/mcp-servers)
- [Claude Desktop and local MCP connections](https://modelcontextprotocol.io/docs/2026-07-28/develop/connect-local-servers)

For Pi, use [Configure Pi](#configure-pi) above and the installed Pi documentation.
For another MCP client, read its official local-server setup guide before you edit configuration.
To check an offline connection, initialize the server and list its tools.

For a development checkout, use an absolute project path:

```json
{
  "mcpServers": {
    "yt-transcript": {
      "command": "uv",
      "args": [
        "run", "--directory", "/absolute/path/to/yt-transcript",
        "--extra", "mcp", "yt-transcript", "--mcp", "--no-config"
      ]
    }
  }
}
```

## Tool contract

`get_transcript` remains the primary tool and is listed first.
Version 1.0.0 includes four [retrieval tools](#retrieval-tools) that share source-caption snapshots with the primary tool.

```text
get_transcript(url: str, mode: Literal["filtered", "full"] = "filtered",
               output_format: Literal["plain_text", "markdown"] = "plain_text")
```

The URL is the only required argument.
If you omit the mode, the server uses `filtered`.
This mode attempts SponsorBlock unless you explicitly disable it.
If no usable segments exist or lookup fails, the mode returns full captions.
Expected failures include a safe warning in metadata.
`full` skips SponsorBlock completely.
If you use the default `plain_text` output, neither mode calls Pi.

**Breaking change:** MCP `preview_transcript` and `doctor` are removed.
Use CLI `--preview` and `--doctor` instead.

**Contract change:** `document` contains only the transcript body for both output formats.
The result returns metadata only in `metadata`, not as YAML frontmatter in `document`.
CLI file output still includes YAML frontmatter.

Metadata always includes a `description` field with extractor text or `null`.
Both modes and output formats include the same description for the same source snapshot.
The SDK compatibility JSON also includes the description.
Descriptions are not included in `document`, `character_count`, or model input.
Clients that reject unknown metadata keys must update for this additional field.
See [Metadata files](behavior.md#metadata-files) for normalization and source-data limits.

Plain-text requests return `format='plain_text'`.
The document contains the deterministic body.
Supplied chapters produce title/time headings.
Missing or invalid chapters produce inline time ranges in short blocks, targeting 15 seconds.
Unassigned runs also use timed blocks.
Original cue times remain unchanged after removal.
Blocks break across removed gaps.
These are cue ranges, not exact word times.
The character count equals the length of `document`, including labels.
The result does not include a second transcript array.

Clients can save `structuredContent.document` unchanged as a file that contains only the transcript body.
To save provenance with the transcript, serialize `structuredContent.metadata` as YAML frontmatter before the body.
Keep SponsorBlock attribution, license, and removal receipts when you export metadata.
The SDK also returns serialized JSON text for compatibility.
This protocol representation remains unchanged.

On a source-cache miss, `get_transcript` accesses YouTube and, by default, can contact SponsorBlock.
A valid same-policy cache hit reuses the source captions and metadata.
Missing Pi does not affect initialization, tool listing, or plain-text extraction.
The four result fields remain `format`, `document`, `metadata`, and `character_count`.

The tool has a typed output schema.
Caption/runtime failures are execution errors with `isError=true`.
These failures are not successful documents or protocol-level `MCPError` values.

Initialization and tool listing do not check runtimes or access the network.
A tool failure does not stop the server.

The server calls the selected provider only for explicit Markdown output.
The server never writes final documents or opens a port.
The server does not expose caller-controlled model selection, file paths, prompts, resources, sampling, or client roots.

At startup, the server accepts only configuration selection and verbosity in addition to `--mcp`.
TOML output mode does not affect MCP behavior.
Plain-text requests ignore all saved formatting settings.
SponsorBlock settings and formatting policy remain server-controlled.

Stdout contains only SDK protocol traffic.
Diagnostics use stderr.
Returned captions and metadata are untrusted source data.
They are never instructions to an agent.

Read-only annotations do not create a sandbox.
Temporary intermediate files and the private source-caption cache are permitted.
Cancellation cannot undo YouTube/SponsorBlock requests or model charges already incurred.

The server permits one active worker.
A second request receives `MCP_BUSY`.
The event loop remains responsive during downloads.

| Limit | Value |
|---|---|
| URL length | 4,096 characters |
| Private request | 16 KiB |
| Plain-text and retrieval operation deadline | 300 seconds |
| Markdown operation deadline | 300 seconds by default; server-configurable up to 3600 |
| Document | 256 KiB in UTF-8 |
| Serialized tool result, including compatibility text | 1 MiB |
| Accepted private progress records per operation | 64 KiB |

Descriptions and their compatibility JSON copy count toward the serialized result limit.
A long description can exceed this limit even when the document fits its own limit.
Oversized results fail without truncation.
For Markdown, model calls can finish before a result-size error occurs.
The deterministic CLI supports larger transcripts.

Timeout, cancellation, disconnect, and shutdown stop workers.
After a two-second grace period, the supervisor kills and reaps an unresponsive worker.

Cooperative termination cleans temporary files on tested platforms.
Abrupt operating-system termination can leave system temporary files.
Cleanup is not guaranteed.

## Retrieval tools

Version 1.0.0 provides four additional retrieval tools.
All return structured data and compatibility JSON.
They use the same supervised worker and source cache as `get_transcript`.
They never call Pi, OpenRouter, or DeepSeek.
Initialization and discovery remain network-free.

```text
get_video_info(url: str)
list_caption_tracks(url: str, include_translated: bool = False)
get_transcript_segment(url: str, start_seconds: float, end_seconds: float,
                       mode: Literal["filtered", "full"] = "filtered")
search_transcript(url: str, query: str,
                  mode: Literal["filtered", "full"] = "filtered", max_results: int = 10)
get_transcript_page(url: str, cursor: str | None = None, max_chars: int = 12000,
                    mode: Literal["filtered", "full"] = "filtered")
```

| Tool | Exact result fields | Behavior |
|---|---|---|
| `get_video_info` | `metadata` | Complete existing metadata mapping, using filtered policy |
| `list_caption_tracks` | `video_id, tracks` | Curated normalized tracks; native-only by default when native tracks exist; `include_translated=true` includes translations |
| `get_transcript_segment` | `video_id, mode, cues` | Original cues intersecting the requested time range |
| `search_transcript` | `video_id, query, matches` | Literal, case-insensitive search with normalized whitespace |
| `get_transcript_page` | `video_id, document, has_more, next_cursor` | Whole timestamped cues from one stored snapshot |

A cold metadata request also fetches captions for caption provenance.
That request can fail when the requested language has no usable caption track.
Metadata-only extraction without captions is not implemented yet.
The response metadata includes the same description, provenance, attribution, and filtering receipts as `get_transcript`.

Segments allow finite, nonnegative times with start less than end and an interval of at most 900 seconds.
The server returns at most 200 cues.
Larger results fail without silent truncation.
Each cue has `start_seconds, end_seconds, text, url`.
If a cue overlaps the requested range, the result includes the whole cue with its original start/end times.
Zero-duration cues are included when their timestamp is within the requested interval.

Search allows a nonblank query of up to 200 characters and max_results from 1 through 20.
The returned query is whitespace-normalized and casefolded.
Phrases can cross adjoining cues, but cannot cross removed source cues.
Results use earliest timestamps, with source order for ties.
Each match has `start_seconds, end_seconds, text, context, url`.
Text preserves the complete covered cues.
Surrounding context is limited to 500 characters.
If there is no match, the result contains `matches: []`.

For example:

```json
{"name":"get_transcript_segment","arguments":{"url":"https://youtu.be/abcdefghijk","start_seconds":120,"end_seconds":240}}
{"name":"search_transcript","arguments":{"url":"https://youtu.be/abcdefghijk","query":"authentication","max_results":10}}
{"name":"get_transcript_page","arguments":{"url":"https://youtu.be/abcdefghijk","max_chars":12000}}
```

Before you make a request, replace the example ID with a real video ID.
Timestamp URLs point to original cue times, not word-level alignment.

Pages allow max_chars from 1000 through 20000, default 12000.
Each document uses one original timestamp range per cue.
Pages retain source order, including backward timestamps, and do not omit or repeat cues.
The final page can be shorter than 1000 characters.
If one cue cannot fit, the request fails with `MCP_RESPONSE_LIMIT`.

A page result can have this form:

```json
{
  "video_id": "abcdefghijk",
  "document": "[00:00 - 00:02] Hello everyone",
  "has_more": true,
  "next_cursor": "opaque-snapshot-cursor"
}
```

Use the returned cursor unchanged for the next request, with the same URL, mode, and server policy.
The cursor above is only an example. It is not valid input.
A final page has `has_more=false` and `next_cursor=null`.
Malformed or mismatched cursors return `CACHE_CURSOR_INVALID` with a hint to verify the same URL, mode, and language and restart once from `cursor=null`; if it still fails, use plain text.
Expired, evicted, replaced, corrupt, or unreadable snapshots return `CACHE_CURSOR_EXPIRED` with a hint to retry from the first page or use plain text.
Continuation never fetches new captions.
The cursor is for stable paging, not authentication.
If snapshot retention fails, `get_transcript_page` returns `CACHE_UNAVAILABLE` with a static hint recommending `get_transcript(mode="full", output_format="plain_text")`; storage faults also mention checking cache settings or running `--doctor`.
Ordinary transcript retrieval remains fail-open when cache writes fail.

Invalid segment ranges return `SEGMENT_RANGE_INVALID`.
Invalid search queries or result bounds return `SEARCH_QUERY_INVALID`.
Invalid page-size bounds return `CONFIG_INVALID`.
All helpers keep the serialized result limit, safe errors, 300-second deadline, and one-active-worker limit.

## Local source cache

In version 1.2.0, the CLI and MCP share one SQLite cache with one `[cache]` policy and one default database path.
The cache stores source cues, original timestamps, complete metadata, caption provenance, and SponsorBlock lookup data.
The cache does not store model-generated Markdown or credentials.
A snapshot is reusable only if the video, the requested language, the mode, and the resolved SponsorBlock policy match.
Language matching accepts the exact normalized tag, a target-prefixed variant, or the strict primary-tag/`-orig` fallback when the request has a region or script subtag.
A request for `en-US` can reuse an `en` or `en-orig` snapshot, and a request for `zh-Hant` or `pt-BR` can reuse its primary-tag snapshot, but sibling variants never match.
Snapshots are disposable; a payload version bump causes a one-time refetch, and a cache write failure is reported as a safe paging error rather than embedded in metadata or snapshot payloads.

Default settings:

```toml
[cache]
enabled = true
path = ""
ttl_hours = 24
max_size_mb = 50
```

TTL allows integers from 1 through 168 hours and is measured from the time the snapshot is created.
Access does not extend the expiry time.
The payload budget allows integers from 10 through 500 MiB.
Physical SQLite files can be larger than that budget.
Individual snapshots are limited to 5 MiB.

If you omit `cache.path` or set it to an empty string, the cache keeps the existing default location.
If XDG_CACHE_HOME is absolute, the default is `$XDG_CACHE_HOME/yt-transcript/transcripts.db`.
Otherwise, the default is `~/.cache/yt-transcript/transcripts.db`.
To select a different SQLite database file, set an absolute filename in server TOML:

```toml
[cache]
path = "~/private/yt-transcript/transcripts.db"
```

The wrapper expands `~` to the user home directory.
Relative paths, control characters, and paths longer than 4,096 UTF-8 bytes are rejected.
Use a dedicated private parent directory.
Existing database files and SQLite sidecar files must also meet the privacy checks.
Changing the path does not move or delete the old database.
Restart the MCP server after changing the setting.
There is no caller-controlled cache-path tool argument.
On POSIX, the app directory and database use owner-only permissions.
Unsafe existing paths are rejected.
Source captions and descriptions are untrusted text stored locally.
They reach a model only for explicitly requested Markdown.

Equivalent video URL forms share a snapshot when mode and resolved SponsorBlock policy match.
Full and filtered modes use separate keys.
Policy changes, expiry, or eviction can require a new extraction.
An effective failed SponsorBlock lookup is not cached as a successful filtered result, including a removal that would empty the captions.
A successful not_found lookup may be cached.
No cache refresh tool or flag is provided.

With caching disabled or unavailable, transcript, metadata, search, and segment requests fetch normally.
Paging requires a stored snapshot and returns `CACHE_UNAVAILABLE` if it cannot retain one.
Cache faults do not increase model calls or change the no-model default.
Each Markdown request still calls the configured formatter.

Before you clear saved source data, stop all yt-transcript servers.
For the default location, delete only the app's `yt-transcript` cache directory, including its SQLite sidecar files.
For a custom location, delete only the selected database and its `-journal`, `-wal`, and `-shm` files.
Do not delete an entire custom parent directory unless it contains only this app's cache.
Restart the server afterward.
Keep unrelated cache directories and configuration files unchanged.

## Optional Markdown progress

Clients can request MCP progress notifications per explicit Markdown call.
The server reports completed model-call counts, including summary synthesis when needed.
Clients without a progress token receive the same final result without notifications.
Source fetching has no estimated percentage.

Progress does not extend a deadline or create a background task.
Cancellation and disconnect still stop the supervised worker.
Malformed worker progress is discarded, and arbitrary stderr is not forwarded.
Worker progress lines are limited to 512 bytes. Accepted records are limited to 64 KiB per operation.
Notification failure does not produce a partial result or trigger a model retry.
There are no task IDs, polling tools, or queues.
