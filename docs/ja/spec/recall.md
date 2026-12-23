# Recall 3.3 正式仕様書(汎用版)

2026-12-23。対象は製品版 `3.3.0`、プロトコル版 `3`。記録元と閲覧範囲を設定する汎用CLI/APIの仕様です。

---

## 動かすのに必要なもの

MF2 と Recall を一緒に試すには、まず次のコマンドを実行します。

~~~sh
python -m pip install tzdata numpy
~~~

Windows の Python 3.13.2 で tzdata 2026.6 と NumPy 2.5.5 を使いました。SQLite の FTS5 は標準で使えました。

新しい作業フォルダーに `mf2/` と `recallkit/` を並べ、すべてのコマンドをその親フォルダーから実行します。

1. Recall 第8.1節の `registry.json`、`profile.json`、`policy.json` を親に置き、入力を `data/A.jsonl` に保存します。第8.1節のコマンドは最後に実行します。
2. Recall 第8.4節（MF2 第8.5節と同じ）の設定を親に `mf2.example.json` として保存します。
3. MF2 第11.1節で初期化を一度だけ行い、同じ入力を2回取り込みます。記録は `records/2026-01-01.jsonl`、取り込み位置は `intake/` に保存されます。
4. Recall 第8.4節のとおり `registry.json` の3項目を変更し、第8.1節の3コマンドで索引作成、検索、原文の確認を行います。

コードの入手先は[components/recall](../../../components/recall/README.md)。ライセンスは MIT です。Python 3.13.2で確認しました。最小対応版は未確認です。NumPy、SQLiteのFTS5、IANA時刻帯データ（OSに無い場合は `tzdata`）が必要です。意味検索には Sentence Transformers も使います。

## 1. Recall とは

会話の**原文**を、**いつ・誰が**で指定して**そのまま読み返す**ための検索の部品。要約は返さない。
MF2(別の仕様書)が作った日ごとの記録を読み、索引を作り、要求に合う候補を返し、選んだ候補の原文を開く。

芯は 4 つ。

1. **原文を返す。**要約で代用しない。
2. **時刻が背骨。**期間・時刻・前後の会話で読める。
3. **候補は索引、原文が正本。**候補を見ただけで「読んだ」と言わない。開いて確かめる。
4. **0 件は「無い」の結論ではない。**言葉や日付を変えて、もう一度引く。

### 1.1 変更と検証

CLIのオプション名は実装の名前を使います。変更を検証するときは、版、入口、入力と期待値、実際の終了値・取得状態を記録します。検索、原文取得、続き、権限外の拒否を個別に確かめ、試験環境と未確認の範囲を添えます。

## 2. 全体の流れ

```text
【保存と索引】
 記録(日ごとの jsonl・7 つの欄)
   └→ 索引を作る(言葉の索引 + 意味の索引)→ 世代ごとに公開(current.json)

【検索と原文】
 要求(CLI または API)→ プロファイルが「誰の・何を」読めるか照合
   ├ 検索 → 候補(最大 6) → 参照(ref)
   └ 読む → 原文(範囲・前後・圧縮の前・前の会話)→ 続きはカーソル
```

## 3. 記録の契約

Recall は MF2 の記録(`ts`・`actor`・`role`・`type`・`text`・`model`・`session`)を読む。ほかに `plain`・`claude_code`・`codex` のアダプターがある。

- 種別: `text`(発言)・`action`(道具を使った事)・`doc`(本・資料)。区切りを示す `meta`・`event` は、会話の検索の本文から外す(区切りとして使う)。
- 持ち主を割り当てられない行は、索引から除く。
- 記録の紙は**書き換えない・索引を直接編集しない**。元の行が更新・欠損して照合できない時は、その参照を成功扱いにしない。

## 4. 索引

