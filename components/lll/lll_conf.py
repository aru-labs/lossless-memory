# -*- coding: utf-8 -*-
"""Read local topic settings and resolve paths relative to the configuration."""

import json
import os
from pathlib import Path

CONF = Path(__file__).with_name("lll.json")
FILES = {"topics": "logs/topics.jsonl", "done": "logs/topics_done.jsonl",
         "prio": "topic_priority.json", "attn": "topic_attention.json",
         "marks": "topic_marks.json", "items": "topic_items.json",
         "rank": "topic_rank.json", "log": "logs/session_start.log"}


def _config_path():
    return Path(os.environ.get("LLL_CONFIG") or CONF).expanduser().resolve()


def _resolve(value):
    return str((_config_path().parent / Path(value).expanduser()).resolve())


def load():
    with _config_path().open(encoding="utf-8") as f:
        return json.load(f)


def owners():
    """[(キー, 表示の名前, 家の置き場)]。並びは lll.json の順。"""
    return [(o["key"], o["name"], _resolve(o["home"])) for o in load()["owners"]]


def owner_paths(key):
    for owner in load()["owners"]:
        if owner["key"] == key:
            home = _resolve(owner["home"])
            paths = {name: os.path.join(home, rel) for name, rel in FILES.items()}
            if owner.get("session_log_home"):
                paths["log"] = os.path.join(_resolve(owner["session_log_home"]), FILES["log"])
            return paths
    return None


def shelf_path():
    value = load().get("shelf")
    return _resolve(value or "data/lll_shelf.json")


def colors():
    return load()["colors"]


def limits():
    return load()["limits"]


def sorts():
    """(並べ方 [(キー, 名前)], 向き [(キー, 名前)])。"""
    d = load()
    return [tuple(x) for x in d["sorts"]], [tuple(x) for x in d["dirs"]]


def boundary():
    return load()["boundary"]


def inject():
    return load()["inject"]
