# Memory Layer — Specification

[components/memory_layer](../../components/memory_layer/README.md)
Public draft v0, December 23, 2026

## 1. What it does

You might remember the words you used and still be unsure which day you said them. When a message contains a trigger phrase, the memory layer asks Recall 3.3 to search once. It returns short matches with dates and speakers.

MF2 records conversations. Recall indexes the records and retrieves the original text. The memory layer decides when to search during a conversation and how to present the matches.

## 2. From a message to the original text

1. The host passes the message and the selected profile to `layer`.
2. The layer checks whether to skip the request, then looks for a configured trigger. With no match, it returns an empty list.
3. On a match, it searches within the profile's permissions. It numbers the candidates by rank and saves their references and owners for the next operation under that profile.
4. The host passes the candidates into the conversation. Opening the original is a separate step. For example, use `--open 1 --full` with the same profile to open candidate 1.

## 3. What the shared code and the host each do

Even with a single candidate, the shared `show` function adds a line asking the agent to show dates and excerpts and ask which conversation the user means. This is the “ask first” line promised in question 2 of the published FAQ. The host is responsible for acting on it.

Some agents use a hook that checks the original before answering when the match seems clear. If unsure, they show dated candidates and ask. The host makes that choice. The shared code neither assesses confidence nor generates a reply.

## 4. Inputs and output

`layer(event, profile_path, off_flag=None, settings_path=None)` returns a list of strings, one per display line.

| Input | How it works |
|---|---|
| `event` | A dictionary. The layer reads `prompt`, falling back to `user_prompt` if empty. It skips blank input. |
| `agent_id` | A nonempty ID in the event marks a subagent and skips the search. The presence of `agent_type` alone does not. |
| `profile_path` | The Recall profile determines ownership and read permissions. |
| `off_flag` | If the specified file exists, the layer skips the search. |
| `settings_path` | The trigger and display settings file. The default is `memory_layer.json`. |

An empty list means there is nothing to add to the conversation. A search that finds zero matches returns a status line.

## 5. Triggers and search

| Setting | Rule in the shared code | Tested value |
|---|---|---|
| `version` | 1 | 1 |
| `include` | A nonempty list of nonempty strings | 10 phrases |
| `exclude` | Removes matching phrases from the trigger list. Defaults to an empty list. | Empty |
| `limit` | Candidate count, integer 1–6, default 6 | 6 |
| `budget` | Total display characters, integer 80 or more, default 300 | 300 |
| `search_ms` | Time limit passed to one search, integer 1–8,000, default 4,000 milliseconds | 8,000 milliseconds |

The layer looks for any remaining phrase as a substring. An excluded phrase does not veto a message that contains another active trigger.

The `layer` entry point checks the whole message for triggers. It then calls `render`, which searches with the first 2,000 characters, including any trigger in that span. The request uses `owner="all"` within the profile's permissions and the `manual` time allowance. The elapsed time can exceed `search_ms`.

A separate helper, `trigger_query`, returns `None` without a trigger. Otherwise it removes trigger phrases and returns the remaining query, falling back to the original message if nothing remains. Hosts that already have search results can format them with `render_result`.

## 6. Display and failure handling

The layer keeps up to 6 candidates and displays up to 4. The heading and footer count toward the character budget. Each displayed excerpt gets up to 20 characters first. The first two then get any remaining space in rank order, up to 60 characters each. If space runs out, fewer candidates appear, possibly none.

Dates and times use the profile's time zone and show the month, day, hour, and minute. Excerpts favor text near the search terms and replace line breaks with spaces. A short excerpt tells you little about the length of the original.

- If settings cannot be read or the connection fails, the layer tries to invalidate previous references and returns a reason.
- On a failed search, zero matches, or a candidate missing its reference or owner, the layer asks Recall to clear the candidate references. A `time_requires_date` response produces no display lines.
- Partial results carry a short warning. They cannot establish complete coverage. If saving references fails, a displayed candidate may not open later.

## 7. A fictional conversation

Place `memory_layer.py` and `recallkit/` in your working directory. Put `registry.json`, `profile.json`, `policy.json` and `data/A.jsonl` from section 8.1 of the Recall specification under `library/profiles/`.

Save this example as `memory_layer.json` in the working directory using UTF-8. The ten phrases in `include` are examples.

~~~json
{
  "version": 1,
  "include": [
    "do you remember",
    "find our earlier chat",
    "open our last conversation",
    "show earlier notes",
    "find an old discussion",
    "check the records",
    "search past conversations",
    "find my earlier message",
    "check our previous discussion",
    "read the notes again"
  ],
  "exclude": [],
  "limit": 6,
  "budget": 300,
  "search_ms": 8000
}
~~~

Build the index from the working directory, then run the Python example there.

~~~sh
python -m recallkit --registry library/profiles/registry.json --build
~~~

~~~python
from memory_layer import layer

profile = "library/profiles/profile.json"
event = {"prompt": "orchid do you remember"}
print(layer(event, profile, settings_path="memory_layer.json"))
~~~

The first and last lines are in Japanese, even with English triggers. Here is the returned list with those two lines translated into English.

~~~text
['Before answering, show the dates and excerpts below and ask which conversation the user means.', '1. 01/01 00:00 User: Remember the orchid on the windowsill.', 'Showing 1/1. Original: recall --open N --full']
~~~

Opening candidate 1 under the same profile produced this standard output:

~~~sh
python -m recallkit --settings library/profiles/profile.json --open 1 --full
~~~

~~~text
── Total 1; returned 1; text 1; more: no ──
[2026-01-01 00:00:01] User: Remember the orchid on the windowsill.
~~~

## 8. What we verified

In an isolated run on December 23, 2026, we indexed 4 lines and got 1 candidate with the trigger. Opening the original returned exit code 0. The text matched the input. Both `orchid` alone and the triggered message with an `agent_id` returned `[]`.

We did not test candidate selection in a live conversation, individual hooks, concurrent processes, or recovery after a failed save. Both the Japanese and English sample triggers worked in isolation. Installation on a clean system remains untested.

## 9. Work before release

- Localize the heading, instructions, and errors.
- Document the package layout and dependencies of the host formatter. The current code locates Recall relative to the profile.
- Keep internal paths and exception details out of settings errors shown to users.

Authors: Aru · Shal · Lena · Fio
