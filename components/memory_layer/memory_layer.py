# -*- coding: utf-8 -*-
"""Render a short Recall candidate list for an explicitly configured trigger."""
import importlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTINGS = HERE / "memory_layer.json"
HEAD = "‼ 答える前に、下記の候補の日付と内容を示し、どの候補か聞け。‼"


class SettingsError(ValueError):
    pass


def load_settings(path=None):
    """合図の言葉と長さの設定を読む。読めない・形が違う時は SettingsError(黙って既定に落とさない)。"""
    path = Path(path or SETTINGS)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise SettingsError("%s: %s" % (type(e).__name__, e))
    if not isinstance(raw, dict):
        raise SettingsError("設定の形が違います")
    inc, exc = raw.get("include"), raw.get("exclude", [])
    if not (raw.get("version") == 1 and isinstance(inc, list) and inc
            and all(isinstance(w, str) and w for w in inc) and isinstance(exc, list) and all(isinstance(w, str) and w for w in exc)):
        raise SettingsError("include と exclude の形が違います")
    limit, budget = raw.get("limit", 6), raw.get("budget", 300)
    if type(limit) is not int or not 1 <= limit <= 6 or type(budget) is not int or budget < 80:
        raise SettingsError("limit は 1〜6・budget は 80 以上の整数です")
    search_ms = raw.get("search_ms", 4000)
    if type(search_ms) is not int or not 1 <= search_ms <= 8000:
        raise SettingsError("search_ms は 1〜8000 の整数です")
    return {"include": [w for w in inc if w not in exc], "limit": limit, "budget": budget, "search_ms": search_ms}


def triggered(prompt, settings):
    return any(w in prompt for w in settings["include"])


def trigger_query(prompt):
    """CLIの検索語を返す。合図のない発言では候補を注入しない。"""
    settings = load_settings()
    if not triggered(prompt, settings):
        return None
    query = prompt
    for word in settings["include"]:
        query = query.replace(word, "")
    return query.strip(" 、。？?") or prompt


def is_subagent(event):
    """本当のサブエージェントか。Claude Code は agent_id が在る時だけ。agent_type だけの本人の会話は止めない。"""
    return bool(isinstance(event, dict) and event.get("agent_id"))


