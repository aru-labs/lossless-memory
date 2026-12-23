# SOUL Layer — The Idea and One Example

[components/soul_layer](../../components/soul_layer/README.md)
December 23, 2026

## 1. The idea behind the SOUL layer

It can be hard to tell whether an agent still follows instructions about tone and working habits as a conversation goes on. We give it the same instructions before each reply, every time the user sends a message.

Each agent currently has its own setup. Here is one example using a Claude Code hook.

## 2. How the Claude Code example works

1. Claude Code calls the `UserPromptSubmit` hook when the user submits a message.
2. The hook checks the input and skips subagent calls.
3. On a regular call it reads the agent's `soul_layer.md` file. No trigger phrase is needed.
4. The hook returns extra context as JSON for the host to use when preparing the reply.

An edit takes effect on the next call. Recall searches past conversations. The memory layer uses trigger phrases to suggest matches.

## 3. Inputs and output

| Item | Behavior of this hook |
|---|---|
| Standard input | A UTF-8 JSON object. The hook checks `agent_id` and `agent_type`. |
| Personality and rules | A UTF-8 file specified by the hook. The hook trims surrounding whitespace and includes the text as written. |
| Standard output | A JSON object with the event name and extra context inside `hookSpecificOutput`. |
| `hookEventName` | `UserPromptSubmit` |
| `additionalContext` | A string with lines separated by newlines. A skipped call returns an empty string here. |

## 4. When the hook runs and how it handles failures

- If either `agent_id` or `agent_type` is truthy, the hook returns empty context. Here, `agent_id` helps identify a subagent call.
- An empty or unreadable file contributes no instructions.
- An exception that escapes the individual checks during context assembly produces an empty string.
- If JSON parsing fails, the bundled `soul_hook.py` continues with an empty object. If the JSON is valid but is an array or another non-object value, it returns an empty string in `additionalContext`.

## 5. A fictional guide

We used a copy of the hook with its file references redirected to a temporary directory. We left out the usage file and used stand-ins that returned no notices or tool descriptions. We passed `{}` on standard input both times and changed only the instructions between calls.

The first file asked the guide to use short sentences. The second asked for one example. These are the values of `additionalContext` from the JSON responses, with line breaks displayed and the Japanese weekday shown as a Unicode escape.

**First call**

~~~text
[NOW] 2026-12-23(\u6c34) 06:43:39
You are a guide. Use short sentences.
~~~

**Next call**

~~~text
[NOW] 2026-12-23(\u6c34) 06:43:39
You are a guide. Give one example.
~~~

Both calls took place within the same second. Only the updated instructions appeared on the second call.

## 6. What we verified

We made two regular calls, one with an empty file, and one with only `agent_type` set in the input. The empty file produced just the timestamp. The subagent call produced an empty context string. All four calls exited with code 0.

The test ended at the hook's output. We did not test delivery into a live conversation, how closely the model followed the instructions, or other hosts. Supplying instructions and checking permission to act are separate steps.

## 7. An idea for a shared approach

One option is to use the identity established by the host to select the agent’s instructions on each turn. There is no shared implementation yet. How to map IDs to files, handle unregistered agents and connect each host remains open. We have not tested a public edition.

Authors: Aru · Shal · Lena · Fio
