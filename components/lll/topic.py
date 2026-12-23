# -*- coding: utf-8 -*-
"""Record explicit topics and session boundaries in local files."""
import datetime, json, os, sys
try:
    sys.stdout.reconfigure(encoding="utf-8")   # 別の窓(cp932)で ✔ が落ちない(壊し役 致命 1)
except Exception:
    pass
if __package__:
    from . import lll_conf
else:
    import lll_conf

HOME = None   # --home で渡された家(試験用)。無ければ lll.json の家



def _paths(owner):
    P = lll_conf.owner_paths(owner)
    if P and HOME:
        P = {n: os.path.join(HOME, rel) for n, rel in lll_conf.FILES.items()}
    return P


def _now():
    return datetime.datetime.now()


def _last(p):
    try:
        last = None
        with open(p, encoding="utf-8") as f:
            for ln in f:
                if ln.strip():
                    last = ln.strip()
        return json.loads(last) if last else None
    except Exception:
        return None


def add(owner, topic, extra=None):
    P = _paths(owner)
    rec = {"ts": _now().strftime("%Y-%m-%dT%H:%M:%S"), "topic": topic.strip()[:lll_conf.limits()["topic"]]}
    prev = _last(P["topics"])
    same = bool(prev) and prev.get("topic") == rec["topic"]
    same = same and rec["topic"] != lll_conf.boundary()["words"].get("compact")
    # 2026-12-11 会話が別なら区切りは同じ言葉でも刻む(同じ分は表示の一行が重なるので書かない)
    sid = (extra or {}).get("session_id")
    if same and sid and sid != prev.get("session_id") and rec["ts"][:16] != str(prev.get("ts", ""))[:16]:
        same = False
    if same:
        rec["skipped"] = True
        return rec
    if extra:
        rec.update(extra)
    os.makedirs(os.path.dirname(P["topics"]), exist_ok=True)
    with open(P["topics"], "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def done(owner, word):
    P = _paths(owner)
    rec = {"ts": _now().strftime("%Y-%m-%dT%H:%M:%S"), "match": word.strip()[:lll_conf.limits()["topic"]]}
    os.makedirs(os.path.dirname(P["done"]), exist_ok=True)
    with open(P["done"], "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def tidy(owner):
    """区切りに灰・gray_hours より古い区切りは灰を外して完了の紙へ・keep_latest>=1 なら古い区切りを topics_done へ移す。"""
    P, B = _paths(owner), lll_conf.boundary()
    words = set(B["words"].values())
    with open(P["topics"], encoding="utf-8") as stream:
        lines = stream.read().splitlines()
    rows = []
    for i, ln in enumerate(lines):
        try:
            o = json.loads(ln)
        except Exception:
            continue
        if o.get("topic") in words:
            rows.append((i, ln, o))
    prio = {}
    if os.path.exists(P["prio"]):
        # 在るのに読めない時(別の立ち上がりと同時に書いている間など)は書かない。空で書き戻すと色が全部消える(2026-10-20 14:38)
        with open(P["prio"], encoding="utf-8") as f:
            prio = json.load(f)
    cut = _now() - datetime.timedelta(hours=B["gray_hours"])
    old = []
    disp = lambda o: datetime.datetime.fromisoformat(o["ts"][:19]).strftime("%y/%m/%d %H:%M") + " " + o["topic"]
    for _i, _ln, o in rows:
        t = datetime.datetime.fromisoformat(o["ts"][:19])
        if t >= cut:
            prio[disp(o)] = "gray"
        elif prio.pop(disp(o), None) is not None:
            old.append(disp(o))
    keep = B.get("keep_latest", 0)
    drop = rows[:-keep] if keep and len(rows) > keep else []
    if drop:
        idx = {i for i, _l, _o in drop}
        with open(P["done"], "a", encoding="utf-8") as f:
            for _i, ln, o in drop:
                f.write(json.dumps({"ts": _now().strftime("%Y-%m-%dT%H:%M:%S"), "katazuke": ln}, ensure_ascii=False) + "\n")
                prio.pop(disp(o), None)
        tmp = P["topics"] + ".tmp_topic"
        with open(tmp, "w", encoding="utf-8", newline="\n") as stream:
            stream.write("\n".join(l for i, l in enumerate(lines) if i not in idx) + "\n")
        os.replace(tmp, P["topics"])
    tmp = P["prio"] + ".tmp_topic"
    with open(tmp, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(prio, ensure_ascii=False, indent=1))
    os.replace(tmp, P["prio"])
    if old:
        with open(P["done"], "a", encoding="utf-8") as f:
            for k in old:
                f.write(json.dumps({"ts": _now().strftime("%Y-%m-%dT%H:%M:%S"), "match": k}, ensure_ascii=False) + "\n")


def _log(owner, err):
    try:
        P = _paths(owner)
        with open(P["log"], "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": _now().isoformat(timespec="seconds"), "owner": owner, "error": str(err)[:200]}, ensure_ascii=False) + "\n")
    except Exception:
        pass


def session(owner, source, cwd="", sid=""):
    B = lll_conf.boundary()
    mark = B["words"].get(source or "", "")
    c = (cwd or "").replace("/", "\\").rstrip("\\").lower()
    if not mark or any(c.endswith(s.lower()) for s in B["skip_cwd_suffix"]):
        return None
    rec = None
    try:
        rec = add(owner, mark, {"source": source, "session_id": sid} if sid else {"source": source})
    except Exception as e:
        _log(owner, e)
    try:
        tidy(owner)
    except Exception as e:
        _log(owner, e)
    return rec


