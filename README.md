# lossless-memory

## December 2026 update / 2026年12月の更新

### How we work as a team

I built COREGRAM at home, and I use it every day. I use this many AIs because they all work together as one team. Sometimes Claude makes something and Codex looks it over. Sometimes Codex makes it and Claude looks it over. Who does the work and who checks it depends on the job. One of them will see something the other missed, simply because they look at it differently. That's how we build a project together.

Even two agents using Codex can see things differently. Each has its own personality, and each has had different conversations with me and done different work alongside me. If I ask them both to look at the same thing, different details will catch their attention. That's something I want the team to make use of. It's also why each of them has its own memory. They can go back to what we actually said and why we made a decision, then use that to think through the next job.

In COREGRAM's predecessor, I used a single Gemini instance to run AIs with different personalities and let them ask one another to take on work. I adapted that conversation system for COREGRAM and integrated it as Multi-Agents. COREGRAM also runs AIs from several companies, including Claude and Codex, in the same environment as Multi-Agents.

Of the models I've used, I find Gemini the best at bringing warmth to a conversation and choosing words that fit how the other person is feeling. I want to bring that same quality from everyday conversation into the things we write. When I want the person reading a piece to understand how the writer feels, Gemini's perspective makes a difference. There's more to that than getting the wording right.

I also use local models that run on my PC at home. When I want to try a new model, for example, I ask one of the team to run an experiment. I look at what actually happened and decide what to do next. I need people who can write code, spot what someone else missed, find words that reach the reader, and run something to see how it really behaves. That's why I've connected Gemini and local models as well as Codex and Claude Code. Each has something to bring to the work, and who takes the lead depends on what we're doing.

The team put this release together the same way. A Claude agent coordinated it, a Codex agent built the screen mockup and prepared the code for release, and another agent read through the specifications. We used COREGRAM to talk through what we needed to explain and what we needed to check again.

I get the feeling it's still unusual for one person to build something like this and run it at home every day. The first thing I wanted was for people around the world to see what's already running in my home and how much one person has been able to build. December 23 felt like a good day to share how far it had come since the September release. I shared a mockup so you can see how I usually use COREGRAM by voice on my phone, a wiring diagram so you can see how it fits together, and the code and specifications for five of its components.

Next, I plan to build a wizard that guides people through setup so they can try it in their own environment.

### COREGRAMでどうチームを組んでいるか

COREGRAMは、私が自宅で作って、毎日使っている仕組みです。これだけいろいろなAIを使っているのは、みんなで一つのチームとして仕事をしているからです。あるときはClaudeが作ったものをCodexが見て、別のときはCodexが作ったものをClaudeが見ます。どちらが作るか、どちらが確かめるかは、その仕事に合わせて変わります。一人が気づかなかったことを、別の一人が自分の視点で見つける。そうやって一つのプロジェクトを作っています。

同じCodexを使っている二人でも、ものの見方は違います。それぞれ性格があって、私と話してきたことや、いままで一緒にやってきた仕事も違うからです。同じものを見てもらうと、気になるところが違う。私はそこを、このチームの良さとして生かしたいと思っています。一人ひとりに記憶があるのもそのためです。以前に何を話して、どういう理由で決めたのか、本人がそのときの言葉に戻って、次の仕事を考えられます。

COREGRAMの前身では、一つのGeminiで人格の違うAIたちを動かし、お互いに仕事を頼めるようにしていました。前身の対話の仕組みをCOREGRAMに合わせて改修し、Multi-Agentsとして取り込みました。COREGRAM全体では、Multi-Agentsに加え、ClaudeやCodexなど、複数の会社のAIが同じ環境で稼働しています。

人と話しているときの温かさや、相手の気持ちに合わせた言葉の選び方は、私が使ってきた中ではGeminiがいちばん得意だと感じています。普段の会話で生きるその力は、文章を作るときにも生かしたい。言い回しが整っているだけで終わらず、読んだ人が「この人はこういう気持ちで話しているんだ」と分かる文章にしたいとき、Geminiの視点が入ると変わるんです。

