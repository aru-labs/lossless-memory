"""Source adapters. Raw files are never rewritten; refs retain physical lines."""
import json
import re
from .common import RecallError, epoch

SECRET = re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KE[Y]-----|'
                    r'\b(?:sk-an[t]-|gh[p]_|github_pa[t]_|AI[z]a)[A-Za-z0-9_-]{16,}')


def excluded(text, rules):
    return bool(SECRET.search(text) or any(re.search(pattern, text) for pattern in rules.get('patterns', [])))


def is_summary(text):
    return isinstance(text, str) and text.lstrip().startswith((
        'This session is being continued from a previous conversation',
        'The following is the Codex agent history'))


def content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(c.get('text', '') for c in content if isinstance(c, dict)
                         and c.get('type') in ('text', 'input_text', 'output_text'))
    return ''


def normalize(obj, source, session):
    fmt = source['format']
    if fmt == 'seven_field_daily':
        if not isinstance(obj.get('text'), str) or not obj.get('ts'):
            return []
        return [dict(obj, type="meta")] if obj.get("type")=="text" and is_summary(obj["text"]) else [dict(obj)]
    user = next(iter(source['user_actors'].values()))[0]
    ai = source['self_actors'][0]
    def record(text, role='assistant', kind='text', at=None, sid=None):
        return dict(ts=at or obj.get('timestamp') or obj.get('ts'),
                    actor=obj.get('actor') or (user if role == 'user' else ai), role=role, type=kind,
                    text=text, model=source.get('model_name'), session=sid or session)
    if fmt == 'plain':
        return [record(obj.get('text', ''), obj.get('role', 'assistant'),
                       obj.get('type', 'text'), sid=obj.get('session'))]
    if fmt == 'claude_code':
        if obj.get('isSidechain'):
            return []
        if obj.get('type') == 'system' and obj.get('subtype') == 'compact_boundary':
            return [record('context_compacted', 'system', 'meta', sid=obj.get('sessionId'))]
        if obj.get('type') not in ('user', 'assistant'):
            return []
        msg = obj.get('message') or {}
        if not isinstance(msg, dict):
            return []
        text = content_text(msg.get('content'))
        rows = []
        if text:
            kind = 'meta' if text.startswith('This session is being continued') else 'text'
            rows.append(record(text, msg.get('role', obj['type']), kind, sid=obj.get('sessionId')))
        for block in msg.get('content', []) if isinstance(msg.get('content'), list) else []:
            if isinstance(block, dict) and block.get('type') == 'tool_use':
                rows.append(record(json.dumps(block, ensure_ascii=False), kind='action', sid=obj.get('sessionId')))
        return rows
    if fmt == 'codex':
        payload = obj.get('payload') or {}
        if obj.get('type') == 'compacted' or (obj.get('type') == 'event_msg' and payload.get('type') == 'context_compacted'):
            return [record('context_compacted', 'system', 'meta')]
        if obj.get('type') == 'session_meta':
            return [record(json.dumps({'event': 'session', 'session': payload.get('id')}),
                           'system', 'event', sid=payload.get('id'))]
        # response_item is the canonical stream; event_msg echo is deliberately excluded.
        if obj.get('type') != 'response_item':
            return []
        if payload.get('type') == 'message' and payload.get('role') in ('user', 'assistant'):
            if payload.get('channel') not in (None, 'final', 'commentary'):
                return []
            text = content_text(payload.get('content'))
            return [record(text, payload['role'])] if text else []
        if payload.get('type') in ('function_call', 'custom_tool_call'):
            return [record(json.dumps(payload, ensure_ascii=False), kind='action')]
        return []
    raise RecallError('feature_not_enabled', 'source.format')


def decode(raw, source, default_session):
    obj = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(obj, dict):
        raise ValueError('record must be an object')
    rows = normalize(obj, source, default_session)
    valid = []
    for part, row in enumerate(rows):
        if not isinstance(row.get('text'), str) or not row['text']:
            continue
        epoch(row['ts'])
        valid.append((part, row))
    return valid


def decode_read(raw, source, default_session):
    """Read-only normalization, retaining empty text so pagination still advances.

    Build/migration decode remains unchanged; this uses the same format adapters.
    """
    obj = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(obj, dict):
        raise ValueError('record must be an object')
    result = []
    for part, row in enumerate(normalize(obj, source, default_session)):
        if isinstance(row.get('text'), str):
            epoch(row['ts'])
            result.append((part, row))
    return result
