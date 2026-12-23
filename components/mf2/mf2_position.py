# -*- coding: utf-8 -*-
"""MF 2.0 位置の紙・錠・小さな読み(設計図 MF-V2.0 v6 の 3.1)。

位置の紙は一時の紙に書いて fsync して置き換える(mf_preserve の atomic_json と同じ)。
読めない・形が違う時は空と見なさない(PositionError で止める)。
"""
import hashlib
import json
import os
import time

TAIL = 4096


class PositionError(RuntimeError):
    pass


class LockBusy(RuntimeError):
    pass


def atomic_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    # 置き換えが断られた時は 3 回まで間を置いて試す(3.1)
    for i in range(3):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 2:
                raise
            time.sleep(0.2 * (i + 1))


def load(path):
    """無い時は None(初めての人= 11 章で作る)。読めない時は PositionError。"""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            pos = json.load(f)
    except (OSError, ValueError) as e:
        raise PositionError("位置の紙が読めません: %s" % e)
    if not (isinstance(pos, dict) and pos.get("version") == 1
            and isinstance(pos.get("files"), dict) and isinstance(pos.get("days"), dict)):
        raise PositionError("位置の紙の形が違います")
    return pos


def empty():
    return {"version": 1, "files": {}, "days": {}}


def tail_hash(path, end):
    """end の直前の最大 4096 バイトの sha256。"""
    start = max(0, end - TAIL)
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read(end - start)
    if len(data) != end - start:
        raise PositionError("紙が読む間に縮みました: %s" % path)
    return hashlib.sha256(data).hexdigest()


class AgentLock:
    """一人に錠一つ。待たずに取る(mf_preserve 222〜239 行と同じ取り方)。"""

    def __init__(self, path):
        self.path = path
        self.fh = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.fh = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                if self.fh.seek(0, 2) == 0:
                    self.fh.write(b"0")
                    self.fh.flush()
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.fh.close()
            self.fh = None
            raise LockBusy("前の周が動いています")
        return self

    def __exit__(self, *exc):
        if self.fh:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.fh.close()
            self.fh = None
        return False
