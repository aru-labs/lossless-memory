# -*- coding: utf-8 -*-
"""MF 2.0 守りの係(設計図 MF-V2.0 v6 の 9 章)。

記録の紙と(backup の source は)生ログを、backup_root の下へ伸びた分だけ最後の改行まで足す。
写し先の大きさを「写した所」とし、元のその所の直前 4096 バイトと写し先の最後の 4096 バイトが合う時だけ足す。
合わない・写し先の方が長い時は止めて知らせる(上書きしない)。全部を読み比べない。NAS は使わない。
"""
import hashlib
import os

TAIL = 4096


def _h(path, end):
    start = max(0, end - TAIL)
    with open(path, "rb") as f:
        f.seek(start)
        return hashlib.sha256(f.read(end - start)).hexdigest()


def copy_dir(src_dir, dst_dir, depth=1):
    """戻り値= (足したバイト, 止めた紙の list)。"""
    added, held = 0, []
    if not os.path.isdir(src_dir):
        return added, held

    def go(s, d, level):
        nonlocal added
        for e in os.scandir(s):
            if level > 1 and e.is_dir():
                go(e.path, os.path.join(d, e.name), level - 1)
            elif level == 1 and e.is_file() and e.name.endswith(".jsonl"):
                ss = e.stat().st_size
                dp = os.path.join(d, e.name)
                ds = os.path.getsize(dp) if os.path.exists(dp) else 0
                if ds == ss:
                    continue
                if ds > ss:
                    held.append({"file": dp, "reason": "写し先の方が長い"})
                    continue
                if ds and _h(e.path, ds) != _h(dp, ds):
                    held.append({"file": dp, "reason": "写し先の末尾が元と合わない"})
                    continue
                with open(e.path, "rb") as f:
                    f.seek(ds)
                    chunk = f.read(ss - ds)
                cut = chunk.rfind(b"\n")
                if cut < 0:
                    continue
                os.makedirs(d, exist_ok=True)
                with open(dp, "ab") as f:
                    f.write(chunk[:cut + 1])
                    f.flush()
                    os.fsync(f.fileno())
                added += cut + 1
    go(src_dir, dst_dir, depth)
    return added, held


def run(cfg, agent):
    root = cfg.get("backup_root")
    if not root:
        return {"backup": "backup_root が無いので写していない"}
    total, held = 0, []
    n, h = copy_dir(agent["records"], os.path.join(root, agent["name"], "records"))
    total += n
    held += h
    for s in agent["sources"]:
        if s.get("backup"):
            n, h = copy_dir(s["path"], os.path.join(root, agent["name"], "raw_" + s["id"]), s.get("depth", 1))
            total += n
            held += h
    return {"backup_bytes": total, "backup_held": held}
