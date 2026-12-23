# LLL (Left Leg Layer) — Specification

[components/lll](../../components/lll/README.md)
Public draft v0 · 2026-12-23  
Authors: Aru · Shal · Lena · Fio

## 1. What LLL is

LLL shows a short, per-owner view of current topics and conversation boundaries. For example, an explicit note to prepare a field notebook can still be visible on a later turn. Use its time and wording to find the original conversation in Recall when you need more detail. LLL does not store the original conversation.

## 2. What changed since the September release

The September edition of `docs/lll.md` described a view built from the tails of live conversation transcripts. It merged recent sessions by timestamp, split the conversation at gaps, and selected verbatim clauses as headings. It also described rules for surfacing notable statements and thinning older headings. Explicit topic entries and human priority marks were already part of that edition.

The current `lll_inject.py` displays **explicit topic entries and recorded conversation boundaries**. The writer supplies the topic wording. Automatic entries mark events such as starting a new session or finishing compaction. This display path does not extract headings from the conversation transcript on each turn.

## 3. Overview

1. An explicit topic action passes an owner and the topic text to `topic.py`. Host hooks can pass a session event and, when available, a session ID.
2. `lll_conf.py` reads `lll.json` to resolve the owner's storage, text limits, boundary wording and retention, colors, and display settings.
3. Topics and boundary rows are stored as UTF-8 JSON Lines in the owner's `logs/topics.jsonl`. Priority, colors, attention flags, completion, and categories are kept in separate files.
4. A host can call `safe_render(owner)` on each turn to obtain display text. LLL displays the index. Recall opens the original records.

## 4. Inputs and outputs

| Input | Stored record or result |
|---|---|
| An owner and topic text | An ordinary row contains `ts` and `topic`. The local `topic.py` trims surrounding whitespace and clips the text to the configured limit. The current limit is 30 characters. The host's panel-add endpoint rejects longer text. |
| A boundary event | `startup` and `clear` mean a new session. `compact` marks the end of compaction. The row stores `source` and, when supplied, `session_id`. A plain `resume` and configured excluded working directories produce no boundary. |
| A previously saved boundary | `sync_saved(owner, boundaries)` accepts `startup` or `compact`, a timezone-aware ISO timestamp, and a nonempty session ID. It restores the event at the recorded time and preserves the original timestamp in `event_ts`. |
| A render request | `render(owner)` and `safe_render(owner)` return text. The output can contain a shelf notice, attention flags, recent topics, and status marks. It is empty when there is nothing to show. |

An ordinary row looks like this. The time and text are illustrative.

```json
{"ts":"2026-12-23T09:15:00","topic":"Prepare the field notebook"}
```

## 5. Display and update rules

- With at least two boundary rows, the recent-topic view begins at the timestamp of the older of the last two in read order. Otherwise it uses the configured window, currently four hours. Today's entries show hours and minutes. Older entries also show the month and day.
- Consecutive ordinary entries with identical text are deduplicated. Session boundaries have their own rules. Previously saved events are deduplicated by source, session, and original timestamp. With the current settings, the gray mark expires after 24 hours, and cleanup keeps the two newest boundaries while archiving older ones.
- Colors, attention flags, completion, categories, and manual order are stored separately from topic text. The display can show marked topics outside the recent-topic section. The shelf holds longer-lived topics. Turn-by-turn output reports the count of unfinished shelf entries addressed to the selected owner. People decide edits and priorities, subject to the host's rules for actions such as temporary notes.
- An unreadable configuration raises an error in the configuration reader. The hook-facing `safe_render` turns exceptions into a short diagnostic line. Rendering skips unreadable topic rows and omits metadata from unreadable sidecar files.

## 6. What is verified, and what is not

`topic.py`, `lll_inject.py`, `lll_conf.py`, and `places.py` were copied into an isolated working directory and run with a synthetic owner. The test used its own configuration with an English display heading. The renderer returned:

```text
Current context: 06:40 * Prepare the field notebook
```

The test saved one explicit topic. Repeating it immediately added zero rows, and one topic appeared in the rendered output. A new-session event added one boundary, and a resume event added zero. This verified local input and output on Windows. The host UI and per-turn hook wiring, shelf transfers, concurrent writes, other operating systems, and a fresh installation of the public distribution were outside this test.

## 7. What comes with the example

**Included.** The [LLL example](../../components/lll/README.md) includes `topic.py` to record topics, `lll_inject.py` to display them, `lll_conf.py` to read settings and `lll.json` for the fictional owner `demo`. The example stores that owner’s data in `data/demo/` relative to the configuration file. Follow the README to record and display a topic.

**Not included.** The package omits host registrations, existing topics and shelf contents, the host UI and automatic hooks. There is no bundled walkthrough from an LLL topic to opening the original in Recall.
