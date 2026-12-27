# MF2 Formal Specification (General Edition)

Memory Factory 2.0.0 | December 23, 2026

This specification covers the general edition of MF2. Section 12 describes what we tested.

### Requirements

To try MF2 and Recall together, run this first.

~~~sh
python -m pip install tzdata numpy
~~~

We tested on Windows with Python 3.13.2, tzdata 2026.6 and NumPy 2.5.5. SQLite included FTS5 by default.

Place `mf2/` and `recallkit/` side by side in a fresh working directory. Run all commands from that parent directory.

1. Save `registry.json`, `profile.json` and `policy.json` from Recall section 8.1 in the parent directory. Save the input as `data/A.jsonl`. Leave the commands in section 8.1 until the last step.
2. Save the configuration in Recall section 8.4 (also in MF2 section 8.5) as `mf2.example.json` in the parent directory.
3. Follow MF2 section 11.1 to initialize once and import twice. MF2 writes records to `records/2026-01-01.jsonl` and saves positions in `intake/`.
4. Change three fields in `registry.json` as shown in Recall section 8.4. Run the three commands in section 8.1 to build the index, search and open the original.

- Code: [components/mf2](../../components/mf2/README.md). License: MIT.
- We tested the example in section 11.1 on Windows with Python 3.13.2. The standard library module `zoneinfo` requires Python 3.9 or later. Other Python versions remain untested.
- MF2 uses the standard library and the bundled `mf_converters`. It needs `tzdata` if the OS lacks time zone data. Recall uses NumPy.
- The CLI prints initialization messages and explanatory text in Japanese. Section 11.1 explains those messages in English.

## 1. What MF2 does

MF2 extracts messages from conversation logs and appends them to timestamped daily records without summarizing them. Each invocation runs one cycle and exits. Recall builds the index and handles searches.

**Scope of the guarantee.** Sources are append-only and MF2 is the sole writer of the records. At the interruption points in section 5, recovery tests found no duplicates or gaps among complete, convertible rows with usable timestamps that passed the filters. Excluded or malformed rows fall outside that scope. Detection and repair of manual edits are not guaranteed.

## 2. Data flow

Scan sources → convert and filter → check each day → append → commit positions → optionally back up → report status.

Each agent can have several sources. Each has its own record and state directories. A hold for one agent allows the other agents to continue.

## 3. Record format

MF2 appends one UTF-8 JSON object per line to `YYYY-MM-DD.jsonl`. The configured time zone determines the file date.

|Field|Meaning|
|---|---|
| `ts` | ISO 8601 event time with a UTC offset. Ingestion never substitutes the current time. |
| `actor` | Speaker. Converters use the configured user or agent name. |
| `role` | Speaker role, normally `user` or `ai`. |
| `type` | Message (`text`), tool use (`action`), or metadata and boundaries (`meta` / `event`). |
| `text` | Message, tool description, or boundary content. |
| `model` | Model name or `null` when unavailable. |
| `session` | Conversation identifier. |

Converted rows can also carry a nonempty `extra` object. Daily records omit `raw`. New or empty files use the configured line ending. Existing files keep the line ending found at the end of the file.

## 4. Input formats

- `cc` — Claude Code JSONL. Text blocks in a message are joined with newlines. Side conversations and API errors are skipped. A recognized continuation prefix produces a `meta` row with its text. Other messages flagged as compaction summaries produce only the marker `context_compacted`.
  - MF2 skips a user message only when it consists of one or more marker blocks with optional whitespace or line breaks around or between them. Each of `<command-name>`, `<command-message>`, `<command-args>`, `<local-command-stdout>`, `<local-command-caveat>`, `<system-reminder>` runs through its matching closing tag. A block starting with `[Request interrupted` ends at the next `]`. The exact sentence `Continue from where you left off.` also counts as one block. A single ordinary character outside the blocks keeps the entire message, including quoted markers and surrounding whitespace.
- `codex` — MF2 checks `payload.source` on the first complete line against the allowed sources. An indeterminate result holds that file. A file already classified as out of scope is not automatically reclassified. The `session_meta` and `compacted` records produce `session` and `compact` events respectively.
- `claudeai` — Point to an exported `conversations.json`. MF2 rereads the whole export when it changes, uses the conversation UUID, and creates no boundary rows. The configuration requires `kinds`, but this path applies neither the kind filter nor the `max_read_mb` cap.
- `jsonl7` — Applications supply all seven fields from section 3 as JSONL. See section 6 for boundaries.

These are the four accepted formats. Gemini CLI is also outside the supported set.

**Before importing Codex logs**, save a separate copy. The original logs can disappear. The backup in section 9.2 runs after ingestion.

### Codex header decisions

