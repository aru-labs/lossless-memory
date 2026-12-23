from .common import row, blocks, mark


def convert(obj,state,actor,user):
    state['session']=obj.get('sessionId') or state.get('session')
    msg=obj.get('message') or {}
    if obj.get('type') in ('user','assistant'):
        base={**obj,'model':msg.get('model')}
        yield from blocks(base,msg.get('content'),state,actor,user,
                          'user' if obj['type']=='user' else 'ai')
    elif obj.get('type')=='system' and obj.get('subtype')=='compact_boundary':
        yield mark(obj,state,actor,user,'compact')
