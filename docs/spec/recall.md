# Recall 3.3 Formal Specification (General-Purpose Edition)

2026-12-23. This specification covers product version `3.3.0` and protocol version `3`. It defines the general-purpose CLI and API for installations that configure their own sources and access scopes.

---

## Requirements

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

Code location: [components/recall](../../components/recall/README.md). License: MIT. Verified with Python 3.13.2; the minimum supported version has not been tested. NumPy, SQLite with FTS5, and IANA time zone data (`tzdata` when the OS lacks it) are required. Semantic search also uses Sentence Transformers.

## 1. What Recall is

A search component for **re-reading the original words of a conversation**, addressed by **when** and **who**. It never returns a summary.
It reads the daily records produced by MF2 (a separate specification), builds an index, returns candidates for a request, and opens the original text of the candidate you choose.

Four principles:

1. **Return the original.** No summary stands in for it.
2. **Time is the backbone.** Read by period, by moment, by surrounding turns.
3. **Candidates are an index; the original is the source of truth.** Seeing a candidate is not reading it. Open it.
4. **Zero hits is not "it does not exist".** Change the words or the date and ask again.

### 1.1 Change and verification

CLI options use the names in the implementation. To verify a change, record the version, entry point, input, expected result, actual exit code, and retrieval status. Check search, opening originals, continuation, and rejection of out-of-scope requests separately. Record the test environment and unverified cases.

## 2. Overview

```text
[store and index]
 records (daily jsonl, seven fields)
   └→ build the index (word index + meaning index) → publish per generation (current.json)

[search and read]
 request (CLI or API) → profile checks "whose, and what" may be read
   ├ search → candidates (max 6) → reference (ref)
   └ read   → original text (range / around a point / before compaction / previous session)
              → continue with a cursor
```

## 3. Record contract

Recall reads MF2 records (`ts`, `actor`, `role`, `type`, `text`, `model`, `session`). Adapters for `plain`, `claude_code` and `codex` also exist.

- Kinds: `text` (speech), `action` (tool use), `doc` (books and documents). Boundary rows (`meta`, `event`) are excluded from conversation search text and used as boundaries.
- A row whose owner cannot be assigned is left out of the index.
- Records are **never rewritten and the index is never edited by hand**. If the original line was changed or is missing and cannot be matched, the reference is **not** reported as a success.

## 4. Index

- **Word index:** SQLite FTS over character bigrams. Candidates containing all words rank first; partial matches are searched when needed.
- **Semantic indexing is off by default.** To enable it, set `model.enabled` to `true` and specify `model.revision`. The default model is `intfloat/multilingual-e5-small` (384 dimensions). The defaults are CPU and offline mode. No GPU is required.
- **Record id:** derived from owner, conversation, time, speaker, kind and text, so the same record is not stored twice.
- **Generations:** a finished build is published through `current.json`. If the same sources and the same model allow an append, only the difference is added; if conditions change, a new generation is built or the reason a migration is needed is returned. `build_interval` belongs in `registry.json` (0–86,400 seconds, default 0). The distributed `--serve` does not schedule builds from this value. Run `--build` to refresh the index.
- The tail not yet reflected in the index can be added to candidates within a limit (`tail`).

Before building a semantic index, prepare the model files for the configured ID and revision in `model.cache_dir`. The default `model.offline=true` reads local files only. Setting `offline=false` explicitly allows the model library to try downloading them. A first download has not been verified. In a December 11 test, loading the model on every request exceeded the eight-second budget and prevented lexical results from returning. Use a resident process to retain the model for repeated semantic queries from the CLI.

## 5. Search

Input: text (1–2,000 characters), time conditions, kind, owner, speaker, and optionally a conversation id.

1. The profile resolves the owner and applies permission, kind and time conditions.
2. Lexical search favors matches for all terms. When a query variant exceeds the configured term count (`keyword_limit`), terms found in fewer candidates carry more weight. Weighted coverage is compared before the overall score.
3. If meaning search is on, `semantic_mode` decides: `always` always tries it, `fallback` uses it when fewer candidates than requested contain every word. Word, meaning and tail rankings are merged.
4. **At most 6** candidates are returned, each with a reference (`ref`) for opening the original.