def excerpt(text, query="", width=80):
    """問いの言葉の周りを、元の文のまま切り出す(要約しない・モデルを呼ばない)。"""
    text = str(text).replace("\n", " ")
    width = max(0, int(width))
    if len(text) <= width:
        return text
    words = re.findall(r"[A-Za-z0-9]+(?:[.][A-Za-z0-9]+)*|[ァ-ヶー]{2,}|[一-龥々]{2,}", str(query))
    words = list(dict.fromkeys(w.casefold() for w in words if w not in ("どうして", "なんで", "何個", "誰が")))
    folded = text.casefold()
    hits = []
    for word in words:
        pos = 0
        for _ in range(128):
            pos = folded.find(word, pos)
            if pos < 0:
                break
            hits.append((pos, word))
            pos += len(word)
    if not hits:
        return text[:width]
    starts = {max(0, min(len(text) - width, p - width // 4)) for p, _ in hits}

    def weight(start):
        present = {word for pos, word in hits if start <= pos and pos + len(word) <= start + width}
        return (sum(min(len(w), 8) for w in present), len(present), -start)
    start = max(starts, key=weight)
    return text[start:start + width]


def show(rows, status="", query="", tz=None, budget=300, open_hint="recall --open N --full"):
    """順位順の rows(ts・actor・snippet)を、全体 budget 字の行にする。番号は rows の並びの 1 から。"""
    if not rows:
        return ("記憶: " + (status or "該当なし"))[:budget].splitlines()
    tz = tz or timezone(timedelta(hours=9))
    head = HEAD
    if "失敗" in status or "一部取得" in status:
        head += "\n" + status[:30]
    prefixes = []
    for i, row in enumerate(rows, 1):
        try:
            at = datetime.fromisoformat(str(row.get("ts")).replace("Z", "+00:00")).astimezone(tz).strftime("%m/%d %H:%M")
        except ValueError:
            at = "--/-- --:--"
        prefixes.append("%d. %s %s: " % (i, at, row.get("actor") or ""))
    texts = [str(r.get("snippet") or "") for r in rows]
    count = min(4, len(rows))
    while count:
        foot = "表示%d/%d 原文: %s" % (count, len(rows), open_hint)
        allowance = budget - (len(head) + len(foot) + count + 1 + sum(len(p) for p in prefixes[:count]))
        if allowance >= sum(min(20, len(t)) for t in texts[:count]):
            break
        count -= 1
    if not count:
        return (head + "\n表示0/%d 原文: %s" % (len(rows), open_hint))[:budget].splitlines()
    widths = [min(20, len(t)) for t in texts[:count]]
    extra = allowance - sum(widths)
    for i in range(min(2, count)):
        add = min(extra, max(0, min(60, len(texts[i])) - widths[i]))
        widths[i] += add
        extra -= add
    lines = [head] + [p + excerpt(t, query, w) for p, t, w in zip(prefixes, texts, widths)] + [foot]
    result = "\n".join(lines)
    return result[:budget].splitlines()


def _recallkit(profile_path):
    """profile が在るライブラリー(…\\<library>\\library\\profiles\\<名>.json)の recallkit だけを使う。別の版がもう読まれていたら断る。"""
    code = Path(profile_path).resolve().parents[2]
    for name, module in tuple(sys.modules.items()):
        if name == "recallkit" or name.startswith("recallkit."):
            origin = getattr(module, "__file__", None)
            if not origin or not Path(origin).resolve().is_relative_to(code):
                raise ValueError("recallkit_version_mixed")
    if str(code) not in sys.path:
        sys.path.append(str(code))   # append(頭に足すと、同じ名前の別の部品を差し替えてしまう)
    parts = {}
    for name in ("api", "cli"):
        module = importlib.import_module("recallkit." + name)
        if not Path(module.__file__).resolve().is_relative_to(code):
            raise ValueError("recallkit_version_mixed")
        parts[name] = module
    return parts


def expire(profile_path):
    """前の候補の開き先だけを空にする(Recall につなげなかった時・設定が読めなかった時)。続きの位置(cursor・session_full)と時刻は触らない。
    recallkit を使わずに、その人の覚え書き(profile の隣の recall_last_<profile_id>.json)を直に読む。覚え書きが無ければ何もしない。"""
    try:
        profile = Path(profile_path)
        pid = json.loads(profile.read_text(encoding="utf-8-sig")).get("profile_id")
        if not (isinstance(pid, str) and pid):
            return False
        path = profile.with_name("recall_last_" + pid + ".json")
        memo = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(memo, dict) or not memo.get("refs"):
            return False
        memo["refs"] = []
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except (OSError, ValueError, AttributeError):
        return False


def render(prompt, profile_path, settings=None):
    """Recall に 1 回問い、出す行の list を返す。失敗も一行で返す(会話は止めない・憶測で埋めない)。
    出した候補の開き先を、その人の覚え書き(--open N が読む物)に入れる。失敗・0 件の時は開き先を空にする。"""
    settings = settings or load_settings()
    try:
        parts = _recallkit(profile_path)
        with parts["api"].Recall(profile_path) as memory:
            # Use the existing manual allowance with a per-call cap; ordinary auto/manual calls are unchanged.
            result = memory.search(dict(query=prompt[:2000], owner="all", mode="manual", limit=settings["limit"]),
                                   timeout_ms=settings.get("search_ms", 4000))
            profile, tz = memory.profile, memory.profile.tz
    except Exception as error:
        expire(profile_path)   # 今回は候補を出せていない= 前の候補を今回の候補として開かせない
        return ["記憶: 検索失敗 R999 (Recall接続・" + type(error).__name__ + ")"]
    if not isinstance(result, dict) or result.get("ok") is not True:
        code = result.get("error_code", "unknown") if isinstance(result, dict) else "invalid_response"
        parts["cli"].save_memo(profile, refs=[])
        if code == "time_requires_date":
            return []   # 「夜」だけ等。日付の無い時刻の言葉は手で引く(今までどおり何も出さない)
        return show([], status=parts["cli"].rcodes.short(result if isinstance(result,dict) else {"ok":False,"error_code":"invalid_response"}), budget=settings["budget"])
    rows = list(result.get("rows") or [])
    ranked = sorted(enumerate(rows), key=lambda x: (x[1].get("rank") is None, x[1].get("rank") if x[1].get("rank") is not None else x[0], x[0]))
    ordered = [r for _, r in ranked][:settings["limit"]]
    usable = [r for r in ordered if isinstance(r.get("ref"), dict) and isinstance(r.get("owner"), str) and r["owner"]]
    if len(usable) != len(ordered):
        parts["cli"].save_memo(profile, refs=[])
        return show([], status="検索失敗 R999 開き先の無い候補", budget=settings["budget"])
    parts["cli"].save_memo(profile, refs=[dict(ref=r["ref"], owner=r["owner"]) for r in ordered])
    status = parts["cli"].rcodes.short(result, limit=15 if ordered else 30) if result.get("retrieval_status") == "partial" else ""
    if not ordered:
        status = status or "検索語句に該当なし"
    return show(ordered, status=status, query=prompt, tz=tz, budget=settings["budget"])


def layer(event, profile_path, off_flag=None, settings_path=None):
    """フックの入口。event= フックに届いた dict。サブ・OFF・合図なしは空。設定が読めない時は一行で知らせる。"""
    if is_subagent(event):
        return []
    if off_flag and os.path.exists(off_flag):
        return []
    prompt = str((event or {}).get("prompt") or (event or {}).get("user_prompt") or "")
    if not prompt.strip():
        return []
    try:
        settings = load_settings(settings_path)
    except SettingsError:
        expire(profile_path)
        return ["記憶: 合図の設定が読めません (memory_layer.json)"]
    if not triggered(prompt, settings):
        return []
    return render(prompt, profile_path, settings)


def render_result(value, query="", settings=None, open_hint="recall --open N --full"):
    """Host adapters supply a scoped query result; all hosts share the formatter."""
    settings = settings or load_settings()
    from recallkit import rcodes
    budget = settings["budget"]
    if not isinstance(value, dict) or type(value.get("ok")) is not bool:
        return show([], status="検索失敗 R999 invalid_response", budget=budget)
    if not value["ok"]:
        return show([], status=rcodes.short(value), budget=budget)
    rows = value.get("rows")
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        return show([], status="検索失敗 R999 invalid_rows", budget=budget)
    ranked = sorted(enumerate(rows), key=lambda x: (
        x[1].get("rank") is None,
        x[1].get("rank") if isinstance(x[1].get("rank"), (int, float)) else x[0], x[0]))
    ordered = [dict(r, snippet=r.get("snippet") if r.get("snippet") is not None else r.get("text", ""))
               for _, r in ranked[:settings["limit"]]]
    status = rcodes.short(value, limit=15 if ordered else 30) if value.get("retrieval_status") == "partial" else ""
    if not ordered:
        status = status or "検索語句に該当なし"
    return show(ordered, status=status, query=query, budget=budget, open_hint=open_hint)