- **言葉の索引**: SQLite FTS の 2 文字組。全語がそろう候補を優先し、必要なら部分一致も探す。
- **意味の索引**は既定でオフです。オンにするには `model.enabled` を `true` にし、`model.revision` に使うモデルの版を指定します。標準モデルは `intfloat/multilingual-e5-small`（384次元）。既定はCPU・オフラインで、GPUは不要です。
- **記録 ID**: 持ち主・会話・時刻・発話者・種別・本文から決める。同じ記録の重複を抑える。
- **世代**: 作成・更新が終わった物を `current.json` で公開する。同じ記録元と同じモデルで追記と判定できる時は差分を足し、条件が変わる時は新しい世代を作るか、移行が必要な理由を返す。`registry.json` の `build_interval` は更新間隔の設定値（0〜86,400秒、既定0）です。配布版の `--serve` はこれを使って索引を更新しないため、更新時は `--build` を実行します。
- 索引への反映が追いつかない末尾は、制限内で候補に加えられる(`tail`)。

意味検索では、モデルIDと版に合うファイルを `model.cache_dir` に用意してから索引を構築します。既定の `model.offline=true` ではローカルのキャッシュだけを読みます。取得時に `offline=false` を明示すると、対応ライブラリーがモデルの取得を試みます。初回取得は未確認です。12月11日の試験では、毎回モデルを読み込むと8秒を超え、文字検索の結果も返りませんでした。CLIから繰り返し意味検索する場合は、モデルを保持する常駐プロセスを使います。

## 5. 検索

入力: 文(1〜2,000 字)・時間条件・種別・持ち主・発話者・(必要なら)会話 ID。

1. プロファイルが持ち主を解決し、許可・種別・時間条件を適用する。
2. 言葉の索引で全語一致を優先します。検索語の組が設定の語数上限（`keyword_limit`）を超えると、候補内で出現の少ない語に重みを付け、一致率を総合点より先に比べます。
3. 意味検索が有効なら、`semantic_mode` に従う。`always` は常に試し、`fallback` は全語一致が要求数に満たない時に使う。文字・意味・末尾の順位を統合する。
4. **最大 6 件**の候補を、原文を開く参照(`ref`)つきで返す。

- 必須語 `+語` と除外語 `-語`。API では `must` と `exclude`。
- 日付はプロファイルの時刻帯で解釈します。例は `yesterday`、`last week`、`3 days ago`、`December 12`。この4つは2026年12月17日（UTC）を基準に確認しました。`last Friday` は日付に解決されず検索語のままでした。
- `intent`: `event`(出来事を探す・既定)か `current`(新しさを加味する)。
- 「最初に話した日」のように最古を探す問いは、自動では古い順になる保証がない。語や期間を絞り、取得した原文の時刻を比べる。


`keyword_limit` は `policy.json` の設定です。既定5、範囲1〜16。検索語がこれを超えたときの順位付けに使います。棚は `registry.json` の `heat.shelves` に名前と合図語の配列を登録して索引を作ります。`--hot workshop` は `workshop` 棚、`--hot` は全棚を指定します。合図がある人の発言と同じ会話の前後を対象にし、前後の件数は `heat.before` と `heat.after` で指定します。

## 6. 原文を読む(5 つの読み方)

| 読み方(`read_mode`) | 何をするか |
|---|---|
| `range` | 期間(開始を含み終了を含まない)か会話 ID で読む |
| `anchor` | 参照(`ref`)か時刻(`at`)を起点に、前後の件数(0〜20)か分数(0〜1,440)を読む |
| `latest` | 直近を読む |
| `compact` | 指定した圧縮の前の範囲を読む。CLIの既定は後半 |
| `session_previous` | 前の会話の最後の圧縮以降を読む。圧縮印がなければ開始から |

検索候補は標準で最大6件、読取りは1ページ最大30件・12,000字です。プロファイルで候補数とページの字数の上限を下げられます。`page_size` は1〜30、`chars` は1,000字からプロファイル上限までです。手動で開く長い原文はページをまたいで取得できます。候補を `--open N --full` で開き、第7章の手順で続きを読みます。
圧縮の前・前の会話は、**要約で代用しない**。前半・後半は発言数で分け、奇数件の中央は後半に入れる。