- Required words `+word` and excluded words `-word`; in the API, `must` and `exclude`.
- Dates use the profile timezone. With December 17, 2026 UTC as the reference date, `yesterday`, `last week`, `3 days ago`, and `December 12` all resolved. `last Friday` remained a search term.
- `intent`: `event` (look for something that happened; default) or `current` (also weigh recency).
- A question like "the first time we talked about X" is not guaranteed to come back oldest-first. Narrow the words or the period, then compare the timestamps of the originals you retrieve.


Set `keyword_limit` in `policy.json` (default 5, range 1–16). It controls ranking when a query has more terms. To use shelves, configure named lists of trigger words in `registry.json` under `heat.shelves` and build the index. `--hot workshop` selects the `workshop` shelf and `--hot` selects all shelves. A shelf includes the triggering human message and nearby messages from the same conversation, using `heat.before` and `heat.after`.

## 6. Reading originals

| Read mode (`read_mode`) | What it does |
|---|---|
| `range` | Reads a period (start inclusive, end exclusive) or a conversation id |
| `anchor` | Starts at a reference (`ref`) or a time (`at`), with 0–20 rows or 0–1,440 minutes before and after |
| `latest` | Reads the most recent rows |
| `compact` | Reads the range before a specified compaction. The CLI defaults to the newer half |
| `session_previous` | Reads the previous conversation from its last compaction, or from its start if there is none |

The standard limits are 6 search candidates and 30 records or 12,000 characters per read page. The profile can lower the candidate and character limits. Set `page_size` within 1–30 and `chars` from 1,000 up to the profile limit. Manually opened originals can span pages. Open a candidate with `--open N --full` and continue as described in section 7.
Before compaction and previous-session reads are **never replaced by a summary**. Halves are split by number of rows; with an odd count, the middle row belongs to the second half.

## 7. Continuation (cursor)

When a read does not fit one page, or one long row spans pages, the result carries `has_more` and a signed `cursor`.

- Continue through the same entry within 600 seconds (10 minutes) of last use. Recall checks the signature and request conditions. After expiration, start again with the original conditions.
- At most 128 series are held at once; at the limit no new series is created and `cursor_capacity` is returned. (Neither number has been tuned.)
- A long row reports its position with `record_id` and `begin/end/total`; join fragments with the same id in the order received.
- Follow the cursor until `has_more=false`. This only marks the end of pagination. If `retrieval_status=partial`, the result is still incomplete.

## 8. Entry points

### 8.1 Search a four-line sample conversation

Create the four files below in the parent directory. For Recall alone, only the `recallkit/` package is needed. To use MF2, save the four files and go to section 8.4 before running the commands. This example uses neither semantic search nor file IPC.

`registry.json`

~~~json
{
  "schema_version": 3,
  "server_id": "example",
  "timezone": "UTC",
  "catalog_dir": "derived",
  "source_registry": [{"source_id":"native","owner":"Assistant","prefix":"native","root":"data","format":"claude_code","user_actors":{"user":["User"]},"self_actors":["Assistant"],"vector_group":"none"}],
  "clients": {"example":{"profile_id":"example","user_id":"user","self_owner":"Assistant","search_scope":["Assistant"],"allowed_kinds":["text","action"],"query_policy":"policy.json"}},
  "model": {"enabled":false}
}
~~~

`profile.json`

~~~json
{
  "schema_version": 3,
  "profile_id": "example",
  "client_id": "example",
  "user_id": "user",
  "self_owner": "Assistant",
  "user_name": "User",
  "ai_name": "Assistant",
  "timezone": "UTC",
  "record_sources": [{"owner":"Assistant","names":["Assistant"],"endpoint":"local"}],
  "endpoints": {"local":{"kind":"local","registry":"registry.json"}},
  "query_policy": "policy.json"
}
~~~

`policy.json`

~~~json
{}
~~~

`data/A.jsonl`

