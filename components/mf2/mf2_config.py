# -*- coding: utf-8 -*-
"""MF 2.0 設定の紙を読んで確かめる(設計図 MF-V2.0 v6 の 8 章)。

★一人の誤りで全員を止めない(利用者 2026-11-03 11:57〜12:06・検証 12:00・12:01)。
- 入口は mf2.json(全員で一つの値)。agents_dir があれば、人の行は agents_dir の中の <name>.json に一人一枚。
  無ければ今まで通り mf2.json の agents を読む。
- 人の紙が壊れた・誤った時だけ、その人の前回正しく読めた控え(mf2_last_good\\<name>.json)で動き、warning を付ける。
  控えが無ければ、その人だけ外す(excluded)。enabled: false と紙の削除は控えで覆さない。
- 控えを使った後の全員の実効の置き場で、name の重なりと、records・intake の置き場の重なり(同じ・親子)を確かめ、
  当たった人は全員外す(控えで復活させない)。
- mf2.json が読めない時は全員で一つの値の控え(_mf2_common.json)で動く。控えも無い時だけ ConfigError。
"""
import copy
import json
import os

VERSION = "2.0.0"
FORMATS = ("cc", "claudeai", "codex", "jsonl7")
# 区切りの種類(5 章)= cc は meta、他は event。claudeai は区切りが無い
BOUNDARY_KIND = {"cc": "meta", "codex": "event", "jsonl7": "event"}
LAST_GOOD = "mf2_last_good"
COMMON = "_mf2_common.json"


class ConfigError(ValueError):
    pass


def _norm(p):
    return os.path.normcase(os.path.abspath(p))


def _inside(a, b):
    """a が b と同じか、b の中か。"""
    a, b = _norm(a), _norm(b)
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def _overlap(a, b):
    return _inside(a, b) or _inside(b, a)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_if_changed(path, value):
    """控えは中身が変わった時だけ一時の紙に書いて置き換える。書けなくても止めない(呼ぶ側が warning にする)。"""
    text = json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True)
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return
    except (OSError, ValueError):
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _check_common(raw):
    if not isinstance(raw, dict):
        raise ConfigError("mf2.json の形が違います")
    cfg = {k: v for k, v in raw.items() if k != "agents"}
    if cfg.get("version") != VERSION:
        raise ConfigError("version が 2.0.0 ではありません")
    cfg.setdefault("timezone", "UTC")
    cfg.setdefault("user", "User")
    redacted_paths = cfg.setdefault("redacted_paths", [])
    if not isinstance(redacted_paths, list) or any(
            not isinstance(path, str) or not path.strip() or path == "." for path in redacted_paths):
        raise ConfigError("redacted_paths must be a list of nonempty paths")
    cfg.setdefault("max_parallel", 4)
    cfg.setdefault("max_read_mb", 64)
    if not (isinstance(cfg["max_parallel"], int) and cfg["max_parallel"] >= 1):
        raise ConfigError("max_parallel は 1 以上の整数")
    if not (isinstance(cfg["max_read_mb"], (int, float)) and cfg["max_read_mb"] > 0):
        raise ConfigError("max_read_mb は 0 より大きい数")
    if "agents_dir" in cfg and not (isinstance(cfg["agents_dir"], str) and cfg["agents_dir"]):
        raise ConfigError("agents_dir が空です")
    return cfg


def _str(v):
    return isinstance(v, str) and v != ""


def _stop_mark(raw):
    """明示の停止を、ほかの欄の検査より先に見る(検証 12:13 の 2)。
    'stop'= enabled が false / 'unclear'= enabled が true でも false でもない(止める気かもしれないので控えも使わない) / None"""
    if isinstance(raw, dict) and "enabled" in raw:
        v = raw["enabled"]
        if v is False:
            return "stop"
        if v is not True:
            return "unclear"
    return None


