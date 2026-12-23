import json
from .common import row, text, mark


def convert(obj,state,actor,user):
    update=obj.get('$set')
    if isinstance(update,dict):
        state['session']=update.get('sessionId') or state.get('session')
        messages=update.get('messages') or []
    elif isinstance(obj.get('messages'),list):
        state['session']=obj.get('sessionId') or state.get('session')
        messages=obj['messages']
    else:
        messages=[obj]
    for message in messages:
        if not isinstance(message,dict):
            continue
        kind=message.get('type')
        if kind not in ('user','gemini'):
            continue
        plain=text(message.get('content'))
        if message.get('source')=='compact':
            yield mark(message,state,actor,user,'compact')
        elif plain:
            yield row(message,state,actor,user,'text',plain,'user' if kind=='user' else 'ai',
                      {'message_id':message.get('id')})
        for call in message.get('toolCalls') or []:
            yield row(message,state,actor,user,'action',json.dumps(call.get('args'),ensure_ascii=False),
                      extra={'tool_call_id':call.get('id'),'name':call.get('name')})
            if 'result' in call or 'response' in call:
                yield row(message,state,actor,user,'tool_result',
                          json.dumps({k:call[k] for k in ('result','response') if k in call},ensure_ascii=False),
                          extra={'tool_call_id':call.get('id'),'status':call.get('status')})