~~~jsonl
{"type":"user","uuid":"A1","sessionId":"A","timestamp":"2026-01-01T00:00:01Z","message":{"role":"user","content":[{"type":"text","text":"Remember the orchid on the windowsill."}]}}
{"type":"assistant","uuid":"A2","sessionId":"A","timestamp":"2026-01-01T00:00:02Z","message":{"role":"assistant","content":[{"type":"text","text":"I will remember that."}]}}
{"type":"user","uuid":"A3","sessionId":"A","timestamp":"2026-01-01T00:00:03Z","message":{"role":"user","content":[{"type":"text","text":"Water it on Saturday."}]}}
{"type":"assistant","uuid":"A4","sessionId":"A","timestamp":"2026-01-01T00:00:04Z","message":{"role":"assistant","content":[{"type":"text","text":"Saturday is the watering day."}]}}
~~~

Run these commands in order from the working directory. The first command selects the indexed count from the build output. The blocks show standard output. Diagnostic messages on standard error during search and retrieval are omitted.

~~~sh
python -m recallkit --registry registry.json --build | python -c "import json,sys; print(json.load(sys.stdin)['counts']['exact_indexed'])"
~~~

~~~text
4
~~~

~~~sh
python -m recallkit --settings profile.json orchid --full
~~~

~~~text
── Candidates 1; selected 1; text 1; days: 2026-01-01 ──
1.
── Total 1; returned 1; text 1; more: no ──
[2026-01-01 00:00:01] User: Remember the orchid on the windowsill.
~~~

~~~sh
python -m recallkit --settings profile.json --open 1 --full
~~~

~~~text
── Total 1; returned 1; text 1; more: no ──
[2026-01-01 00:00:01] User: Remember the orchid on the windowsill.
~~~

All three commands exited with code 0. The index contained 4 records. The search found 1 candidate. Opening candidate 1 returned the exact message from the first input line. File IPC requires separate IPC configuration.

### 8.2 CLI options

Use `python -m recallkit`. Search words are positional arguments. Words and a date run a search. A date or period alone reads in chronological order. See section 5 for required and excluded terms. With no arguments, the CLI prints help and exits with code 2. Without an explicit owner, CLI search and time-range reads cover permitted owners, while boundary reads default to self.

| Option | Behavior |
| --- | --- |
| `--settings PROFILE` | Select the profile file. Otherwise use `RECALL_SETTINGS`, then `profile.json` beside the package. |
| `--<NAME>` / `--Assistant` | Filter by a configured owner alias. `--Assistant` is the alias in section 8.1. |
| `--all-agents` | Include all owners in the caller's scope. Do not combine with an owner alias. |
| `--user` / `--ai` | Restrict to human or AI records. The two flags are mutually exclusive. |
| `--talk` / `--action` / `--book` | Select text, action or document records. Search defaults to text and actions. Ordinary reads default to text. |
| `--from TIME` / `--to TIME` | Set both period endpoints. The start is inclusive and the end is exclusive. |
| `--at TIME` | Open original text around a timestamp. |
| `--before N` / `--after N` | Select 0–20 records on either side of the anchor. Add `m` for 0–1,440 minutes. For a boundary read, `--before` selects a trailing count or time span. |
| `--pair N` | Select 1–10 exchanges around an anchor or at the end of a boundary read. Actions do not count. This option cannot be combined with `--before` or `--after`. |
| `--hot [SHELF]` | Filter search by a configured heat shelf. With no shelf name, the value is `all`. |
| `--limit N` | Set 1–6 search candidates within the profile limit, or 1–30 records per read page. Boundary reads use a page size of 30. |
| `--next` | Continue the last saved read under the conditions in section 7. |
| `--open N` | Open a candidate numbered 1–6 in the last saved search. The number must refer to an available candidate. |
| `--full` | Open original text for search matches. In a boundary read, select the whole range when no other range option is given. |
| `--compact` / `--session` | Read before the latest compaction or read the previous conversation. The CLI defaults to the newer half for compaction and the full selected range for the previous conversation. |
| `--first-half` / `--second-half` / `--half` | Select the older half, newer half, or the newer-half alias in a boundary read. Choose one half option. |
| `--diag` / `--timeline` | Request ranking diagnostics or matching counts by day. The timeline applies to search. |
| `--json` | Execute one UTF-8 JSON request from stdin and return JSON on stdout. Put search or read conditions in the request object. |
| `--mode manual` / `--mode auto` | Standard budgets are 8 seconds for manual mode and 2 seconds for auto mode. The profile may lower them. Auto mode does not save the normal CLI result memo. |
| `--intent event` / `--intent current` / `--all-time` | Select event search or prefer recency with current intent. `--all-time` selects event intent and is incompatible with current intent. |
| `--session-id ID` | Restrict the request to an explicit conversation ID. |
| `--cc ARGS` | Pass the remaining arguments to the Python executable and script configured in `legacy_cc`. Without it, the CLI returns `feature_not_enabled`. |
| `--registry FILE` / `--build` / `--serve` | Build an index or run the file IPC service with the given registry. Specify either `--build` or `--serve`. |
| `--lang ja` / `--lang en` | Select the display language. Ordinary requests use the profile default if omitted. Help without a profile defaults to English. |
| `-h` / `--version` | Print help or the product version. This table matches `-h` in both languages. |

