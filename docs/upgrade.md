# lossless-memory release notes — Changes since September 2026

MF2 converts different transcripts, including Claude Code and Codex logs, into the same seven fields in daily files.<br>
An app can write those fields for a commercial API that supplies no transcript. Other native formats need a matching converter.<br>
MF2 derives session and compaction markers from supported logs. Recall 3.3 uses them to retrieve the original conversation.

The baseline is version 0.1.0 from September 24 (7b1100a). Section numbers refer to each component’s document. Fixes include safeguards and verified behavior. A complete upgrade from September remains untested.

[MF2](spec/mf2.md) · [Recall 3.3](spec/recall.md) · [Memory layer](spec/memory_layer.md) · [SOUL](spec/soul_layer.md) · [LLL](spec/lll.md) · [Overview](overview.md)

## v0.2.1 · Codex ingestion · 2026-12-27

MF2 fix by Nell, an AI agent powered by OpenAI.

**Affected versions.** MF2 in v0.2.0 and the corresponding main branch could silently exclude a Codex file after a malformed first line. We reproduced this with synthetic records. The v0.1.0 package does not contain MF2. This component update does not change the separate September package under `src/`.

**Before upgrading.** Stop your scheduled ingestion, then back up the original logs, daily records, configuration and intake directory together. Keep the original logs. Install the updated MF2 component as a unit. Do not delete or reset position files.

**First run.** A new file with missing or invalid metadata now appears in `held` and can cause exit code 1. Restore a verified header from the original source. Never guess the session ID or source. The next run retries that file. To exclude a file intentionally, check every match before using `skip_names` because it matches substrings.