def _check_agent(raw, user):
    """人の一行を確かめた写しを返す。誤りは ConfigError(その人だけの訳)。型も先に確かめる(検証 12:13 の 1)。"""
    if not isinstance(raw, dict):
        raise ConfigError("人の行の形が違います")
    a = copy.deepcopy(raw)
    a.pop("_config", None)
    name = a.get("name")
    if not _str(name):
        raise ConfigError("name が空か文字でありません")
    for key in ("records", "intake"):
        if not _str(a.get(key)):
            raise ConfigError("%s: %s が無いか文字でありません" % (name, key))
    # 新しく作る紙・空の紙の行の終わり(既存の紙は末尾に合わせる・書き換えない)。省けば今までどおり crlf(利用者 2026-11-03 10:59)
    if a.setdefault("eol", "crlf") not in ("lf", "crlf"):
        raise ConfigError("%s: eol は lf か crlf だけです: %r" % (name, a["eol"]))
    if type(a.setdefault("enabled", True)) is not bool:
        raise ConfigError("%s: enabled は true か false だけです" % name)
    srcs = a.get("sources")
    if not isinstance(srcs, list) or not srcs:
        raise ConfigError("%s: sources が空です" % name)
    ids = set()
    for s in srcs:
        if not isinstance(s, dict):
            raise ConfigError("%s: source の形が違います" % name)
        sid, fmt = s.get("id"), s.get("format")
        if not _str(sid) or sid in ids or "|" in sid:
            raise ConfigError("%s: source の id が空か文字でないか重なっています: %r" % (name, sid))
        ids.add(sid)
        if fmt not in FORMATS:
            raise ConfigError("%s/%s: 知らない format %r" % (name, sid, fmt))
        if not _str(s.get("path")):
            raise ConfigError("%s/%s: path が無いか文字でありません" % (name, sid))
        if "user" in s and not _str(s["user"]):
            raise ConfigError("%s/%s: user が文字でありません" % (name, sid))
        if type(s.setdefault("depth", 1)) is not int or s["depth"] < 1:
            raise ConfigError("%s/%s: depth は 1 以上の整数" % (name, sid))
        for key in ("skip_names", "skip_dirs", "codex_sources"):
            if key in s and not (isinstance(s[key], list) and all(_str(x) for x in s[key])):
                raise ConfigError("%s/%s: %s は文字の並びだけです" % (name, sid, key))
        for other in (a["records"], a["intake"]):
            if _overlap(s["path"], other):
                raise ConfigError("%s/%s: 生ログと記録(または intake)が同じ置き場か中に入っています" % (name, sid))
        s.setdefault("depth", 1)
        s.setdefault("user", user)
        need = BOUNDARY_KIND.get(fmt)
        kinds = s.get("kinds")
        if not isinstance(kinds, list) or not kinds or not all(_str(k) for k in kinds):
            raise ConfigError("%s/%s: kinds が空か文字でありません" % (name, sid))
        if need and need not in kinds:
            raise ConfigError("%s/%s: 区切りの種類 %s が kinds にありません(外すと --compact と --session が止まる)" % (name, sid, need))
    if _overlap(a["records"], a["intake"]):
        raise ConfigError("%s: records と intake が同じ置き場か中に入っています" % name)
    return a


