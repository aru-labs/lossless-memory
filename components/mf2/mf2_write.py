# -*- coding: utf-8 -*-
"""MF 2.0 書く口(設計図 MF-V2.0 v6 の 6 章)= 外に生ログが無い API の人が、自分の生ログを一行ずつ足す。

原点の gen2\\core\\memoria.py(77〜108 行)と同じ形= 7 つの欄の順を固定して一行足すだけ。AI を通さない。
ts は出来事の瞬間の時刻を時刻帯つきで(アプリがその場で付ける)。紙の日付は記録と同じく ts の 指定した時刻帯の日付（既定は UTC）。
同じ紙へ二つの係が同時に書いて行が混ざらないよう、紙ごとの錠を取る。
"""
import datetime
import json
import os
import time
from zoneinfo import ZoneInfo

FIELDS = ("ts", "actor", "role", "type", "text", "model", "session")   # memoria.py 47 行の順
LABELS = {"session": "新しいセッション", "compact": "圧縮明け"}       # memory_factory.py 14 行と同じ


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _lock(fh):
    import msvcrt
    for _ in range(200):          # 最大 10 秒ほど待つ
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError("生ログの紙の錠が取れません")


def append(raw_dir, row, *, timezone="UTC"):
    """一行足す。ts・actor・role が無い行は書かずに断る(ValueError)。"""
    for k in ("ts", "actor", "role"):
        if not row.get(k):
            raise ValueError("%s がありません" % k)
    dt = datetime.datetime.fromisoformat(str(row["ts"]).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("ts に時刻帯がありません")
    out = {k: row.get(k) for k in FIELDS}
    for k, v in row.items():
        if k not in out:
            out[k] = v                # extra・raw などは後ろに足してよい
    day = dt.astimezone(ZoneInfo(timezone)).strftime("%Y-%m-%d")
    os.makedirs(raw_dir, exist_ok=True)
    path = os.path.join(raw_dir, day + ".jsonl")
    line = (json.dumps(out, ensure_ascii=False) + "\r\n").encode("utf-8")
    with open(path + ".lock", "a+b") as lk:
        if os.name == "nt":
            if lk.seek(0, 2) == 0:
                lk.write(b"0")
                lk.flush()
            _lock(lk)
        with open(path, "ab") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
    return path


def event(raw_dir, actor, kind, session, model=None, ts=None, *, timezone="UTC"):
    """区切りの印。kind は session か compact。text は Codex と同じ形(Recall の codex_event が読む)。"""
    if kind not in LABELS:
        raise ValueError("kind は session か compact")
    return append(raw_dir, {"ts": ts or now(), "actor": actor, "role": "ai", "type": "event",
                            "text": json.dumps({"event": kind, "label": LABELS[kind], "session": session},
                                               ensure_ascii=False),
                            "model": model, "session": session}, timezone=timezone)