|First complete line of a new input|Result|
|---|---|
|`session_meta` with a nonblank string `payload.id` and a nonempty string `payload.source` on the allowed list|Ingest from the start.|
|Recognized subagent object or well-formed source string outside the allowed list|Exclude. The `codex_excluded` counts group these files by source.|
|Invalid JSON, wrong event type, missing or malformed payload or source, or missing ID for an allowed source|Hold this file at offset zero. This includes `null`, missing fields, empty objects, arrays, empty strings, numbers and booleans where metadata is required. Other files can progress.|

An unfinished first line waits for a newline. A line that fills the read limit before a newline is held. Newly pending files are retried even if the length and modification time are unchanged. Only repair metadata from a verified original. The reader never reconstructs missing content.

At upgrade, a previously excluded file at offset zero, or an old undecided zero-offset checkpoint with no new pending marker, stays outside automatic ingestion. Inspecting its header can produce a notice without changing a successful run to a failure. `notices` records changes in the review reason. `codex_review` lists outstanding cases. An undecidable header has no approval ID. Restore it and run normally to obtain a fresh decision. Entries with progress are not rewound.

For an eligible entry, verify its agent, source and relative filename. Keep a backup and pass its exact `review_id` to one regular ingestion cycle. Replace the placeholders below. Do not edit the position file.

~~~text
python mf2/mf2.py --config mf2.json --agent Example --recover-codex REVIEW_ID
~~~

This permits one additional file for one agent. Regular inputs for that agent are still processed. MF2 checks the identity, file metadata, header and source policy again. A stale ID fails. Run normally and check the latest result before retrying. If the lock is busy, recovery has not run. After the checkpoint is saved, `codex_recovered` identifies the approved file. A large input can require more cycles. Overlapping generations use the full record comparison in section 5. The review ID binds the header and file metadata, not every byte of the body. The append-only assumption still applies.

## 5. Processing and recovery

1. Acquire the agent's `mf2.lock` without waiting. Skip a busy agent. If `mf2_position.json` is missing, stop ingestion for that agent.
2. Skip JSONL files with unchanged size and modification time unless more data is pending. If the file is shorter than the saved offset or the SHA-256 of up to 4,096 bytes immediately before it has changed, reread a `cc` file from the start and hold other JSONL formats. This check cannot detect every edit.
3. Process through the last newline within the read limit. Wait for an unfinished line. Hold an overlong line without advancing. For `cc`, stop before an unparseable complete row or an eligible converted row with an invalid timestamp. Other JSONL formats count bad rows and continue, subject to the Codex first-line check in section 4.
4. Stop before appending to an incomplete daily record or one shorter than its saved size. Save the initial size for a new day before appending. Compare the tail beyond the saved size against pending rows, counting repeated occurrences.
5. For `cc`, match duplicates by timestamp, speaker, role, kind, and text. Full comparisons of exports or overlapping generations use the largest occurrence count for a row across files, less the count already recorded. Sort each day's batch by timestamp string, append it, then flush and call `fsync`.
6. Write the updated positions and daily sizes to a temporary file, sync it, and replace the position file. On `PermissionError`, make up to three attempts in total. Run the optional backup and report the result.

The tested interruption points were after saving a new day's baseline and after appending but before committing positions. The latter included two consecutive interruptions. Incomplete output requires manual attention. Other interruption points remain unverified.

## 6. Application writer

- `append(raw_dir, row, *, timezone="UTC")` rejects missing or empty `ts`, `actor`, or `role` and timestamps without a UTC offset. It writes the seven fields first and retains extra fields in the raw log. The argument sets the file's time zone. Rows end in CRLF and are synced after writing. The per-file writer lock applies on Windows only.
- `event(raw_dir, actor, kind, session, model=None, ts=None, *, timezone="UTC")` accepts `session` or `compact`. With no `ts`, it uses the current UTC time when creating the event. The `text` field contains a JSON string with `event`, `label`, and `session`. Labels are currently in Japanese.

## 7. Filtering sensitive information

**Conversation text is kept as written. Do not enter keys or passwords in a conversation.** The exception is a claude.ai export. MF2 trims its message text before applying the checks below.

MF2 drops tool descriptions and claude.ai message text that match any of these patterns. Matching is case-insensitive.

- The text contains `.env`, `.key`, `.pem`, `.pfx`, `id_rsa`, or `credentials`.
- A field name such as `password`, `passwd`, `token`, `secret`, `api_key`, or `client_secret` is followed by `:` or `=` and a nonblank value. For the last two names, the separator can also be a hyphen or omitted.
- The text contains `Authorization: Bearer`.
- A URL contains an embedded username and password.
- The text contains a fragment from `redacted_paths` after path separators are normalized.

Tool descriptions use up to 200 characters of the selected value.

`skipped_secret` counts only action rows dropped by the shared filter. Filters inside the `cc` and `claudeai` converters do not increment it. Other formats' message text and raw backups are outside this filter.

