# -*- coding: utf-8 -*-
"""Read saved topics and render the current context without searching transcripts."""
import datetime, json
from itertools import groupby
if __package__:
    from . import lll_conf
else:
    import lll_conf


def _j(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _rows(p):
    out = []
    try:
        with open(p, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    o = json.loads(ln)
                    t = datetime.datetime.fromisoformat(str(o.get("ts", ""))[:19])
                    out.append((t, str(o.get("topic", ""))))
                except Exception:
                    continue
    except Exception:
        pass
    return out


def render(owner, now=None):
    P = lll_conf.owner_paths(owner)
    if not P:
        return ""
    inj, bnd = lll_conf.inject(), lll_conf.boundary()
    now = now or datetime.datetime.now()
    rows = _rows(P["topics"])
    marks_words = set(bnd["words"].values())
    bts = [t for t, tp in rows if tp in marks_words]
    since = bts[-2] if len(bts) >= 2 else now - datetime.timedelta(hours=inj["window_hours"])   # 最新 2 本の古い方から
    cur = [(("" if t.date() == now.date() else "%d/%d " % (t.month, t.day)) + "%02d:%02d " % (t.hour, t.minute)) + inj["star"] + tp for t, tp in rows if t >= since]   # 今日でない行は M/D を付ける(壊し役 直す所 1)
    parts = []
    shelf = _j(lll_conf.shelf_path(), {})
    n = sum(1 for r in shelf.get("rows", []) if owner in (r.get("to") or []) and not r.get("done"))
    if n:
        name = [nm for k, nm, _h in lll_conf.owners() if k == owner][0]
        parts.append(inj["shelf"].format(name=name, n=n))
    rank = _j(P["rank"], [])
    saved_order = dict.fromkeys(key for key in rank if isinstance(key, str)) if isinstance(rank, list) else {}
    positions = {key: index for index, key in enumerate(saved_order)}

    def priority(key):
        return positions.get(key, len(positions))

    att = _j(P["attn"], {})
    if att:
        parts.append(inj["bell"] + inj["sep"].join(sorted(att, key=lambda key: (priority(key), key))))
    if cur:
        parts.append(inj["head"] + inj["sep"].join(cur))
    prio, items, marks = _j(P["prio"], {}), _j(P["items"], {}), _j(P["marks"], {})
    def topic_label(key):
        return key + (" 〈%s〉" % items[key] if items.get(key) else "")

    entries = [(key, color["inject"], topic_label(key)) for color in lll_conf.colors()
               for key, value in prio.items() if value == color["key"]]
    entries.extend((key, inj["done"].rstrip(), key) for key in sorted(marks))
    entries.sort(key=lambda entry: (entry[0].split(" ", 2)[-1] in marks_words, priority(entry[0])))
    lines = []
    for label, group in groupby(entries, key=lambda entry: entry[1]):
        lines.append(label + " " + inj["marks_sep"].join(name for _, _, name in group))
    if lines:
        parts.append(inj["marks_head"] + inj["marks_sep"].join(lines))
    return "\n".join(parts)


def safe_render(owner, now=None):
    """hook が呼ぶ口。読めない時は会話を止めず 1 行だけ(壊し役 直す所 3)。"""
    try:
        return render(owner, now)
    except Exception as e:
        return "[LLL] 読めませんでした(%s)" % str(e)[:80]
