# -*- coding: utf-8 -*-
"""Convert native conversation records to the seven-field record format."""
import importlib
import json
import os
import re
import sys

META_HEADS = ("This session is being continued",)
_CC_MARKERS = (
    ("<command-name>", "</command-name>"),
    ("<command-message>", "</command-message>"),
    ("<command-args>", "</command-args>"),
    ("<local-command-stdout>", "</local-command-stdout>"),
    ("<local-command-caveat>", "</local-command-caveat>"),
    ("<system-reminder>", "</system-reminder>"),
    ("[Request interrupted", "]"),
)
ACTION_TEXT_MAX = 200
_SECRET_NAMES = (".env", ".key", ".pem", ".pfx", "id_rsa", "credentials")
_SECRET_BODY = re.compile(
    r"(password|passwd|token|api[_-]?key|secret|client[_-]?secret)\s*[:=]\s*\S"
    r"|Authorization\s*:\s*Bearer"
    r"|\w+://[^\s/@]+:[^\s/@]+@",
    re.IGNORECASE)


def is_secret(text, redacted_paths=()):
    if not text:
        return False
    low = text.lower()
    if any(n in low for n in _SECRET_NAMES):
        return True
    normalized = low.replace("\\", "/")
    if any(path.casefold().replace("\\", "/") in normalized for path in redacted_paths):
        return True
    return bool(_SECRET_BODY.search(text))


def _user_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text") or "")
        return "\n".join(p for p in parts if p)
    return ""


def _ai_text(msg):
    parts = []
    for block in msg.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text") or "")
    return "\n".join(p for p in parts if p)


def _action_text(name, inp, action_keys):
    val = ""
    if isinstance(inp, dict):
        key = action_keys.get(name)
        if key:
            v = inp.get(key)
            if isinstance(v, str) and v.strip():
                val = v.strip()
        if not val:
            for v in inp.values():
                if isinstance(v, str) and v.strip():
                    val = v.strip()
                    break
    elif isinstance(inp, str):
        val = inp.strip()
    return "%s: %s" % (name or "tool", val[:ACTION_TEXT_MAX])


def _action_rows(msg, ts, session, model, actor_ai, action_keys, *, redacted_paths=()):
    rows = []
    content = msg.get("content")
    if not isinstance(content, list):
        return rows
    for c in content:
        if not isinstance(c, dict) or c.get("type") != "tool_use":
            continue
        name = c.get("name") or "tool"
        text = _action_text(name, c.get("input"), action_keys)
        if is_secret(text, redacted_paths):
            continue
        rows.append({"ts": ts, "actor": actor_ai, "role": "ai", "type": "action",
                     "text": text, "model": model, "session": session})
    return rows


def _cc_marker_only(text):
    continuation = "Continue from where you left off."
    remaining = text.strip()
    if not remaining:
        return False
    while remaining:
        if remaining.startswith(continuation):
            remaining = remaining.removeprefix(continuation).lstrip()
            continue
        for opening, closing in _CC_MARKERS:
            if remaining.startswith(opening):
                _, end, rest = remaining.partition(closing)
                if not end:
                    return False
                remaining = rest.lstrip()
                break
        else:
            return False
    return True


def extract_cc(rec, actor_ai, actor_user, action_keys, *, redacted_paths=()):
    """CC の生ログ 1 行 → 7 つの欄の行の list。"""
    typ = rec.get("type")
    if typ not in ("user", "assistant"):
        return []
    if rec.get("isSidechain"):
        return []
    if rec.get("isApiErrorMessage"):
        return []
    msg = rec.get("message") or {}
    ts = rec.get("timestamp")
    session = rec.get("sessionId")
    if not ts or not isinstance(msg, dict):
        return []
    if typ == "user":
        if msg.get("role") != "user":
            return []
        _org = rec.get("origin")
        if isinstance(_org, dict) and _org.get("kind") in ("task-notification", "peer"):
            return []
        if rec.get("isMeta") and _user_text(msg.get("content")).lstrip().startswith("## Context Usage"):
            return []
        text = _user_text(msg.get("content"))
        if not text.strip():
            return []
        _typ = "meta" if any(text.startswith(h) for h in META_HEADS) else "text"
        # ★2026-11-10: 頭が This session… で始まらない圧縮の要約(Artifact の印つき)は、
        #   isCompactSummary の印で見分けて、決まった一言の目印だけを残す(要約の本文は入れない)。入れないと圧縮の印が記録に残らない。
        if _typ == "text" and rec.get("isCompactSummary") is True:
            return [{"ts": ts, "actor": actor_user, "role": "user", "type": "meta",
                     "text": "context_compacted", "model": None, "session": session}]
        if _typ == "text" and _cc_marker_only(text):
            return []
        return [{"ts": ts, "actor": actor_user, "role": "user", "type": _typ,
                 "text": text, "model": None, "session": session}]
    model = msg.get("model")
    if model == "<synthetic>":
        return []
    rows = []
    text = _ai_text(msg)
    if text.strip():
        rows.append({"ts": ts, "actor": actor_ai, "role": "ai", "type": "text",
                     "text": text, "model": model, "session": session})
    rows.extend(_action_rows(msg, ts, session, model, actor_ai, action_keys,
                             redacted_paths=redacted_paths))
    return rows


