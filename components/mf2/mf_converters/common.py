import json
from mf2_write import LABELS


def text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ''.join(part.get('text', '') for part in value
                       if isinstance(part, dict) and isinstance(part.get('text', ''), str))
    return ''


def row(obj, state, actor, user, kind, content='', role='ai', extra=None):
    timestamp = obj.get('timestamp') or obj.get('ts')
    return dict(ts=timestamp or state['received_at'], actor=user if role=='user' else actor,
                role=role, type=kind, text=content, model=obj.get('model'),
                session=obj.get('sessionId') or state.get('session'),
                extra={**(extra or {}), 'source_ts': timestamp,
                       'time_basis': 'source' if timestamp else 'received'})


def mark(obj, state, actor, user, kind):
    """境目の行。text は MemoryFactory.boundary() と同じ JSON(Recall が読む印)。"""
    record = row(obj, state, actor, user, 'event', extra={'boundary': kind})
    record['text'] = json.dumps(dict(event=kind, label=LABELS[kind], session=record['session']),
                                ensure_ascii=False)
    return record


def blocks(obj, content, state, actor, user, role='ai'):
    plain = text(content)
    if plain:
        yield row(obj,state,actor,user,'text',plain,role)
    if isinstance(content,list):
        for block in content:
            if not isinstance(block,dict):
                continue
            kind = block.get('type')
            if kind in ('tool_use','tool_result','thinking'):
                yield row(obj,state,actor,user,
                    {'tool_use':'action','tool_result':'tool_result','thinking':'reasoning'}[kind],
                    json.dumps(block,ensure_ascii=False), 'ai',
                    {'tool_call_id':block.get('id') or block.get('tool_use_id')})