## 7. 続き(カーソル)

読みが 1 ページに収まらない時や、長い 1 件がページをまたぐ時は、`has_more` と署名つきの `cursor` が返る。

- 最後の利用から600秒（10分）以内に同じ入口で続けます。署名と取得条件を照合します。期限切れなら元の条件からやり直します。
- 同時に持てるのは 128 系列まで。上限では新しい系列を作らず `cursor_capacity` を返す(この 2 つの数の最適性は未検証)。
- 長い 1 件は `record_id` と `begin/end/total` で位置が分かる。同じ ID の断片を受け取った順につなぐ。
- `has_more=false` は次のページがないという意味です。`retrieval_status=partial` なら、最後のページでも一部取得です。

## 8. 使う入口

### 8.1　架空の会話4行を検索する

親フォルダーに次の4ファイルを用意します。Recall 単独なら `recallkit/` だけで試せます。MF2 と通して試す場合は、4ファイルを保存したらコマンドの実行前に第8.4節へ進みます。意味検索とファイルIPCは使いません。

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

作業フォルダーで順番に実行します。最初のコマンドは索引作成の出力から登録件数を取り出します。以下は標準出力です。検索と原文取得の際に標準エラーへ出る診断は省いています。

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

3コマンドとも終了値は0でした。4行を索引に登録し、検索で1件が見つかりました。候補1を開いた本文は入力の先頭行の発言と一致しました。ファイルIPCで使う場合は別途IPCの設定が必要です。

### 8.2 CLIのオプション

入口は `python -m recallkit` です。文字列の検索語は位置引数です。語と日付を組み合わせると検索し、日付または期間だけなら時系列で読みます。必須語と除外語の形は第5章のとおりです。引数を付けなければヘルプを表示して終了値2を返します。持ち主を指定しない場合、CLIの検索・時刻・期間は許可内全体を対象にし、区切りの読取りは本人が既定です。

| オプション | 意味 |
| --- | --- |
| `--settings PROFILE` | 設定ファイルを指定します。省略時は `RECALL_SETTINGS`、次いでパッケージと同じ階層の `profile.json` を使います。 |
| `--<NAME>` / `--Assistant` | 設定された持ち主の別名で絞ります。`--Assistant` は第8.1節の例で、固定名はありません。 |
| `--all-agents` | 呼出し元に許された持ち主をすべて対象にします。持ち主の別名と併用できません。 |
| `--user` / `--ai` | 人またはAIの発言に限定します。両方同時には指定できません。 |
| `--talk` / `--action` / `--book` | 発言、行動、資料の種別を指定します。検索の既定は発言と行動、通常の読取りは発言です。 |
| `--from TIME` / `--to TIME` | 両端を指定します。開始以上・終了未満の範囲を対象にします。 |
| `--at TIME` | 時刻を起点に原文を開きます。 |
| `--before N` / `--after N` | 起点の前後の件数は0〜20。末尾に `m` を付けると分数で0〜1,440。区切りの取得では `--before` が末尾の件数または分数を選びます。 |
| `--pair N` | 1〜10往復。起点の前後を読むか、区切りの末尾から選びます。行動は往復に数えません。`--before` または `--after` との併用は拒否します。 |
| `--hot [SHELF]` | 設定済みの合図による棚で検索対象を絞ります。棚名の省略時は `all`。 |
| `--limit N` | 検索の候補数は1〜6で、プロファイルの上限にも従います。読取りのページは1〜30件。区切りの取得は30件を使います。 |
| `--next` | 前に保存した読取りを続けます。第7章の期限と取得条件に従います。 |
| `--open N` | 最後に保存した候補の1〜6番を開きます。有効な候補番号が必要です。 |
| `--full` | 検索の候補も開いて原文を表示します。区切り取得では、ほかの範囲指定がなければ全範囲を選びます。 |
| `--compact` / `--session` | 最新の圧縮前または前の会話を読みます。CLIの既定は圧縮前の後半と、前の会話の選択範囲全体です。 |
| `--first-half` / `--second-half` / `--half` | 区切り取得の前半、後半、後半の別名です。半分の指定は一つだけ選びます。 |
| `--diag` / `--timeline` | 順位の診断情報、または日別の一致数を要求します。日別集計は検索の指定です。 |
| `--json` | 標準入力のUTF-8 JSON要求を一件実行し、標準出力にJSONを返します。検索や読取りの条件はJSONに入れます。 |
| `--mode manual` / `--mode auto` | 標準の時間枠は手動8秒、自動2秒。プロファイルで短くできます。自動では通常の候補・続きのメモを保存しません。 |
| `--intent event` / `--intent current` / `--all-time` | 通常または新しさを加味した検索です。`--all-time` は `event` に固定し、`current` と併用できません。 |
| `--session-id ID` | 対象を指定した会話IDに限定します。 |
| `--cc ARGS` | プロファイルの `legacy_cc` に設定したPythonとスクリプトへ残りの引数を渡します。未設定なら `feature_not_enabled`。 |
| `--registry FILE` / `--build` / `--serve` | 指定した登録で索引を作るか、ファイルIPCのサービスを起動します。`--build` と `--serve` はどちらか一方を指定します。 |
| `--lang ja` / `--lang en` | 表示言語を指定します。通常の要求では省略するとプロファイルの設定を使い、設定なしのヘルプは英語です。 |
| `-h` / `--version` | ヘルプまたは製品の版を表示します。オプションの表は両言語の `-h` と照合済みです。 |

