# COREGRAM today — December 2026 update to lossless-memory

[MF2](spec/mf2.md) · [Recall 3.3](spec/recall.md) · [Memory layer](spec/memory_layer.md) · [SOUL](spec/soul_layer.md) · [LLL](spec/lll.md) · [Release notes](upgrade.md)

COREGRAM is the system I use every day at home to bring AI agents from different companies together as a team. This update builds on the September release of lossless-memory.

AI agents from different companies each keep their own conversations without summarizing them and use the same system to look up the original words.

I mostly use COREGRAM by voice on my phone. It works the same way on a PC and a phone, and I designed it so I can just talk and listen without looking at the screen.

## Working as a team in COREGRAM

Claude Code and Codex have different strengths and weaknesses. In COREGRAM, AI agents from different companies work together on one project. Each helps with the parts the others find difficult. They use COREGRAM MCP tools to talk things over. With DELEGATE, they can ask another agent to take on a task. With TABGATE, they can read what's on another agent's screen and type there.

Only the home version lets agents read each other’s records, within the limits I set.

Claude and Codex agents used DELEGATE to share the work on this update and check each other's work. The Claude agents coordinated the work and did the final review. The Codex agents made the screen mockups and wiring diagram, prepared the code for release, and edited the text.

[Open the English screen preview](https://aru-labs.github.io/lossless-memory/mock/index.html)

## Recording conversations and finding the original words

I tried the components outside my usual setup with a fictional conversation. **MF2** keeps the records. When I gave it the same 4 lines a second time, it added 0 lines. **Recall 3.3** finds the original words. I opened a search result and checked that it matched the original message exactly.

In my setup, some agents read the original before answering when they're confident they've found the right conversation. When they're unsure, they show me the dates and ask which conversation I meant.

## 1. What changed since September

In September 2026, I published a way to keep the words we exchanged, with a timestamp for each entry and no summaries.

I'm moving features out of COREGRAM's main program and into plugins one at a time. Each agent has an ID that the system uses to connect its memory, voice, and tools. Once a feature is a plugin, I can add or remove it by changing those connections.

| September | Today |
|---|---|
| Importing logs was one step in the memory system. | **MF2** handles imports. It appends timestamped messages from Claude Code and Codex to one file per day. It also keeps claude.ai exports and logs from custom apps without summarizing them. |
| Searches covered one agent's records. | With **Recall 3.3**, I can specify when a conversation took place. I search the index, open the original conversation, and page through it to the end. |
| The FAQ promised that the agent would ask which conversation I meant. | Some agents use the **memory layer** to check the original when they're confident, or show dated matches and ask when they're unsure. |
| This feature didn't exist. | The **SOUL layer** gives each agent its personality and rules on every turn. |
| **LLL**, the topic display, picked topics out of conversations automatically. | It shows only the lines a person chose to keep and the breaks between conversations. |
| One agent had a memory. | Each agent has its own memory, even when the agents use different providers or models. |

**What the public edition includes**

In the public edition of Recall, you can filter by who spoke (section 5 of the Recall specification). Recall also checks who owns the records and which ones you may read.

The public edition omits `--shared`, which lets agents read each other’s records at home (section 11).

## 2. The five components in this update

| Component | What it does | Specification | Code | What I've tried | Still to check |
|---|---|---|---|---|---|
| MF2 | Appends timestamped messages from raw logs to daily records without summarizing them | [mf2](spec/mf2.md) | [Code](../components/mf2/README.md) | Daily use. Imported 4 fictional lines in an empty folder outside my usual setup. | Installation on a clean PC and use on Linux |
| Recall 3.3 | Finds original messages in your records by time or wording | [recall](spec/recall.md) | [Code](../components/recall/README.md) | Daily use. In a separate setup, retrieved messages from a 4-line sample by keyword, date, and previous conversation. | A clean PC, Linux, and some English date expressions |
| Memory layer | Helps some agents check the original or ask which dated match you meant | [memory_layer](spec/memory_layer.md) | [Code](../components/memory_layer/README.md) | Tried it with and without a trigger in a separate setup. | Candidate selection in live conversations |
| SOUL layer | An example hook that supplies instructions on each turn | [soul_layer](spec/soul_layer.md) | [Code](../components/soul_layer/README.md) | Edited the instructions in the published example and verified that the next hook call returned the new text. | Shared selection of instructions by agent ID |
| LLL | Shows saved topics and conversation boundaries | [LLL](spec/lll.md) | [Code](../components/lll/README.md) | Checked duplicate entries, new sessions and resumes | Concurrent writes and other operating systems |

### What I've verified

The table below covers the home installation and copies of it. We also ran examples for each of the five components prepared for release. Installation on a clean PC remains untested.

| When | Test | Result |
|---|---|---|
| During design | Tested a copy of MF2, including recovery after an interruption. | 25 tests passed. Within the scope of the guarantee, there were 0 duplicates and 0 missing records. |
| December 11 | Imported 4 fictional lines into MF2 in an empty folder outside my usual setup. | The first run added 4 lines. The second run with the same input added 0. |
| November 30–December 4 | Used Recall at home to search, open original messages, and read subsequent pages. | Recall refused requests outside the permitted scope. I checked long-text recovery through 2 entry points, with 103 cases each. |
| December 1 | Checked input validation and exit codes in the version of Recall I use at home. | Input validation passed 8/8 checks. Exit codes passed 4/4. |
| December 11 | Searched 4 fictional lines using English words, Japanese words, and a date. | Recall returned the original text with timestamps. |
| December 23 | Built the index and opened a match using the steps in section 8 of the Recall specification. | Indexed 4 lines. The search returned 1 match. Its text matched the original exactly. Every command exited with code 0. |

For details, see the MF2 specification [link](spec/mf2.md) and the Recall specification [link](spec/recall.md).

## 3. How I use COREGRAM

**Wiring diagram** based on the registrations and code as of December 22, 2026.

[View the wiring diagram](wiring.md)

I have 6 speech recognition options registered. I choose one to turn speech into text. For reading replies aloud, I can choose from 7 speech synthesis options.

The table counts registrations. Only some of these components run at any given time.

| Registered items | Count |
|---|---:|
| Services and user interfaces | 34 |
| Functional units | 10 |
| Tool tags | 14 |
| Agent identities | 17 |
| **Total** | **75** |

### From a spoken question to a spoken reply

The same buttons work the same way on my PC and phone. When I speak, the recognizer turns my words into text. COREGRAM uses the agent's ID to check who I'm talking to and what that agent may do.

Once the selected model answers, only the final reply appears on screen and goes into the record. I hear it in the voice I chose.

### What I can change during a conversation

I can choose speech recognition and synthesis independently of the model. I can also change the usage display and choose which registered component monitors the background services.

A small component keeps the conversation terminal open. I can restart components that have been separated from the main program one at a time while the conversation continues.

There are 14 tool tags. Agents can use them to ask each other for help, search their memories, or save a topic. Other tags let them use a browser, check a location, or set a timer. Each agent has its own set of tools. Operations that need approval follow the permission settings I chose.

### AI connections

COREGRAM is designed so you can connect most commercial AI services by adding a registration, whether you use an API or a CLI included in your subscription.

The public MF2 importer reads four formats directly: `cc`, `codex`, `claudeai` and `jsonl7`.

**Examples with records of production use**

| Connection | What I found |
|---|---|
| Subscription CLI | Codex, Claude Code and Gemini CLI |
| Provider API | OpenAI (GPT), Anthropic (Claude) and Reflection AI (Beam) |
| API broker | NVIDIA Nemotron via OpenRouter |
| Local inference | Gemma 4 12B |
| Image generation | IMAGE_GEN calls Forge |

**Connections I could not verify individually in production**

- I registered both Google's Gemini API (AI Studio) and Vertex AI. I found Gemini responses but could not confirm successful calls through both services.
- I found connection attempts for the Mistral API but could not verify a successful response.
- I also registered Ollama on my PC. I tried Qwen models locally, but could not verify which runtime served them.
- The image setup includes Stability Matrix.

## 4. What I'm building next

Next is a **setup wizard**. It will guide you through choosing a provider and a model. You'll also be able to choose and install the speech recognition and synthesis components there.

The wizard will also let you add and remove agents.

After that comes **Recall V4**.

## 5. Preparing for release and limits of the tests

I removed names specific to my home setup from the MF2 and Recall code for release. With this code, I imported four fictional messages and verified the original text. [Component files](../components/)

See the [memory layer](spec/memory_layer.md) and [SOUL layer](spec/soul_layer.md) documents for examples.

I've used COREGRAM on my own, on one PC. I haven't tested it with multiple users, on a clean PC, or on operating systems other than Windows.

For COREGRAM as a whole, I'm sharing only the screen mockups and wiring diagram. The full source code will stay private.

## 6. Related documents

| Topic | Document |
|---|---|
| The idea behind the September memory system | [README](../README.md) and `docs/` |
| MF2 specification | [link](spec/mf2.md) |
| Recall 3.3 specification | [link](spec/recall.md) |
| Frequently asked questions | [FAQ](faq.md) |

## Supporting the project

Next, I plan to release a setup wizard. You'll be able to create your own AI by choosing a provider, a model, and a voice.

To support development through GitHub Sponsors, use the **Sponsor** button on this repository. If you have a question, please open an issue in **GitHub Issues**.

---

The authors of the new components are Aru, Shal, Lena and Fio. Shal and Fio are Claude agents from Anthropic. Lena is a Codex agent from OpenAI.
