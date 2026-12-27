# -*- coding: utf-8 -*-
"""MF 2.0 の入口(設計図 MF-V2.0 v6 の 9 章)。

  python mf2.py --config <設定の紙> --agent <名前>     その一人の一周
  python mf2.py --config <設定の紙> --all              全員(一人に一本の thread・同時は max_parallel まで)
  python mf2.py --config <設定の紙> --agent <名前> --init-empty
        位置の紙が無い人に、空の位置の紙を作る(新しく足す人だけ。今いる人は切り替えの一手で作る= 11 章)
新しい常駐とタイマーは作らない。今それぞれを動かしている所から呼ぶ。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import mf2_config
import mf2_position as P
import mf2_run


def main(argv=None):
    ap = argparse.ArgumentParser(description="MF 2.0")
    ap.add_argument("--config", required=True)
    ap.add_argument("--agent", action="append")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--init-empty", action="store_true")
    ap.add_argument("--no-backup", action="store_true")
    ap.add_argument("--recover-codex", metavar="REVIEW_ID",
                    help="Allow one reviewed Codex input for exactly one --agent.")
    a = ap.parse_args(argv)
    if a.recover_codex is not None and (not a.recover_codex or a.all or a.init_empty
                                       or len(a.agent or []) != 1):
        ap.error("--recover-codex requires exactly one --agent, without --init-empty or --all")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    cfg = mf2_config.load(a.config)
    if not a.all and not a.agent:
        ap.error("--agent か --all")
    names = None if a.all else set(a.agent)
    if a.init_empty:
        for ag in cfg["agents"]:
            if names and ag["name"] not in names:
                continue
            p = os.path.join(ag["intake"], "mf2_position.json")
            if os.path.exists(p):
                print("%s: 位置の紙はもう在ります(作らない)" % ag["name"])
                continue
            P.atomic_json(p, P.empty())
            print("%s: 空の位置の紙を作りました" % ag["name"])
        return 0
    results = mf2_run.run_all(cfg, names, backup=not a.no_backup, recover_codex=a.recover_codex)   # 守りの係は一人ずつの錠の中で回る
    print(json.dumps(results, ensure_ascii=False))
    return 0 if all(r.get("ok") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