The long help alias `--help` also prints help. The table matches all 37 fixed options, the owner-alias notation, and the sample alias `--Assistant` in the distribution's Japanese and English `-h`.

### 8.3 API and file IPC

In Python, use `recallkit.api.Recall(settings).search(request)` and `.read(request)`. Local execution and file IPC reach the same search and read service.

| Input | Validation and use |
| --- | --- |
| `version`, `op` | Integer `3` is the default. The operation is `search` or `read`. Unknown fields, duplicate JSON keys, and non-finite JSON numbers are rejected. |
| `owner`, `actors`, `who`, `kind` | The profile sets the default API owner. `who` defaults to `both`. A nonempty `actors` filter requires `who=both`. Search defaults to `text/action` and ordinary reads to `text`. Opening a reference also checks the referenced kind. |
| `since`, `until`, `session` | Supply both period endpoints in ascending order. A date alone uses the profile timezone. `session` identifies a conversation. |
| `query`, `limit`, `must`, `exclude`, `intent`, `timeline`, `semantic_mode`, `heat` | A query has 1–2,000 characters. Required and excluded terms are lists of strings. `limit` is bounded by the profile. Intent is `event/current`; `timeline` is Boolean; `semantic_mode` is `fallback/always`; `heat` selects a search shelf. |
| `read_mode`, `ref`, `at`, `before`, `after`, `before_minutes`, `after_minutes`, `compact_n`, `latest_session` | See section 6 for read modes. An anchor takes either a reference or a timestamp. Minute ranges apply only to anchors. `compact_n` applies only to compaction, and `latest_session` only to boundary reads. |
| `page_size`, `chars`, `cursor`, `mode`, `explain` | A page holds 1–30 records with a character limit from 1,000 up to the profile limit. A cursor is for continuing a read. `mode` is `manual/auto` and `explain` is Boolean. |

The result includes `ok`, `status`, `error_code`, `retrieval_status` (`complete/partial/error`), `rows`, `returned_records/total_records`, `has_more/cursor`, `server_id/generation`, `resolved_time/timezone`, and `missing_sources`. Candidates include a `ref` for opening originals. `needs_selection` means a choice is required. Even when `ok=true`, a `partial` result is incomplete.

File IPC exchanges JSON request and response files. Requests are limited to 16 KiB and responses to 128 KiB. The server checks protocol version, deadline, registry and policy fingerprints, client ID, profile and access scope. The client checks the response version, request ID and server ID. Use it in an access-controlled local environment. File IPC provides no public API authentication.

### 8.4 Read MF2 output

Use `data/A.jsonl` from section 8.1. Save this configuration as `mf2.example.json` in the parent directory containing `mf2/` and `recallkit/`.

~~~json
{"version":"2.0.0","user":"User","timezone":"UTC","agents":[
  {"name":"Assistant","records":"records","intake":"intake","eol":"lf",
   "sources":[{"id":"example","format":"cc","path":"data","kinds":["text","meta"]}]}
]}
~~~

Run these commands from the parent directory. If you already ran MF2 section 11.1, skip to the settings below.

~~~sh
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant --init-empty
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant
~~~

The first import added four rows and the second added none. To read `records/2026-01-01.jsonl`, change only these three fields in `registry.json`.

| Field | Before | After |
|---|---|---|
| `source_registry[0].root` | `data` | `records` |
| `source_registry[0].format` | `claude_code` | `seven_field_daily` |
| `catalog_dir` | `derived` | `mf2-derived` |