def rows_claudeai(data, actor_ai, actor_user, action_keys, *, redacted_paths=()):
    """claude.ai の書き出し(conversations.json の中身)→ 行の list(cc_import._hoka_rows_claudeai と同じ)。"""
    rows = []
    for conv in data or []:
        session = conv.get("uuid") or ""
        for m in conv.get("chat_messages") or []:
            ts = m.get("created_at")
            if not ts:
                continue
            who = actor_user if m.get("sender") == "human" else actor_ai
            role = "user" if m.get("sender") == "human" else "ai"
            for b in m.get("content") or []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text":
                    text = (b.get("text") or "").strip()
                    if not text or is_secret(text, redacted_paths):
                        continue
                    rows.append({"ts": ts, "actor": who, "role": role, "type": "text",
                                 "text": text, "model": None, "session": session})
                elif b.get("type") == "tool_use":
                    text = _action_text(b.get("name") or "tool", b.get("input"), action_keys)
                    if is_secret(text, redacted_paths):
                        continue
                    rows.append({"ts": ts, "actor": actor_ai, "role": "ai", "type": "action",
                                 "text": text, "model": None, "session": session})
    return rows


# ---- コンバーター(mf_converters をそのまま呼ぶ) ----------------------------------------
_CONV = {"codex": "codex", "jsonl7": "jsonl7"}


def converter(fmt, converters_parent):
    """Load a bundled converter or one from the configured package directory."""
    if converters_parent and converters_parent not in sys.path:
        sys.path.insert(0, converters_parent)
    mod = importlib.import_module("mf_converters." + _CONV[fmt])
    return mod.convert


def clean_converted(row):
    """記録に書くのは 7 つの欄と extra だけ(raw は書かない・3.2 の 6)。"""
    out = {k: row.get(k) for k in ("ts", "actor", "role", "type", "text", "model", "session")}
    if isinstance(row.get("extra"), dict) and row["extra"]:
        out["extra"] = row["extra"]
    return out


def _codex_header(first_line, sources):
    """Return a decision and a short source label. Never log the header."""
    try:
        row = json.loads(first_line.decode("utf-8"))
    except ValueError:
        return None, "invalid_json"
    if not isinstance(row, dict) or row.get("type") != "session_meta":
        return None, "missing_session_meta"
    payload = row.get("payload")
    if not isinstance(payload, dict):
        return None, "invalid_payload"
    source = payload.get("source")
    if isinstance(source, dict):
        for key in ("subagent", "subAgent", "sub_agent"):
            child = source.get(key)
            if (isinstance(child, dict) and child) or (isinstance(child, str) and child.strip()):
                return False, "subagent"
    if not isinstance(source, str) or not source.strip() or source != source.strip():
        return None, "invalid_source"
    if source not in sources:
        label = source if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", source) else "other"
        return False, label
    sid = payload.get("id")
    if not isinstance(sid, str) or not sid.strip():
        return None, "missing_session_id"
    return True, source


def codex_is_main(first_line, sources):
    return _codex_header(first_line, sources)[0]


def _codex_review(status, entry, key):
    source = entry.get("codex_excluded")
    if source:
        counts = status.setdefault("codex_excluded", {})
        counts[source] = counts.get(source, 0) + 1
    if entry.get("codex_review"):
        status.setdefault("codex_review", []).append(dict(entry["codex_review"], file=key))


def admit_codex(cycle, src, rel, path, size, mtime, entry, existing):
    """Inspect only the first line for unconsumed Codex inputs.

    A pre-upgrade checkpoint with no decision can also be an old exclusion.
    Only a pending marker written by this reader permits automatic recovery.
    """
    import hashlib
    key = src["id"] + "|" + rel
    sources = sorted(set(src.get("codex_sources", ["cli", "vscode"])))
    rule = [1, sources, cycle.cap]
    review = existing and not (entry.get("main") is None and entry.get("codex_pending") is True)
    previous = entry.get("codex_review") or {}
    token = cycle.recover_codex
    selected = bool(token and previous.get("review_id") == token)
    if (review and not selected and not previous and entry.get("codex_rule") == rule
            and entry["size"] == size and entry["mtime_ns"] == mtime):
        _codex_review(cycle.st, entry, key)
        return False
    with open(path, "rb") as stream:
        first = stream.readline(cycle.cap)
        identity = os.fstat(stream.fileno())
    if (identity.st_size, identity.st_mtime_ns) != (size, mtime):
        if not review:
            entry["codex_pending"] = True
        cycle.st["held"].append({"file": rel, "reason": "codex_input_changed"})
        return False
    if first.endswith(b"\n"):
        main, label = _codex_header(first, sources)
    else:
        main, label = None, "header_too_long" if len(first) >= cycle.cap else "incomplete"

    if review and main is True:
        target = [cycle.agent["name"], os.path.realpath(path), key, identity.st_dev,
                  identity.st_ino, size, mtime, rule]
        ticket = hashlib.sha256(json.dumps(target).encode() + first).hexdigest()
        if selected and ticket == token:
            cycle.review_key = key
            review = False
    if main is True and not review:
        for field in ("codex_pending", "codex_review", "codex_rule", "codex_excluded",
                      "codex_header_checked"):
            entry.pop(field, None)
        entry["main"] = True
        return True

    if main is None and not review:
        entry.update(main=None, codex_pending=True, more=False)
        if label != "incomplete":
            cycle.st["held"].append({"file": rel, "reason": "codex_header:" + label})
        return False

    entry.update(main=False, size=size, mtime_ns=mtime, more=False, codex_rule=rule,
                 codex_header_checked=True)
    entry.pop("codex_pending", None)
    entry.pop("codex_excluded", None)
    entry.pop("codex_review", None)
    if main is False:
        entry["codex_excluded"] = label
    elif label != "incomplete":
        notice = {"reason": label}
        if main is True:
            notice = {"reason": "eligible_after_exclusion", "review_id": ticket}
        entry["codex_review"] = notice
        if previous.get('reason') != notice['reason']:
            cycle.st["notices"].append({"file": key, "notice": "codex_review:" + notice["reason"]})
    _codex_review(cycle.st, entry, key)
    return False