`--help` もヘルプを表示する別名です。上表の固定37オプションに加え、別名の指定形式と第8.1節の例 `--Assistant` を、配布版3.3.0の日英 `-h` と照合しました。

### 8.3 APIとファイルIPC

Pythonでは `recallkit.api.Recall(settings).search(request)` と `.read(request)` を使います。ローカル実行とファイルIPCは同じ検索・読取りのサービス処理に進みます。

| 入力 | 検査と使用 |
| --- | --- |
| `version`, `op` | 版は整数3が既定。操作は `search` または `read`。未知フィールド、CLIのJSONでの重複キーと非有限数を拒否します。 |
| `owner`, `actors`, `who`, `kind` | APIの既定の持ち主はプロファイルが決めます。`who` の既定は `both`。空でない `actors` は `who=both` のときだけ使えます。検索の既定の種別は `text/action`、通常の読取りは `text`。原文参照を開く際は参照先の種別も照合します。 |
| `since`, `until`, `session` | 期間は両端が必要です。開始が終了より前で、日付だけならプロファイルの現地日付です。`session` は会話IDです。 |
| `query`, `limit`, `must`, `exclude`, `intent`, `timeline`, `semantic_mode`, `heat` | 検索語は1〜2,000字、必須語と除外語は文字列の一覧。`limit` はプロファイル上限まで。`intent` は `event/current`、`timeline` は真偽値、`semantic_mode` は `fallback/always`、`heat` は検索の棚です。 |
| `read_mode`, `ref`, `at`, `before`, `after`, `before_minutes`, `after_minutes`, `compact_n`, `latest_session` | 読取りのモードと制約は第6章のとおり。`anchor` は参照か日時の片方。分数は `anchor` のみ。`compact_n` は `compact` のみで、`latest_session` は区切り読取りのみです。 |
| `page_size`, `chars`, `cursor`, `mode`, `explain` | 1ページは1〜30件、字数は1,000字からプロファイル上限まで。カーソルは読取りの続きに限ります。`mode` は `manual/auto`、`explain` は真偽値です。 |

結果は `ok`、`status`、`error_code`、`retrieval_status`（`complete/partial/error`）、`rows`、`returned_records/total_records`、`has_more/cursor`、`server_id/generation`、`resolved_time/timezone`、`missing_sources` を含みます。検索候補には原文参照の `ref` が付きます。`needs_selection` は選択待ちです。`ok=true` でも `partial` は一部取得です。