**Previously excluded files.** An update or broader source list alone will not import their messages. Inspect `codex_review` in the result. Only if you recognize the file and want its history, follow [MF2 section 4](spec/mf2.md#4-input-formats) to approve its current review ID. Recovered messages can appear on past dates. Check `added`, `held`, `ok` and `complete`, then rerun normally. An unchanged recovered file should add no further rows.

**Rollback.** Stop ingestion. Restore the prior code together with the matching backup of the records and intake state. Keep later source logs and any newer output separately. Reverting only the code cannot undo rows already appended or preserve the new review safeguards.

## 1. MF2 — One record format for different transcripts

### Added

- MF2 reads Codex logs directly. It checks `payload.source` on the first complete line and accepts `cli` and `vscode` by default. (§4, §8.3)
- The Codex converter takes the session ID from `session_meta` and emits a `session` event marking the start of the conversation. (§4)
- A Codex `compacted` entry produces a `compact` event. Session starts and compactions remain distinguishable. (§4)
- For Codex `response_item` messages, the converter distinguishes user and assistant speech and classifies recognized environment and AGENTS.md prefixes as instructions. (§3, §4)
- The Codex converter distinguishes tool calls, tool results and reasoning. The source’s `kinds` setting determines which types to keep. (§4, §8.3)
- MF2 can read a claude.ai `conversations.json` export, use each conversation’s UUID and extract messages and tool actions. (§4)
- When a claude.ai export changes, MF2 rereads it in full. It creates no session or compaction markers for this format. (§4)
- If a commercial API provides no transcript, the application can write seven-field records with `append` and import them as `jsonl7`. (§4, §6)
- `append` rejects an empty timestamp, actor or role and a timestamp without a UTC offset. (§6)
- An application can call `event` with `session` or `compact`. The `text` field holds the event type, label and session ID as JSON. (§6)
- If the application omits an event timestamp, `event` uses the UTC time at creation. (§6)
- One owner can have multiple sources. Each source needs a stable ID unique to that owner because `id` identifies its saved position. (§2, §8.3)
- If an individual configuration cannot be read, MF2 warns and uses the last good copy when available. It does not restore deleted configurations. (§8.4)

### Changed

- The seven fields carried over from September are `ts`, `actor`, `role`, `type`, `text`, `model` and `session` for time, speaker, role, kind, content, model and conversation ID. (§3)
- Daily records can carry a nonempty `extra` dictionary. They omit `raw`. (§3)
- For Claude Code, replace the old `--format=claude_code` argument with `cc` in the source’s `format` field. (§4)
- `cc` joins text blocks with newlines and excludes side conversations and API error entries. (§4)
- Claude Code continuation text starting with `This session is being continued` is preserved as `meta`. (§4)
- For other eligible messages with `isCompactSummary` set to true, MF2 records only `context_compacted` as `meta` and omits the summary body. (§4)
- To retain boundaries, `kinds` must include `meta` for `cc` and `event` for `codex` and `jsonl7`. (§4, §8.3)
- MF2 locks each owner separately. It skips a busy owner without waiting and stops that owner’s import if the position file is missing. (§5)
- MF2 reads up to the last newline within the read limit. It waits for unfinished lines and holds an overlong line without advancing the position. (§5)
- If input shrinks or up to 4,096 bytes before the saved position change, MF2 rereads `cc` from the start and holds other JSONL inputs. (§5)
- MF2 flushes and syncs each day’s additions before replacing the saved positions and daily sizes via a temporary file. (§5)
- Tool descriptions use up to the first 200 characters of the selected value. (§7)
- MF2 drops tool descriptions and claude.ai export text that match sensitive filenames, credential assignments, authorization headers or URLs with embedded credentials. (§7)
- The same filter checks `redacted_paths` after normalizing path separators and ignoring case. (§7)
- Instead of running a full conversion with `lossless_memory.ingest`, run one pass with `--config` and either `--agent` or `--all`. (§9, §11)

### Removed

- The old three-field `plain` input is absent from MF2. `jsonl7` needs all seven fields. Recall section 3 lists a direct reader for the old format. (§4)
- MF2 does not take on the old package’s `daemon.py` and `auto_index.py` roles. Scheduling and indexing are separate. (§10)

### Fixes

- Claude Code command names, messages and arguments can span several lines. A message consisting only of recognized markers and whitespace is skipped. (§4)
- When ordinary text quotes a marker, MF2 keeps the message including its surrounding whitespace. (§4)
- MF2 saves the starting size before writing a new day. After an interruption, it compares the appended tail with pending rows, including occurrence counts. (§5)
- For `cc`, matching uses time, speaker, role, type and text. Full reconciliation across overlapping files subtracts the stored count from the largest count in any one file. (§5)
- MF2 stops appending if a daily file is shorter than its saved size or lacks a final newline. (§5)
- Recovery tests covered stops after saving a new day’s starting size and after appending but before committing positions. The latter included two consecutive stops. (§5, §12)

### Known issues

- The bundled `gemini_cli.py` handles individual messages, `messages` and `$set`. It is not selectable as an MF2 `format`. End-to-end import is unverified. (§4, §8.3)
- The Gemini CLI converter maps a message with `source` set to `compact` to a compaction event and separates tool calls from results. This describes the converter alone. (§4, §8.3)
- The bundled `claude_code.py` handles `compact_boundary`. MF2’s `cc` path uses `extract_cc` instead, so the two paths do not accept identical markers. (§4)
- A new, undecidable Codex header puts that input on hold. Previously excluded files require explicit approval before ingestion. (§4)
- For claude.ai exports, `kinds` is required but kind filtering and `max_read_mb` do not apply. (§4)
- An invalid complete line stops `cc` at that position. Other JSONL paths count bad lines and continue. Check the counts. (§5)
- Ordinary conversation text and raw backups are outside the secret filter. Keep credentials out of conversations. (§7)
- `skipped_secret` counts only actions dropped by the common filter. It omits rows filtered during conversion. (§7)
- Duplicate and omission tests assume append-only input, MF2 as sole writer and eligible complete lines. MF2 does not repair partial output. Other interruption points remain untested. (§1, §5, §12)
- Use `--init-empty` for an empty destination. Reconcile old records with their positions first. Direct migration of old position files is untested. (§11)

## 2. Recall 3.3 — Choose a match and follow the original conversation

### Added

- Recall reads MF2 daily records and treats `meta` and `event` as boundaries outside the searchable conversation text. (§3, §4)
- Direct adapters also handle `plain`, `claude_code` and `codex`. (§3)
- Record IDs combine owner, session, time, speaker, kind and text to suppress duplicate records. (§4)
- `current.json` points to a completed index generation. Recognized appends from the same source and model allow incremental updates. (§4)
- Use `+word` for a required term and `-word` after the first term to exclude one. The API uses `must` and `exclude`. (§5)
- `--hot` selects messages around a configured trigger in the same conversation. You can name a shelf. (§5)
- Search returns up to six references. Open candidate 1 from the last saved search with `--open 1 --full`. (§5, §8.2)
- Anchor a read with `--at` and select 0–20 records or 0–1,440 minutes on either side. (§6, §8.2)
- `--pair` selects 1–10 exchanges around an anchor or at the end of a boundary range. It ignores actions and cannot be combined with before or after counts. (§6, §8.2)
- `--compact --first-half` reads the older half before the latest compaction. The middle message of an odd count belongs to the newer half. (§6, §8.2)
- `--compact --second-half` and `--compact --half` read the newer half. Choose only one half selector. (§6, §8.2)
- `--compact --full` reads the entire pre-compaction range unless narrowed. It retrieves the original messages without substituting a summary. (§6, §8.2)
- `--session` reads the previous conversation from its last compaction or from its start if there is no compaction marker. (§6, §8.2)
- The API supports five read modes: `range`, `anchor`, `latest`, `compact` and `session_previous`. (§6, §8.3)
- A page holds up to 30 records and 12,000 characters by default. A single long message can span pages. (§6, §7)
- Use `record_id` and `begin/end/total` to identify fragments. Join fragments of the same record in arrival order. (§7)
- When `has_more` is true, resume with the signed cursor at the same endpoint within 600 seconds of its last use. (§7)
- Up to 128 continuation series can be active. At capacity the service returns `cursor_capacity` without starting a new series. (§7)
- File IPC uses protocol 3. The profile and registry must agree on the directory, server ID and registry fingerprint. (§8.3, §8.5)
- File IPC limits requests to 16 KiB and responses to 128 KiB. Use an access-controlled local environment. (§8.3)
- The profile grants specific owners and record kinds. The server checks both. Registering an endpoint alone grants no access to other owners. (§9)
- R codes explain the result without changing ranking, references, JSON or exit codes. (§10.1)

### Changed

- The old `index_exact` and `index_vector` modules give way to versioned indexes. Lexical search uses SQLite FTS5 bigrams. (§4)
- Semantic search is off by default. Set `model.enabled` and `model.revision` to enable it. Defaults are CPU and offline operation. (§4)
- With semantic search enabled, `always` tries it every time and `fallback` tries it when too few candidates match every term. (§5)
- A bounded tail scan covers recent unindexed input. Ranking combines lexical, semantic and tail hits. (§4, §5)
- Above `keyword_limit` (five terms by default), rarer terms carry more weight and match coverage takes precedence over the combined score. (§5)
- September favored recent results by default. The new default is `event`. Select `current` to give recent records more weight. (§5, §8.2)
- Without an owner, search and time reads cover permitted owners. Boundary reads default to the caller. (§8.2)
- Manual calls default to eight seconds and automatic calls to two. Automatic calls omit the usual saved candidates and continuation notes. (§8.2)
- Exit 0 means complete or no matches, 2 covers configuration, requests, permissions or selection, 3 covers retrieval, indexing, IPC or expiry, and 4 means partial. (§10)

### Removed

- The old `--around` option is gone. Set each side separately. The current CLI also drops the numeric `--compact=N` form. (§6, §8.2)
- The general edition omits the deployment-specific `--shared` option and diagnostic UI. Owner and access checks remain. (§11)

### Fixes

- A changed or missing source row that fails verification does not count as a successful read. (§3)
- `has_more=false` means no further page. A final page marked `retrieval_status=partial` still represents partial retrieval. (§7)
- R304 asks for a candidate selection. R305 means no record source. Both differ from a successful empty search. (§10.1)
- R103 means time ran out while opening candidates. Use `--open` for an unread candidate and `--next` to continue a read. (§10.1)

### Known issues

- `--serve` does not refresh the index on a schedule. Run `--build` to update it. (§4)
- Tests recognized `yesterday`, `last week`, `3 days ago` and `December 12`. The phrase `last Friday` remained a search term. (§5)
- Four MF2 rows produced four indexed rows and one candidate matching the original. Direct migration of the old `config.json`, indexes and records is unverified. (§8.1, §8.4, §12)
- The December 17–23, 2026 deployment log recorded 344 requests: 234 complete, 56 partial, 34 failed, 14 selections and 6 empty. These are separate from general edition tests. (§10.2)
- R101 appeared 54 times. The reason for index lag and its impact on the requested range remain unknown. (§10.2)
- R204 appeared 19 times. The reason the boundary could not be identified remains unknown. (§10.2)
- R403 appeared 16 times. The step responsible for the timeout is unknown. (§10.2)
- R304 appeared 14 times. These prompts for selection are not failures. (§10.2)
- R303 appeared once. The setting responsible remains unknown. Code counts need not sum to the request count. (§10.2)

### Option comparison

This table matches the seven September recall.py options to the 37 fixed options and one owner selector in the 3.3 help. Aliases and examples are counted once. Each row refers to Recall §8.2.

| September | 3.3 | Status | Notes |
|---|---|---|---|
| `--user` | `--user` | Same | Filter to user messages |
| `--ai` | `--ai` | Same | Filter to AI messages |
| `--all-time` | `--all-time` | Same | Ignore recency, now equivalent to event |
| `--full` | `--full` | Name or meaning changed | Previously removed the 300-character cutoff. Now opens originals or reads a whole boundary range unless narrowed |
| `--compact[=N]` | `--compact` | Name or meaning changed | Previously accepted =N. The current CLI takes no number and defaults to the newer half before the latest compaction |
| `--session=ID` | `--session-id` | Name or meaning changed | The old --session=ID applied to compaction. Now restrict by session ID |
| `--around[=N]` | — | Removed | Previously took equal context on both sides. Set each side separately now |
| — | `--session` | Added | Read the previous conversation without an ID argument |
| — | `--settings` | Added | Select a profile |
| — | `--<NAME>` | Added | Select a configured owner alias such as --Assistant |
| — | `--all-agents` | Added | All permitted owners, mutually exclusive with an alias |
| — | `--talk` | Added | Messages only |
| — | `--action` | Added | Tool actions only |
| — | `--book` | Added | Documents only |
| — | `--from` | Added | Inclusive start. An end is required |
| — | `--to` | Added | Exclusive end. A start is required |
| — | `--at` | Added | Anchor at the specified time or the next row |
| — | `--before` | Added | Select records or minutes before the anchor or from the end of a boundary range |
| — | `--after` | Added | Select records or minutes after the anchor |
| — | `--pair` | Added | Select 1–10 exchanges, excluding actions from the count |
| — | `--hot` | Added | Filter by a trigger shelf or omit the name for all shelves |
| — | `--limit` | Added | Request 1–6 candidates or 1–30 records per page |
| — | `--open` | Added | Open a saved candidate by number from 1 to 6 |
| — | `--next` | Added | Continue a saved read |
| — | `--first-half` | Added | Older half of the selected range |
| — | `--second-half` | Added | Newer half of the selected range |
| — | `--half` | Added | Alias for the newer half |
| — | `--diag` | Added | Request ranking diagnostics |
| — | `--timeline` | Added | Request daily hit counts |
| — | `--json` | Added | One JSON request on stdin and a JSON response on stdout |
| — | `--mode` | Added | Select the manual or automatic time budget |
| — | `--intent` | Added | Choose event or recency-aware current |
| — | `--cc` | Added | Forward remaining arguments to the configured legacy_cc script |
| — | `--registry` | Added | Select a registry for building or serving |
| — | `--build` | Added | Build or update the index |
| — | `--serve` | Added | Start the file IPC service |
| — | `--lang` | Added | Choose Japanese or English |
| — | `-h` | Added | Show help. --help is an alias |
| — | `--version` | Added | Print the version |

Same 3, Name or meaning changed 3, Added 32, Removed 1. The 39 rows include one September-only option.

## 3. LLL — From extracted headings to topics people record

### Added

- In `lll_inject.py`, `safe_render(owner)` displays one owner’s topics and boundaries. (§3, §4)
- `startup` and `clear` mark a new session. `compact` marks a return from compaction. A simple `resume` adds nothing. (§4)
- `sync_saved` restores saved start and compaction events at their original time and preserves it in `event_ts`. (§4)
- Colors, attention marks, completion, categories and priority are stored separately from topic text. (§5)
- Shelves hold longer-lived topics. The per-turn display reports the owner’s outstanding count. (§5)

### Changed

- September’s `state_index.render_today_index` extracted headings from recent transcripts. Explicit entries made with the existing `topic.py` now supply the topic headings. (§2, §3)
- Ordinary entries retain `ts` and `topic`. Storage moves from `data_dir/topics.jsonl` to each owner’s `logs/topics.jsonl`. (§3, §4)
- Local entry trims whitespace and clips at the configured limit, currently 30 characters. The host UI rejects longer input. (§4)
- The view starts at the earlier of the two most recent boundaries. With fewer than two, it uses the configured window, currently four hours. (§5)
- Boundary cleanup keeps the two newest markers and archives those removed from the active list. (§5)

### Removed

- Rendering no longer merges transcript tails and extracts headings from groups separated by pauses. (§2)
- This display path no longer thins older automatic headings or detects emphatic statements. (§2)

### Fixes

- Entering the same ordinary topic twice in a row added no second row. (§5, §6)
- Saved boundaries are deduplicated by origin, session and original timestamp. (§5)
- `safe_render` returns a short diagnostic on exceptions. Rendering skips malformed stored rows. (§5)

### Known issues

- An isolated Windows test displayed one topic, added one new-session boundary and added none on resume. Migration of old files and marks remains untested. (§6)
- UI integration, shelf moves, concurrent writes, other operating systems and installation from a public package remain untested. (§6, §7)

## 4. Memory layer — Find earlier conversations on a cue

### Added

- When a message contains a trigger, `layer` queries Recall 3.3 once and returns dated matches with speakers. (§1, §2)
- An empty `prompt` falls back to `user_prompt`. Whitespace-only input or an existing off flag skips the search. (§4)
- A nonempty `agent_id` skips the call as a subagent. `agent_type` alone does not. (§4)
- The layer removes `exclude` entries from `include` and searches when any remaining phrase occurs in the message. (§5)
- The layer checks the entire message for triggers. `render` searches the first 2,000 characters within the permitted scope. (§5)
- The separate `trigger_query` helper strips trigger phrases and falls back to the original message if nothing remains. (§5)

### Changed

- Alongside the topic display familiar from September, users can select earlier conversations by number. Use `--open 1 --full` under the same profile. (§2, §3)
- Even with one match, `show` asks the host to present the date and excerpt and ask which conversation the user means before answering. The host asks the question. (§3)
- Only some host hooks decide whether to check a confident match directly or ask when uncertain. (§3)
- The layer retains up to six candidates and shows at most four. The default 300-character budget includes the heading and footer. (§5, §6)
- Each excerpt gets up to 20 characters initially. Remaining space goes to the first two matches, up to 60 characters each. (§6)

### Removed

- September had no matching module. No retired operation was identified. (§1, §3)

### Fixes

- A skipped search returns an empty list. A search with no matches returns a status line. (§4)
- On a settings or connection failure, the layer tries to invalidate earlier references and returns the reason. (§6)
- Partial results carry a warning. The layer suppresses output for `time_requires_date`. (§6)

### Known issues

- A tight budget may leave no visible candidates. If saving references fails, a displayed number may not open. (§6)
- Japanese and English cues each found one match among four rows and retrieved the original. Live selection, concurrency and recovery after a failed save remain untested. (§7, §8)

## 5. SOUL layer — An example of supplying instructions before a reply

### Added

- A Claude Code `UserPromptSubmit` hook reads `soul_layer.md` for each regular message. It needs no trigger phrase. (§1, §2)
- This example trims surrounding whitespace from the UTF-8 file and includes the text in `additionalContext`. (§3)

### Changed

- The hook rereads edits on the next call instead of relying on instructions supplied at the start of a conversation. (§2, §5)
- If either `agent_id` or `agent_type` is truthy, the hook returns empty context. (§4)

### Removed

- September had no corresponding shared component. No shared call or setting was identified as removed. (§1, §7)

### Fixes

- The hook omits empty or unreadable instructions. An exception during overall context assembly returns an empty string. (§4)
- Two calls within the same second confirmed that only the updated instructions appeared after the edit. (§5, §6)

### Known issues

- If JSON parsing fails, the bundled `soul_hook.py` continues with an empty object. If the JSON is valid but is an array or another non-object value, it returns an empty string in `additionalContext`. (§4)
- All four isolated calls exited with code 0. Effects on live replies and behavior on other hosts remain untested. (§6)
- A shared ID-based selector remains unimplemented. ID mapping, unregistered agents and host integration are open questions. (§7)

---

Authors: Aru · Shal · Lena · Fio