## 8. Configuration

Configuration is UTF-8 JSON. Relative paths use the working directory unless noted otherwise. The tables list input fields consumed by the code. Runtime state and warnings are separate.

### 8.1 Top-level settings

|Field|Value and default behavior|
|---|---|
| `version` | Required string `"2.0.0"`. |
| `timezone` | Time zone for daily records. Defaults to `UTC`. Resolved by ZoneInfo at runtime. |
| `user` | User label. Defaults to `User`. |
| `max_parallel` | Maximum concurrent agents. Positive integer, default 4. |
| `max_read_mb` | Read window per JSONL file. Positive number, default 64. Bytes are `int(value * 1024 * 1024)`. |
| `agents` | Nonempty array of agent objects. Required when `agents_dir` is absent. |
| `agents_dir` | Optional directory, absolute or relative to the configuration file. Its `<name>.json` files take precedence over the inline array. |
| `redacted_paths` | Array of path fragments, default `[]`. Blank values and a single `.` are rejected. Matching uses substrings after normalizing case and separators. |
| `action_keys` | Map of tool names to preferred input fields. Defaults to `{}`. Falls back to the first nonblank string. |
| `converters_parent` | Optional parent directory of `mf_converters`. Uses the bundled converters by default. |
| `backup_root` | Optional backup directory. Omit to skip copying. |

### 8.2 Agent settings

|Field|Value and default behavior|
|---|---|
| `name` | Required unique nonempty string. Must match the filename stem for a separate agent file. |
| `records` | Required daily record directory. |
| `intake` | Required directory for positions, the lock, and status. |
| `eol` | Line ending for new or empty records. Either `lf` or `crlf`, default `crlf`. |
| `enabled` | Boolean, default `true`. Explicit stops and invalid flag types take precedence over fallback settings. |
| `sources` | Required nonempty array of sources. |

### 8.3 Source settings

|Field|Value and default behavior|
|---|---|
| `id` | Required nonempty string unique within the agent. No vertical bars. Keep it stable for position tracking. |
| `format` | Required. One of `cc`, `codex`, `claudeai`, `jsonl7`. |
| `path` | Required JSONL directory or `claudeai` export file. |
| `kinds` | Required nonempty array of nonempty strings. Include `meta` for `cc`, and `event` for `codex` and `jsonl7`. See section 4 for exports. |
| `user` | Nonempty user label. Inherits the top-level setting. |
| `depth` | Positive integer. Default 1 selects files directly in the source directory. Only files at the specified level are listed. |
| `skip_names` | Substrings to exclude from filenames. Default `[]`. |
| `skip_dirs` | Directory names to skip at the first level. Default `[]`. |
| `codex_sources` | Accepted Codex sources. Default `["cli", "vscode"]`. |
| `backup` | Set to `true` to include raw logs. Off when omitted. The implementation checks truthiness. |

### 8.4 Invalid configuration

With `agents_dir`, MF2 saves valid settings in `mf2_last_good`. It uses an available last good copy for invalid settings and reports a warning. Deleted agent files stay deleted. Agents that cannot be identified or recovered are excluded. Processing stops if both the common settings and their fallback fail, or the configured agent directory cannot be listed.

Conflicting agents are excluded when effective names collide or output directories overlap each other or an input path. Overlap includes nesting. The tables describe intended inputs. The loader does not reject every unknown field or validate every type.

### 8.5 Example configuration

Save this as `mf2.example.json` in the parent directory.

~~~json
{"version":"2.0.0","user":"User","timezone":"UTC","agents":[
  {"name":"Assistant","records":"records","intake":"intake","eol":"lf",
   "sources":[{"id":"example","format":"cc","path":"data","kinds":["text","meta"]}]}
]}
~~~

## 9. Running MF2 and reading results

~~~text
usage: mf2.py [-h] --config CONFIG [--agent AGENT] [--all] [--init-empty]
              [--no-backup] [--recover-codex REVIEW_ID]

MF 2.0

options:
  -h, --help            show this help message and exit
  --config CONFIG
  --agent AGENT
  --all
  --init-empty
  --no-backup
  --recover-codex REVIEW_ID
                        Allow one reviewed Codex input for exactly one
                        --agent.
~~~

|Option|Behavior|
|---|---|
| `-h`, `--help` | Print help and exit. |
| `--config CONFIG` | Required for a run. Path to the configuration file. |
| `--agent AGENT` | Select by name. Repeat to select more agents. |
| `--all` | Select all agents. Takes precedence over `--agent`. |
| `--init-empty` | Initialize missing positions and keep existing ones. No ingestion. |
| `--recover-codex REVIEW_ID` | Approve one reviewed file. Requires exactly one `--agent`. |
| `--no-backup` | Skip backup for this cycle. |