def load(path):
    base = os.path.dirname(os.path.abspath(path))
    lg_dir = os.path.join(base, LAST_GOOD)
    common_info = {"source": "file", "warning": None}
    try:
        raw = _read(path)
        common = _check_common(raw)
    except Exception as e:   # 全員で一つの値の紙が壊れた・誤った時は、前回正しく読めた値で続ける
        try:
            raw = _read(os.path.join(lg_dir, COMMON))
            common = _check_common(raw)
        except Exception:
            raise ConfigError("mf2.json が読めず、全員で一つの値の控えもありません: %s" % e)
        common_info = {"source": "last_good", "warning": "mf2.json が読めないので、前回の全員で一つの値で動いています: %s" % e}
    user = common["user"]

    # 人の紙を集める(label= 控えの名前・知らせに使う所)。
    # ★人の紙の置き場そのものが読めない時は、誰の紙が消されたか分からないので止める(消した紙を控えで復活させないための制限)
    entries = []   # (stem, label, 確かめた行 か None, 誤りの訳, 停止の印)
    def one(stem, label, rawp, need_stem):
        stop = _stop_mark(rawp)
        if stop and (not need_stem or (isinstance(rawp, dict) and rawp.get("name") == stem)):
            return (stem, label, None, None, stop)   # 明示の停止は、ほかの欄の誤りより先に見る(検証 12:13 の 2)
        try:
            a = _check_agent(rawp, user)
            if need_stem and a["name"] != stem:
                raise ConfigError("紙の名前 %s と name %s が違います" % (label, a["name"]))
            return (stem, label, a, None, None)
        except Exception as e:   # その人の所で起きた誤りは、型の誤りも含めてその人だけ(検証 12:13 の 1)
            return (stem, label, None, "%s: %s" % (type(e).__name__, e) if not isinstance(e, ConfigError) else str(e), None)

    if "agents_dir" in common:
        d = os.path.join(base, common["agents_dir"])
        try:
            names = sorted(n for n in os.listdir(d) if n.endswith(".json"))
        except OSError as e:
            raise ConfigError("人の紙の置き場が読めません: %s" % e)
        for n in names:
            try:
                rawp = _read(os.path.join(d, n))
            except (OSError, ValueError) as e:
                entries.append((n[:-5], n, None, str(e), None))
                continue
            entries.append(one(n[:-5], n, rawp, True))
    else:
        agents = raw.get("agents") if isinstance(raw, dict) else None
        if not isinstance(agents, list) or not agents:
            raise ConfigError("agents が空です")
        for i, r in enumerate(agents):
            stem = r.get("name") if isinstance(r, dict) and _str(r.get("name")) else None
            entries.append(one(stem, "mf2.json の agents[%d]" % i, r, False))

    used, excluded = [], []
    for stem, label, a, err, stop in entries:
        if stop:   # 本人の停止(と、止める気かもしれない値)は控えで覆さない
            excluded.append({"name": stem, "file": label, "kind": "disabled" if stop == "stop" else "invalid",
                             "reason": "enabled が false(本人の停止)" if stop == "stop"
                             else "enabled が true でも false でもない(止める気かもしれないので控えも使わない)"})
            continue
        if a is not None:
            a["_config"] = {"source": "file", "warning": None}
            used.append(a)
            continue
        good = None
        if stem:
            try:
                good = _check_agent(_read(os.path.join(lg_dir, stem + ".json")), user)
                if good["name"] != stem or good["enabled"] is False:
                    good = None
            except Exception:
                good = None
        if good is None:
            excluded.append({"name": stem, "file": label, "kind": "no_last_good" if stem else "invalid",
                             "reason": err + "(前回正しく読めた控えが無いので止めた)"})
            continue
        good["_config"] = {"source": "last_good",
                           "warning": "%s の紙が誤っているので、前回正しく読めた設定で動いています(変更は効いていません): %s" % (stem, err)}
        used.append(good)

    # 実効の設定で、name の重なりと書く置き場の重なりを確かめる。当たった人は全員外す(控えで復活させない)
    bad = {}
    seen = {}
    for i, a in enumerate(used):
        seen.setdefault(a["name"], []).append(i)
    for n, idx in seen.items():
        if len(idx) > 1:
            for i in idx:
                bad[i] = ("duplicate", "name %s が二つ以上あります" % n)
    for i, a in enumerate(used):
        for j, b in enumerate(used):
            if j <= i or a["name"] == b["name"]:
                continue
            mine = (a["records"], a["intake"])
            theirs = (b["records"], b["intake"])
            hit = any(_overlap(p, q) for p in mine for q in theirs)
            hit = hit or any(_overlap(s["path"], q) for s in a["sources"] for q in theirs)
            hit = hit or any(_overlap(s["path"], p) for s in b["sources"] for p in mine)
            if hit:
                why = "%s と %s の置き場が重なっています" % (a["name"], b["name"])
                bad.setdefault(i, ("conflict", why))
                bad.setdefault(j, ("conflict", why))
    agents = []
    for i, a in enumerate(used):
        if i in bad:
            kind, why = bad[i]
            excluded.append({"name": a["name"], "file": a["_config"]["source"], "kind": kind, "reason": why})
        else:
            agents.append(a)

    # 控えを置く(正しく読めて使う人の紙と、全員で一つの値)。書けなくても止めない
    notes = []
    # 全員で一つの値の控えは、人の紙を分けた形(agents_dir)の時だけ置く(mf2.json に人の行がある形では控えにしない)
    if common_info["source"] == "file" and "agents_dir" in common:
        try:
            _write_if_changed(os.path.join(lg_dir, COMMON), common)
        except OSError as e:
            notes.append("全員で一つの値の控えを書けません: %s" % e)
    for a in agents:
        if a["_config"]["source"] == "file" and "agents_dir" in common:
            try:
                _write_if_changed(os.path.join(lg_dir, a["name"] + ".json"),
                                  {k: v for k, v in a.items() if k != "_config"})
            except OSError as e:
                notes.append("%s の控えを書けません: %s" % (a["name"], e))
    if notes:
        common_info["warning"] = "・".join(([common_info["warning"]] if common_info["warning"] else []) + notes)

    cfg = dict(common)
    cfg["agents"] = agents
    cfg["excluded"] = excluded
    cfg["common"] = common_info
    return cfg
