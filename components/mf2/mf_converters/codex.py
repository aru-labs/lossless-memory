import json
from .common import row, blocks, text, mark


# Codex が role user で差し込む環境の知らせ(利用者の言葉ではない)。知らない札は user のまま残す
INJECTED=('<environment_context','# AGENTS.md')


def convert(obj,state,actor,user):
    payload=obj.get('payload') or {}
    if obj.get('type')=='session_meta':
        state['session']=payload.get('id') or state.get('session')
        yield mark(obj,state,actor,user,'session')
    if obj.get('type')=='response_item':
        kind=payload.get('type')
        if kind=='message':
            role=payload.get('role')
            injected=role=='user' and text(payload.get('content')).strip().startswith(INJECTED)
            if role in ('user','assistant') and not injected:
                yield from blocks(obj,payload.get('content'),state,actor,user,
                                  'user' if role=='user' else 'ai')
            else:
                yield row(obj,state,actor,user,'instruction',text(payload.get('content')),
                          role='system',extra={'native_role':role})
        elif kind in ('function_call','custom_tool_call','function_call_output','custom_tool_call_output','reasoning'):
            normalized = 'tool_result' if kind.endswith('output') else ('reasoning' if kind=='reasoning' else 'action')
            yield row(obj,state,actor,user,normalized,json.dumps(payload,ensure_ascii=False),
                      extra={'tool_call_id':payload.get('call_id'), 'native_type':kind})
    elif obj.get('type')=='compacted':
        yield mark(obj,state,actor,user,'compact')