ファイルIPCは要求と応答をJSONファイルで交換し、要求は16 KiB、応答は128 KiBまでです。サーバーはプロトコル版、期限、登録とポリシーの指紋、クライアントID、プロファイルと閲覧範囲を照合します。クライアントは応答の版・要求ID・サーバーIDを照合します。利用にはアクセス制御されたローカル環境が必要です。ファイルIPC自体は公開API用の認証を提供しません。

### 8.4 MF2の出力を読む

第8.1節の `data/A.jsonl` を取り込みます。次の設定を `mf2/` と `recallkit/` が並ぶ親フォルダーに `mf2.example.json` として保存します。

~~~json
{"version":"2.0.0","user":"User","timezone":"UTC","agents":[
  {"name":"Assistant","records":"records","intake":"intake","eol":"lf",
   "sources":[{"id":"example","format":"cc","path":"data","kinds":["text","meta"]}]}
]}
~~~

親フォルダーから初期化と取り込みを行います。MF2 第11.1節を済ませた場合は設定変更へ進みます。

~~~sh
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant --init-empty
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant
python -B -X utf8 mf2/mf2.py --config mf2.example.json --agent Assistant
~~~

初回は4行、2回目は0行追加されました。`records/2026-01-01.jsonl` を読むため、`registry.json` の次の3項目だけを変更します。

| 項目 | 変更前 | 変更後 |
|---|---|---|
| `source_registry[0].root` | `data` | `records` |
| `source_registry[0].format` | `claude_code` | `seven_field_daily` |
| `catalog_dir` | `derived` | `mf2-derived` |

同じ親フォルダーで第8.1節の3コマンドを順に実行します。索引に4行が入り、`orchid` の候補は1件でした。候補1の原文は入力の先頭の発言と一致しました。

### 8.5 ファイルIPCの設定

`registry.json` に `ipc_directory` を指定します。プロファイルの `endpoints` にある既存の接続口を `kind: "file_ipc"` に替え、同じ `directory` と `server_id`、`protocol: 3`、`registry_fingerprint` を指定します。`registry_fingerprint` は最終設定を `recallkit.registry.Registry` で読んだときの `digest` です。索引を作ってから `python -m recallkit --registry registry.json --serve` で受付を起動します。

## 9. 誰が何を読めるか(1 対 1 の形)

公開版の既定は **1 人の記憶に 1 つのプロファイル**。プロファイルは、読める持ち主と種別を決める。

- 「入口を使えるか」と「その入口から何を読めるか」は**別に決める。**入口の登録だけで、他の記憶を読む許可は付かない。
- 要求の持ち主と種別は、**サーバー側でもう一度照合**する。範囲外は `scope_denied` などで拒否する。
- 複数の記憶を置く場合も、読める範囲は 1 つずつ明示して足す(足さなければ読めない)。

### 9.1 設定の検査と復旧

記録元の登録は、保存場所、形式、接頭辞、持ち主と `source_id` を結びます。読取り側は `client_id`、`self_owner`、`search_scope`、`allowed_kinds` とポリシーを照合します。`self` は本人、`all` は許可されている集合です。記録元を持たない名前は索引の対象になりません。

明示的な共有登録ファイルを使う管理者向けに、`shared_config.py` に `publish_shared_config` と `restore_shared_config` があります。この保存形式は、公開対象外の利用者向け共有読取りオプションを有効にしません。保存処理は、現行版の指紋（`expected_revision`）、承認されたクライアント別の範囲（`approved_scopes`）と追加する記録元（`approved_sources`）を確認します。既存の記録元の差し替えは `migration_required` として拒否します。

設定案は一時ファイルで登録とプロファイルを検査し、排他中に版を再確認してから置き換えます。確定の記録に失敗した場合は元の登録と確定記録を戻します。復元にも失敗した場合は `publish_state_uncertain` を返します。復旧は現行の登録が消失か破損し、控えの指紋が最後に確定した版と一致するときに限ります。現行の登録を読める場合や確定版を特定できない場合は拒否します。