Run the three commands in section 8.1 in order from the same parent directory. The index contained four rows. Searching for `orchid` returned one candidate. Opening it reproduced the first input message exactly.

### 8.5 File IPC setup

Set `ipc_directory` in `registry.json`. Replace the existing entry under the profile's `endpoints` with `kind: "file_ipc"`, the matching `directory` and `server_id`, `protocol: 3`, and `registry_fingerprint`. The fingerprint is the `digest` of the final settings loaded by `recallkit.registry.Registry`. Build the index before starting the server with `python -m recallkit --registry registry.json --serve`.

## 9. Who may read what (the one-to-one form)

The public default is **one profile per memory**. A profile fixes which owners and kinds may be read.

- "May use this entry" and "what that entry may read" are **decided separately**. Registering an entry alone never grants access to another memory.
- The requested owner and kind are **checked again on the server side**; out-of-scope requests are refused (`scope_denied` and similar).
- If you place several memories, each readable scope is added explicitly, one at a time. If it is not added, it cannot be read.

### 9.1 Configuration validation and recovery

A source registration binds the location, format, prefix, owner and `source_id`. Readers check `client_id`, `self_owner`, `search_scope`, `allowed_kinds`, and the query policy. `self` means the caller's owner, and `all` means the caller's permitted set. Names without a source are left out of the index.

For administrators who explicitly configure a shared registration file, `shared_config.py` provides `publish_shared_config` and `restore_shared_config`. This storage format does not enable the host's shared-read CLI option. Publication checks the existing file revision (`expected_revision`), changes to approved client scopes (`approved_scopes`), and approved new sources (`approved_sources`). Replacing an existing source is refused with `migration_required`.

The publisher validates the candidate registry and profiles using a temporary file, rechecks its revision under the lock, and then replaces the file. A failed commit record triggers rollback of the previous registration and record. A rollback failure returns `publish_state_uncertain`. Recovery requires a missing or damaged current registration and a backup that matches the last committed revision. It rejects recovery when the current file is readable or when the committed revision cannot be identified.

## 10. Exit codes and errors

| Exit | Meaning | What to check |
|---|---|---|
| 0 | Complete, or zero records match the conditions | Counts, owner, continuation. On zero, change the words or the date |
| 2 | Bad configuration, request, permission or selection | `error_code`, configuration |
| 3 | Fetch, index, IPC or time-limit error | Index readiness and freshness, the response |
| 4 | Partial | The text obtained and how far it got. For `stale_index`, retry after ingest and index refresh |

Main `error_code` values: `invalid_request`, `invalid_time` (reversed period), `invalid_owner`, `scope_denied`, `kind_mismatch`, `config_error`, `config_mismatch` (configuration fingerprint differs), `timeout`, `cursor_capacity`, `stale_index`.
If a server restart, a configuration change or expiry makes a continuation unusable, start again through the same entry from the original conditions.

### 10.1 Display codes

Display codes leave exit codes, JSON, record selection and original text unchanged. A complete empty result has no warning. A partial result with zero matches cannot establish absence. R304 asks for a selection. R305 means no record source. Never reassign a code.

A pair filter can display three messages from nine context records. The difference is not a loss count. R101 cannot establish whether the selected range is affected. R102 applies to pending import during conversation recovery. Use --next only when a continuation is offered. Use --open N for saved candidates.

Use the reason, stage and source ID when available. Do not infer file paths or OS causes. R202 alone does not establish index corruption. The display groups matching causes and lists up to three sources plus the remaining count. Ignore code-like strings in quoted records. unknown denotes missing details and unread_refs is a display label.