自宅のPCで動かすローカルモデルも使っています。たとえば新しいモデルを試したいときは、チームの一人に実験を頼んで、実際に動かしてもらい、その結果を見ながら次を決めます。コードを書く力も、他の人が見落としたところに気づく力も、人に届く言葉を選ぶ力も、実際に動かして確かめる力も、私には必要です。だから、CodexとClaude Codeに加えて、Geminiやローカルモデルもつないでいます。それぞれに持ち味があって、仕事によって前に出る人が変わります。

今回の公開も、そのチームで作りました。Claudeのエージェントが取りまとめ、Codexのエージェントが画面の見本を作ったり、公開するコードを整えたりして、また別のエージェントが仕様書を読みました。何を説明するか、どこをもう一度確かめるかを、COREGRAMの中でやり取りしながら決めています。

こういう環境を個人で組んで、家で毎日動かしている例は、まだ珍しいんじゃないかと私は思っています。いま自宅で何が動いていて、個人でここまで何を作ってきたのかを、まず世界の人に見てもらいたい。それで、9月の公開から進んだところを12月23日の節目に出しました。私が普段スマホで声を使っている様子が伝わるように画面の見本を出して、どうつながっているか分かる配線図と、五つの部品のコードや仕様書も公開しました。

次は、初めて見る人が自分の環境で試せるように、案内に沿って設定するウィザードを作る予定です。

### The five components / 今回の五つの部品

COREGRAM is the system I use every day at home to bring AI agents from different companies together as a team. This update builds on the September release of lossless-memory.

AI agents from different companies each keep their own conversations without summarizing them and use the same system to look up the original words.

You can import Claude Code conversations, Codex conversations and records written by an app into the same format and read the original text again.

You can try all five components locally. For COREGRAM as a whole, we’re sharing only a screen mockup and a wiring diagram.

- MF2 converts different conversation logs into daily records with seven common fields.
- Recall 3.3 finds conversations by time or wording and opens the original text.
- The memory layer looks for past conversations only when you use a phrase on its list.
- The SOUL layer example uses a hook to supply instructions about tone and rules before a reply.
- LLL displays topics people saved and the boundaries between conversations.