Supply `--agent` or `--all`. A normal run prints a JSON array of per-agent results. Exit code 0 means all returned results have `ok=true`. Otherwise the code is 1. Argument parsing errors exit with 2. Initialization handles only selected eligible entries and exits with 0 on success.

### 9.1 Status fields

Normal results are also saved in `intake/mf2_status.json`. A busy lock returns `ok=true` and `complete=false` without updating the status file. Excluded or unknown agents return a configuration failure without writing an agent file.

- `time`, `agent`, and `seconds` give the start time, agent, and duration. Check `config_ok`, `config_warning`, and `common_warning` for configuration issues.
- Check both `ok` and `complete`. Pending data or a partial `cc` line can leave a successful cycle incomplete. `added` counts appended rows and `reread` counts rereads.
- `skipped_no_ts`, `skipped_secret`, and `skipped_bad` count missing times, filtered rows, and malformed input at their respective checks. `bad_lines` lists up to 20 locations. `held` lists holds and `notices` includes missing sources.

An explicit recovery request fails on a busy lock. The normal busy-lock result applies only to runs without a recovery request.

### 9.2 Backup

MF2 appends daily records and opted-in source JSONL files through the last newline to per-agent directories under `backup_root`. Equal sizes are skipped. A longer destination or a mismatch in the preceding 4,096 bytes holds the copy without overwriting it. Ingestion filters do not apply to backups. A single exported JSON file is outside this path.

`backup_bytes` counts bytes copied. A nonempty `backup_held` makes the cycle fail even after the position was committed. If the destination is omitted, `backup` explains why copying was skipped.

## 10. Outside the scope

MF2 does not run a daemon, schedule itself, contact a network service, search, or summarize. It does not delete source logs or daily records or edit earlier rows.

## 11. Initializing positions

For a fresh setup with empty record storage, initialize once as shown in section 11.1. The initial state is `{"version":1,"files":{},"days":{}}`. The first cycle starts at the beginning. Existing records require a separate migration that reconciles positions with stored records.

### 11.1 Import the same fictional conversation twice

Use the configuration in section 8.5 in a fresh working directory. Run the commands from the parent of `mf2/` and `recallkit/`.

Create `data` and save these four lines as `data/A.jsonl` in UTF-8 without a byte order mark. End the last line with a newline.

~~~jsonl
{"type":"user","uuid":"A1","sessionId":"A","timestamp":"2026-01-01T00:00:01Z","message":{"role":"user","content":[{"type":"text","text":"Remember the orchid on the windowsill."}]}}
{"type":"assistant","uuid":"A2","sessionId":"A","timestamp":"2026-01-01T00:00:02Z","message":{"role":"assistant","content":[{"type":"text","text":"I will remember that."}]}}
{"type":"user","uuid":"A3","sessionId":"A","timestamp":"2026-01-01T00:00:03Z","message":{"role":"user","content":[{"type":"text","text":"Water it on Saturday."}]}}
{"type":"assistant","uuid":"A4","sessionId":"A","timestamp":"2026-01-01T00:00:04Z","message":{"role":"assistant","content":[{"type":"text","text":"Saturday is the watering day."}]}}
~~~

Initialize the position file once. The command reports in Japanese that it created an empty position file. The sample output comes from an earlier test with the same input. Times vary between runs. The two JSON results below omit the Japanese backup message, which means that no backup destination was configured.

~~~sh
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant --init-empty
~~~

Run the first import.

~~~sh
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant
~~~

~~~text
[{"time": "2026-12-22T21:37:45+00:00", "agent": "Assistant", "ok": true, "complete": true, "config_ok": true, "added": 4, "skipped_no_ts": 0, "skipped_secret": 0, "skipped_bad": 0, "held": [], "notices": [], "reread": 0, "bad_lines": [], "seconds": 0.012}]
~~~

Run the same command again with the same input.

~~~sh
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant
~~~

~~~text
[{"time": "2026-12-22T21:37:46+00:00", "agent": "Assistant", "ok": true, "complete": true, "config_ok": true, "added": 0, "skipped_no_ts": 0, "skipped_secret": 0, "skipped_bad": 0, "held": [], "notices": [], "reread": 0, "bad_lines": [], "seconds": 0.011}]
~~~

The first run added 4 rows. The second added 0. After each run, the 4 records in `records/2026-01-01.jsonl` matched the input messages in both text and order. All three commands exited with code 0.

## 12. Verification scope

The deployed system uses all four input formats. During design, 25 test cases passed within the scope of section 1, with zero duplicates and zero gaps. On December 11, 2026, a four-line example in an empty folder added four rows and then zero.

Section 11.1 records the import tested in the general edition. Installation on a clean PC, Linux and macOS operation, all format combinations, and all interruption points have not been verified. A full public test suite is pending.

---

Authors: Aru · Shal · Lena · Fio