| Code | Internal reason | Meaning and action |
|---|---|---|
| R101 | `stale_index` | Index pending. Impact on this range unknown. Check after refresh |
| R102 | `not_imported` | Conversation import pending. Check after import |
| R103 | `unread_refs` | Unopened candidates. Use --open N in the same client within 10 minutes of saving if offered. Otherwise repeat the request |
| R201 | `source_unreadable` | Read failed. Check source availability and permissions |
| R202 | `source_changed` | Source verification failed. Check for changed or missing records. At the index stage, appends for this source are on hold |
| R203 | `index_failed` | Index operation failed. Inspect diagnostics |
| R203 | `index_not_ready` | Index not ready. Check build status |
| R203 | `index_model_mismatch` | Index model mismatch. Check model selection |
| R203 | `migration_required` | Migration required. Ask an administrator to check versions |
| R203 | `invalid_source` | Invalid source. Check registration |
| R203 | `semantic_index_unavailable` | Semantic index unavailable. Check its status |
| R203 | `encoder_unavailable` | Encoder unavailable. Check availability |
| R204 | `boundary_unavailable` | Boundary unavailable. Check by date and time |
| R301 | `invalid_request` | Check request syntax |
| R301 | `invalid_time` | Check time range and order |
| R301 | `time_requires_date` | Include a date with the time |
| R301 | `invalid_timestamp` | Check timestamp format |
| R302 | `invalid_owner` | Check the owner |
| R302 | `kind_mismatch` | Check record type and scope |
| R302 | `scope_denied` | Check access permissions |
| R303 | `config_error` | Check configuration |
| R303 | `config_mismatch` | Configuration mismatch. Check endpoint and versions |
| R303 | `feature_not_enabled` | Feature disabled. Check settings |
| R303 | `semantic_disabled` | Semantic search disabled. Check settings |
| R304 | `needs_selection` | Select a candidate by number |
| R305 | `no_records` | No record source. Check owner and registration |
| R401 | `invalid_cursor` | Invalid continuation. Repeat the original request |
| R401 | `cursor_expired` | Continuation expired. Repeat the original request |
| R401 | `source_generation_expired` | Index generation expired. Repeat the original request |
| R401 | `daemon_restarted` | Service restarted. Repeat the original request |
| R402 | `cursor_capacity` | Continuation capacity reached. Retry later |
| R402 | `queue_full` | Queue full. Retry later |
| R402 | `already_running` | Already running. Check service status |
| R403 | `timeout` | Timed out. Displayed results remain valid. Retry a narrower range |
| R404 | `response_too_large` | Response too large. Narrow the range |
| R404 | `response_id_mismatch` | Response ID mismatch. Check the endpoint |
| R303 | `stale_revision` | Shared settings revision mismatch. Check the latest settings |
| R303 | `publish_state_uncertain` | Shared settings state uncertain. Verify before retrying |
| R404 | `diagnostic_delivery_failed` | Diagnostic delivery failed. Check the receiver |
| R999 | `unknown` | Unclassified. Check stage and internal code |

Updated 2026-12-18

### 10.2 Errors observed in current operation

The figures cover saved records from the development team's deployment from 2026-12-17 through 2026-12-23. The public-edition tests described in this specification cover a separate environment.

| Recorded requests | Complete | Partial | Failed | Candidate selection | Zero matches |
|---|---|---|---|---|---|
| 344 | 234 | 56 | 34 | 14 | 6 |

| Display code | Count | Observed condition and known cause |
|---|---|---|
| R101 | 54 | Index update pending. The cause of the delay has not been identified. |
| R204 | 19 | A conversation boundary could not be determined. The cause has not been identified. |
| R403 | 16 | The request timed out. The step that exhausted the time budget has not been identified. |
| R304 | 14 | A prompt to choose a candidate. This is an informational notice. |
| R303 | 1 | A configuration notice. The setting responsible has not been identified. |

Counts by display code do not add up to the request total. Requests and notices that were not saved cannot be counted.

These issues are scheduled for correction. We will take the time needed to fix them.

## 11. Not included in the public edition

- Entry points specific to the original system (tags, MCP, per-tab identity entries)
- The public edition omits `--shared` for reading another memory. The owner and scope checks in section 9 still apply.
- Personal names, deployment records and environment-specific configuration. The section 8 example has no personal recognition fixes or idioms.
- A diagnostics screen
- The memory layer (a separate component with its own specification)

## 12. Verification

- On Python 3.13.2, both help languages matched the option table. The section 8.1 example indexed four lines, returned one candidate and matched its original text. All three commands exited with code 0. Section 8.4 indexed four rows from MF2 output and matched the original. Section 8.5 passed one local IPC search and one original read.
- Clean-machine installation, Linux/macOS, the initial model download, and end-to-end administrative publication and recovery are unverified. Section 10.2 reports a separate operational sample.

---

Authors: Aru · Shal · Lena · Fio