## 10. 終了値とエラー

| 終了値 | 意味 | 確かめること |
|---|---|---|
| 0 | 完全取得、または条件に合う記録が 0 件 | 件数・持ち主・続き。0 件なら条件(言葉・日付)を変える |
| 2 | 設定・要求・権限・選択の誤り | `error_code`・設定 |
| 3 | 取得・索引・IPC・期限の誤り | 索引の準備と鮮度・応答 |
| 4 | 一部取得 | 取得済みの本文と、どこまで読めたか。`stale_index` なら取り込みと索引の反映後にもう一度 |

主な `error_code`: `invalid_request`(形式)・`invalid_time`(期間の逆転)・`invalid_owner`・`scope_denied`・`kind_mismatch`・`config_error`・`config_mismatch`(設定の指紋の不一致)・`timeout`・`cursor_capacity`・`stale_index`。
サーバーの再起動・設定変更・期限切れで続きが使えなくなった時は、同じ入口で元の条件から新しく読む。

### 10.1 表示番号

R番号は表示用。終了値、JSON、検索対象、原文、候補の順位や参照は従来どおり。成功時は番号を付けない。0件でも警告があれば全件確認済みとは扱わない。R304は候補選択の案内。R305は記録元がない場合。番号は再利用しない。

例　「全9件のうち3件」は前後を含む9件から指定の1往復を抽出した場合にも出る。差の6件を欠落数と解釈しない。R101 は索引などの更新状態を示し、指定した期間への影響は確定しない。R102 は会話復帰時に取り込み待ちを検出した場合。--next は継続位置がある時の案内に従う。未読の検索候補には --open を使う。

詳細は番号と内部コード、処理段階、記録元IDで確認する。原文中の番号を診断扱いしない。同じ原因は対象3件までと残数を表示する。OSの理由・パス・欠落件数が返らなければ推測しない。R202 だけでライブラリーの破損は判定できない。R999 の unknown は理由未通知、unread_refs は表示用の識別子。

| 番号 | 内部コード | 状況と次の操作 |
|---|---|---|
| R101 | `stale_index` | 索引更新待ち。今回の範囲への影響は不明。更新後に再確認 |
| R102 | `not_imported` | 会話の取り込み待ち。取り込み後に再確認 |
| R103 | `unread_refs` | 候補を開く途中で時間切れ。案内があれば保存から10分以内に同じ入口で --open 番号。なければ元の条件で再取得 |
| R201 | `source_unreadable` | 記録元の読み取り失敗。ファイルの有無と権限を確認 |
| R202 | `source_changed` | 記録元の照合失敗。原文の変更や欠落を確認。index の場合は該当する記録元の追記を保留 |
| R203 | `index_failed` | 索引処理に失敗。索引の診断を確認 |
| R203 | `index_not_ready` | 索引の準備中または未作成。構築状況を確認 |
| R203 | `index_model_mismatch` | 索引とモデルが不一致。使用モデルを確認 |
| R203 | `migration_required` | 移行が必要。管理者に版の確認を依頼 |
| R203 | `invalid_source` | 記録元が無効。登録を確認 |
| R203 | `semantic_index_unavailable` | 意味検索の索引を利用できません。索引の状態を確認 |
| R203 | `encoder_unavailable` | 変換モデルを利用できません。稼働状態を確認 |
| R204 | `boundary_unavailable` | 会話の区切りを特定できません。日時を指定して確認 |
| R301 | `invalid_request` | 要求形式を確認 |
| R301 | `invalid_time` | 日時と範囲の順序を確認 |
| R301 | `time_requires_date` | 時刻に日付を追加 |
| R301 | `invalid_timestamp` | 日時の形式を確認 |
| R302 | `invalid_owner` | 記録の持ち主の指定を確認 |
| R302 | `kind_mismatch` | 記録の種類と対象を確認 |
| R302 | `scope_denied` | 参照範囲の権限を確認 |
| R303 | `config_error` | 設定ファイルを確認 |
| R303 | `config_mismatch` | 設定が不一致。接続先と設定の版を確認 |
| R303 | `feature_not_enabled` | 機能が無効。利用設定を確認 |
| R303 | `semantic_disabled` | 意味検索が無効。検索設定を確認 |
| R304 | `needs_selection` | 候補を番号で選択 |
| R305 | `no_records` | 対象の記録元がありません。持ち主と登録を確認 |
| R401 | `invalid_cursor` | 続きの指定が無効。元の条件で再取得 |
| R401 | `cursor_expired` | 続きの期限切れ。元の条件で再取得 |
| R401 | `source_generation_expired` | 参照した索引の世代が失効。元の条件で再取得 |
| R401 | `daemon_restarted` | 常駐が再起動。元の条件で再取得 |
| R402 | `cursor_capacity` | 継続枠が満杯。時間をおいて再取得 |
| R402 | `queue_full` | 受付が混雑。時間をおいて再取得 |
| R402 | `already_running` | 既に実行中。稼働状況を確認 |
| R403 | `timeout` | 時間切れ。表示済みの分は有効。全件取得は未確認。範囲を絞って再取得 |
| R404 | `response_too_large` | 応答が大きすぎます。範囲を絞って再取得 |
| R404 | `response_id_mismatch` | 応答IDが不一致。接続先を確認 |
| R303 | `stale_revision` | 共有設定の版が不一致。最新の設定を再確認 |
| R303 | `publish_state_uncertain` | 共有設定の反映状態が未確定。再操作前に管理者が確認 |
| R404 | `diagnostic_delivery_failed` | 診断の配送失敗。診断の受付を確認 |
| R999 | `unknown` | 未分類。処理段階と内部コードを確認 |