def sync_saved(owner, boundaries):
    """保存済みの境目を元の時刻で反映する。HOME は既存の試験用切替。

    boundaries: {source: startup/compact, ts: TZ付きISO文字列,
                 session_id: 空でない文字列} の列。
    通常の session/add の挙動は変えない。新しい索引は作らずLLL自体で重複を防ぐ。
    """
    import contextlib
    import uuid
    P = _paths(owner)
    if not P:
        raise ValueError("unknown LLL owner")
    prepared = []
    for item in boundaries:
        source, ts, sid = (item.get(k) for k in ("source", "ts", "session_id"))
        if source not in ("startup", "compact") or not isinstance(sid, str) or not sid:
            raise ValueError("invalid saved boundary")
        if not isinstance(ts, str):
            raise ValueError("boundary timestamp must be a string")
        instant = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if instant.tzinfo is None:
            raise ValueError("saved boundary timestamp needs timezone")
        local = instant.astimezone().replace(tzinfo=None)
        key = source + "|" + sid + "|" + instant.astimezone(datetime.timezone.utc).isoformat()
        prepared.append((local, source, sid, key, ts))
    if not prepared:
        return []
    os.makedirs(os.path.dirname(P["topics"]), exist_ok=True)
    # 同じ持ち主の二つのhookが重なっても、一回だけ反映する。
    with open(P["log"] + ".lock", "a+b") as lock:
        if lock.seek(0, 2) == 0:
            lock.write(b"0"); lock.flush()
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # 壊れた紙を空と扱って上書きしない。
        lines = []
        if os.path.exists(P["topics"]):
            with open(P["topics"], encoding="utf-8") as stream:
                lines = [line.rstrip("\r\n") for line in stream if line.strip()]
        rows = [json.loads(line) for line in lines]
        words = lll_conf.boundary()["words"]
        old = [r for r in rows if r.get("topic") in words.values()]
        archived_display = set()
        if os.path.exists(P["done"]):
            with open(P["done"], encoding="utf-8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    item = json.loads(line)
                    if isinstance(item.get("match"), str):
                        archived_display.add(item["match"])
                    if isinstance(item.get("katazuke"), str):
                        archived = json.loads(item["katazuke"])
                        if archived.get("topic") in words.values():
                            old.append(archived)
        floor = max((datetime.datetime.fromisoformat(r["ts"][:19]) for r in old), default=None)
        known = {r.get("boundary_key") for r in old}
        added = []
        for local, source, sid, key, original_ts in sorted(prepared):
            # 既存の通知方式の印は秒が少し遅れる。同じ分・同じ会話は再追加しない。
            legacy = any(not r.get("boundary_key") and r.get("session_id") == sid and r.get("source") == source
                         and r["ts"][:16] == local.isoformat()[:16] for r in old)
            display = local.strftime("%y/%m/%d %H:%M") + " " + words[source]
            if (key in known or legacy or display in archived_display
                    or (floor is not None and local < floor)):
                continue
            rec = {"ts": local.isoformat(timespec="seconds"), "topic": words[source],
                   "source": source, "session_id": sid, "boundary_key": key,
                   "event_ts": original_ts}
            added.append(rec); known.add(key)
        if added:
            # 過去の時刻を持つ印も日付順に置く。既存の行の内容はそのまま。
            merged = [(datetime.datetime.fromisoformat(r["ts"][:19]), line)
                      for r, line in zip(rows, lines)]
            merged += [(datetime.datetime.fromisoformat(r["ts"]), json.dumps(r, ensure_ascii=False))
                       for r in added]
            merged.sort(key=lambda pair: pair[0])
            pending = P["topics"] + ".tmp_" + uuid.uuid4().hex
            try:
                with open(pending, "w", encoding="utf-8", newline="\n") as stream:
                    stream.write("\n".join(line for _, line in merged) + "\n")
                    stream.flush(); os.fsync(stream.fileno())
                os.replace(pending, P["topics"])
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(pending)
        # 一度書いた直後に色付けで失敗しても、次の呼出しでやり直せる。
        recent = [r for r in rows + added if r.get("boundary_key")
                  and datetime.datetime.fromisoformat(r["ts"]) >=
                  _now() - datetime.timedelta(hours=lll_conf.boundary()["gray_hours"])]
        prio = {}
        if os.path.exists(P["prio"]):
            with open(P["prio"], encoding="utf-8") as stream:
                prio = json.load(stream)
        missing_gray = any((datetime.datetime.fromisoformat(r["ts"]).strftime("%y/%m/%d %H:%M")
                            + " " + r["topic"]) not in prio for r in recent)
        if added or missing_gray:
            tidy(owner)
        return added


def main(argv):
    global HOME
    if "--home" in argv and argv.index("--home") + 1 < len(argv):
        i = argv.index("--home"); HOME = argv[i + 1]; argv = argv[:i] + argv[i + 2:]
    if len(argv) < 2 or not _paths(argv[0]):
        print("使い方: topic.py <持ち主> \"言葉\" / <持ち主> 済 \"語\" / <持ち主> --session <source> [--cwd 場所] [--session-id id]")
        return 1
    owner = argv[0]
    opt = lambda k: argv[argv.index(k) + 1] if k in argv and argv.index(k) + 1 < len(argv) else ""
    if argv[1] == "--session":
        r = session(owner, opt("--session"), opt("--cwd"), opt("--session-id"))
        print("区切り:", (r["topic"] + ("(書かない・直前と同じ)" if r.get("skipped") else "")) if r else "刻まない")
        return 0
    if argv[1] == "済" and len(argv) >= 3:
        r = done(owner, argv[2])
        print("✔完了マーク:", r["ts"][11:16], "『%s』を含む話題" % r["match"])
        return 0
    r = add(owner, argv[1])
    print("★話題を記録:", r["ts"][11:16], r["topic"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