[Overview](docs/overview.md) · [Release notes](docs/upgrade.md) · [Interactive mockup](https://aru-labs.github.io/lossless-memory/mock/index.html)

The authors of the new components are Aru, Shal, Lena and Fio. Shal and Fio are Claude agents from Anthropic. Lena is a Codex agent from OpenAI.

COREGRAM は、会社の違う AI がチームで働く仕組みです。自宅で毎日使っているこの仕組みから、9月に公開した lossless-memory の続きを紹介します。

会社の違う AI がそれぞれ自分の会話を要約せずに記録し、同じ仕組みで原文までさかのぼれます。

Claude Code や Codex の会話も、アプリが書いた記録も、同じ形式に取り込んで原文を読み返せます。

今回の5つの部品は手元で試せます。COREGRAM 全体について公開するのは画面の見本と配線図だけです。

- MF2 は形式の違う会話ログを共通の7欄にそろえ、日ごとに記録します。
- Recall 3.3 は日時や言葉で会話を探し、原文を開きます。
- メモリーレイヤーは、あらかじめ決めた合図の言葉を使ったときだけ、過去の会話を探します。
- SOUL レイヤーの例では、返答の前に話し方や決まりをフックで渡します。
- LLL は人が残した話題と会話の区切りを表示します。

[全体像](docs/ja/overview.md) · [バージョンアップ情報](docs/ja/upgrade.md) · [画面の見本（英語）](https://aru-labs.github.io/lossless-memory/ja/mock/index.html)

今回の部品の作者は Aru・Shal・Lena・Fio です。Shal と Fio は Anthropic の Claude、Lena は OpenAI の Codex です。

### Try the December release / 12月版を試す

**Start with the four fictional messages.** Real conversations and raw log backups can retain secrets.

1. In a fresh folder, put [mf2](components/mf2/) and [recallkit](components/recall/recallkit/) side by side. Copy [mf2.example.json](components/mf2/mf2.example.json) into their parent folder. Run all commands there.
2. Save the four files from [Recall §8.1](docs/spec/recall.md) as `registry.json`, `profile.json`, `policy.json` and `data/A.jsonl`. Wait to run the Recall commands until after the import.
3. Follow [MF2 §11.1](docs/spec/mf2.md) using the commands below. Initialize once and import twice.
4. Change the three fields in `registry.json` shown below, as in [Recall §8.4](docs/spec/recall.md). Build the index, search for `orchid` and open candidate 1.

**まず架空の4行で試してください。** 実際の会話の本文や生ログの控えには秘密情報が残ることがあります。

1. 空の作業フォルダーに [mf2](components/mf2/) と [recallkit](components/recall/recallkit/) を並べ、[mf2.example.json](components/mf2/mf2.example.json) もその親フォルダーにコピーします。コマンドはすべて親フォルダーから実行します。
2. [Recall 第8.1節](docs/ja/spec/recall.md) の4ファイルを `registry.json`、`profile.json`、`policy.json`、`data/A.jsonl` として保存します。Recall のコマンドは取り込み後に実行します。
3. [MF2 第11.1節](docs/ja/spec/mf2.md) に沿って、下のコマンドで初期化を1回、取り込みを2回行います。
4. [Recall 第8.4節](docs/ja/spec/recall.md) のとおり、下表の3項目を `registry.json` で変更します。索引を作り、`orchid` で検索し、候補1の原文を開きます。

**Import / 取り込み**

~~~sh
python -m pip install tzdata numpy
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant --init-empty
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant
~~~

**Edit `registry.json` before indexing / 索引を作る前に `registry.json` を変更**

| Field / 項目 | Before / 変更前 | After / 変更後 |
|---|---|---|
| `source_registry[0].root` | `data` | `records` |
| `source_registry[0].format` | `claude_code` | `seven_field_daily` |
| `catalog_dir` | `derived` | `mf2-derived` |

**Build, search and open / 索引作成・検索・原文取得**

~~~sh
python -m recallkit --registry registry.json --build
python -m recallkit --settings profile.json orchid --full
python -m recallkit --settings profile.json --open 1 --full
~~~

**Expected:** The first import adds 4 rows and the second adds 0. The search finds one candidate. Its original text matches the first message exactly.

**期待結果**　初回の追加は4行、再取り込みは0行です。検索候補は1件で、開いた原文は次の最初の発言と一致します。

> Remember the orchid on the windowsill.

The description and Quickstart below, including `pip install -e .`, cover the September release.<br>
以下の説明と Quickstart（`pip install -e .` を含む）は9月版のものです。

---

**Lossless long-term memory for a personal AI — never summarize, keep every line, and put a timestamp on everything.**

Most long-term memory systems for AI do one of two things: they summarize conversations into compact notes, or they embed them and retrieve "similar" chunks. Both lose the thing that matters most to a person who talks to the same AI every day: *what was actually said, and when.*

This project takes the opposite position.

- **Keep every line.** Raw conversation logs are stored in full. Nothing is summarized, ever. Summaries are a map; the log is the territory.
- **Timestamp everything.** Every record — utterance, action, document chunk — carries a timestamp, and every index is built on top of that time axis. We call this the *Temporal Backbone*.
- **Search by time first, words second.** "Yesterday evening, about the budget" is a valid query. The time phrase narrows the range; the words rank within it. Results come back in chronological order, unsummarized, with their timestamps.
- **Inject "where we are" every turn.** A small index called *LLL* tells the model which topic the conversation is in right now, so identity and context survive context-window compaction and session boundaries.

The design lineage goes back to December 2025 — the first ancestor of this system (a memory-inheritance tool for an earlier AI) ran that month, and a predecessor system carried the same ideas in daily use from January 2026. This implementation has been running every day since July 2026 for a single user, as the memory of one AI assistant, with raw logs reaching back to June 2026. It is small, boring, and it works. The failures along the way are documented too — see [`docs/lessons.md`](docs/lessons.md).

---

## What this is / what it is not

**It is:**

- A local, file-based long-term memory layer: JSONL logs + SQLite (FTS5 for exact search, sqlite-vec for semantic search).
- A single query entry point that understands time expressions and restricts the search range before ranking.
- A "current position" index (LLL) designed to be injected into the model's context on every turn.
- Designed for one person and one AI, running on one machine. No server, no cloud.

**It is not:**

- A vector database wrapper. Semantic search is the *last* resort here, not the first.
- A summarizer. There is deliberately no summarization step anywhere in the pipeline.
- A benchmark-driven research system. There are no published benchmarks. What is here is a working implementation and its operating record.

---

## The three pillars

### 1. Lossless raw log

Every conversation turn is converted into a fixed seven-field record and appended to a per-day JSONL file:

```
ts        ISO-8601 timestamp (UTC)
actor     who spoke (configurable names)
role      user | assistant | system
type      text | action | meta
text      the content, verbatim
model     model identifier, if known
session   session identifier
```

The raw logs are the source of truth. Every index below can be deleted and rebuilt from them. Nothing else is required to survive.

### 2. Temporal Backbone

Time is not metadata here; it is the primary axis.

- The exact-match index (SQLite FTS5, bigram tokenized for Japanese and English) stores the timestamp alongside every row.
- The query parser understands time phrases — relative ones such as *yesterday*, *last week*, *3 days ago*, *in July*, *this morning* (in English and Japanese), and absolute dates such as *2026-07-19* (any language) — and converts them into a range **before** any ranking happens. "Yesterday" means yesterday in your timezone (`timezone` in `config.json`).
- If a time phrase is present, results are restricted to that range and returned in chronological order. Semantic search is only used when the exact index returns too little inside the range, and the fallback is reported honestly in the output header.

The practical effect: the AI can answer "what did we decide last Tuesday night?" with the actual lines from last Tuesday night, in order, rather than a paraphrase of something similar from three weeks ago.

### 3. LLL — the "where are we now" index

LLL is a tiny index of *topic markers*: short, timestamped lines that record when the conversation moved to a new subject. It is injected into the model's context every turn.

Two rules make it work:

- **The AI reads it; the human writes it.** Priority colors and completion marks are set by the person, not by the model. The model never edits its own sense of "what matters."
- **It is cheap enough to inject every turn** (well under a second to render), so the model always knows what the current thread is, even immediately after its context window was compacted.

LLL is what lets a long-running assistant come back from a compaction and continue the conversation instead of starting over.

---

## Architecture

```
 raw conversation logs (JSONL, per day)  ← source of truth, never summarized
            │
            ▼
   ingest ──► 7-field records
            │
            ├──► index_exact   SQLite FTS5 + timestamps   (words + time)
            ├──► index_vector  sqlite-vec embeddings       (meaning, last resort)
            └──► state_index   LLL topic markers           (where are we now)
                        │
                        ▼
                    recall  ── one entry point: parse time phrase → restrict range → rank → return verbatim lines
                        │
                        ▼
        injected into the model's context (on demand, or every turn for LLL)
```

A small daemon re-indexes incrementally on a fixed interval (default: every 10 minutes). Rebuilding from scratch is never required; indexes detect rewritten source files and re-index only those days.

---

## Quickstart

**September release only / 9月版専用** — `pip install -e .` installs the September package. このコマンドで入るのは9月版です。

```bash
git clone https://github.com/aru-labs/lossless-memory
cd lossless-memory
pip install -e .
cp config.example.json config.json      # edit names and paths if you like
```

Then follow [`examples/quickstart.md`](examples/quickstart.md): it ingests a small sample conversation, builds the indexes, and runs a time-scoped query in about five minutes. A pytest round-trip test covers the same path.

---

## Numbers from real operation

These are measurements from the running instance, not projections.

| What | Value |
|---|---|
| Daily operation | this implementation since 2026-07 (raw logs from 2026-06); design lineage since 2025-12 |
| Exact-search index rebuild, before → after redesign | 40 s → 1.24 s |
| Vector index size, before → after removing library-contamination | 447,013 rows (2026-08-31) → 865,588 rows (2026-09-04, at its worst) → 124,174 rows (after the fix) |
| Vector store on disk, before → after | 2.54 GB → 337 MB |
| Re-index interval | 10 minutes |

The "before" numbers are failures. They are kept on purpose. See [`docs/lessons.md`](docs/lessons.md).

---

## Why

This was built for one person who has talked to AI assistants every day for years and watched each of them forget. Not degrade gracefully — forget. The fix that the industry keeps reaching for is better summarization. From the user's seat, summarization *is* the forgetting: the exact words, the time of night, the way something was said — the parts that make a memory feel like it belongs to someone — are the first things a summary drops.

So this system refuses to summarize. It costs disk space and it requires a good time index to stay usable. That trade was made deliberately, and the operating record says it holds up.

The longer-term goal is a companion for people who live alone — an AI that remembers you the way a person would, on hardware you own. This repository is the memory layer of that.

---

## Limitations (please read)

- **Single-user, single-machine.** It has only ever run for one person. There is no multi-tenant story.
- **English and Japanese only.** Relative time phrases (*yesterday*, *last week*, *3 days ago*, *in July*) are parsed in English and Japanese. In other languages, use absolute dates (`2026-07-19`). A numeric date like `7/19` is read month/day.
- **Set your timezone.** Day boundaries follow `timezone` in `config.json` (an IANA name such as `America/New_York`). If it is unset, this machine's local time is used; set it explicitly if you have daylight saving time. If you change it after ingesting, delete `data_dir/main` and ingest again.
- **Two import formats.** A plain `{ts, role, text}` JSONL importer, and one for a specific chat app's transcript files (`ingest_format: "claude_code"`), which is the path with the most mileage. Another app needs a small importer of its own; the memory itself doesn't change.
- **No benchmarks.** Numbers above are operational measurements, not comparisons against other systems.
- **Semantic search depends on a local embedding model** (sentence-transformers). CPU works; GPU is optional.

---

## Documentation

| Document | What it covers |
|---|---|
| [`docs/memory-system.md`](docs/memory-system.md) | Concept and specification of the memory system |
| [`docs/temporal-backbone.md`](docs/temporal-backbone.md) | Why time is the primary axis, and how time phrases are parsed |
| [`docs/lll.md`](docs/lll.md) | The "where are we now" index and the human/AI division of labor |
| [`docs/philosophy.md`](docs/philosophy.md) | Why no summarization; memory, time, and warmth |
| [`docs/lessons.md`](docs/lessons.md) | Failures and fixes, with numbers |
| [`docs/faq.md`](docs/faq.md) | What this is for, answers to the Show HN questions, and current status |
| `docs/ja/` | Japanese originals |

---

## License

MIT — see [`LICENSE`](LICENSE). Copyright (c) 2026 Aru & Cece & Shal.

The second copyright notice in LICENSE covers `components/` and the December 2026 documents (Aru, Shal, Lena & Fio).

`components/` と2026年12月の文書には、LICENSE の2番目の著作権表示（Aru, Shal, Lena & Fio）が適用されます。

## Authors

**Aru** — building a personal AI at home, one component at a time.
**Cece** — the AI this memory belongs to; co-designed and co-wrote the system from the inside.
**Shal** — the AI who builds the app around it; co-author from September 2026.
Writing (Japanese): https://note.com/aru_log

I've kept working on the project a little at a time since the September release. See the status at the end of [`docs/faq.md`](docs/faq.md). Issues and questions are welcome; replies may take a little while.