追記 2026-12-18

### 10.2 今の運用で出ているエラー

2026-12-17〜2026-12-23に、開発元の運用環境で保存済みだった記録を集計しました。この仕様書が対象とする汎用版の試験結果とは集計の対象が異なります。

| 記録された要求 | 完全 | 一部取得 | 失敗 | 候補選択 | 0件 |
|---|---|---|---|---|---|
| 344 | 234 | 56 | 34 | 14 | 6 |

| 表示番号 | 件数 | 表示された状況と原因の確認 |
|---|---|---|
| R101 | 54 | 索引の更新待ち。更新が待ちになった原因は未特定。 |
| R204 | 19 | 会話の区切りが特定できなかった。原因は未特定。 |
| R403 | 16 | 時間切れ。どの処理で時間を使ったかは未特定。 |
| R304 | 14 | 候補を選ぶよう求める案内。エラーではありません。 |
| R303 | 1 | 設定に関する表示。どの設定が原因かは未特定。 |

番号別の件数は要求数の合計ではありません。保存されていない要求や表示の件数は不明です。

直す予定です。時間をかけて直します。

## 11. 公開版に入れない物

- 特定のシステムに固有の入口(タグ・MCP・タブ別の本人入口)
- 他人の記憶を共有先から読む `--shared` は公開版から外します。第9章の所有者と閲覧範囲の照合は維持します。
- 個人の呼び名、運用中の記録、環境固有の設定。第8章の例には個別の補正や言い回しを含めません。
- 診断の画面
- メモリーレイヤー(別の部品。別の仕様書で扱う)

## 12. 確認結果

- Python 3.13.2で、日英の `-h` とオプション表を照合しました。第8.1節は索引4行・候補1件・原文一致で、3コマンドの終了値は0。第8.4節はMF2の出力から4行を索引に登録し、原文を照合しました。第8.5節のローカルIPCは検索1件と原文取得1件を確認しました。
- まっさらなPCへの導入、Linux/macOS、モデルの初回取得、管理用の保存・復旧の通し検収は未確認です。第10.2節は運用環境の別集計です。

---

作者: Aru・Shal・Lena・Fio
