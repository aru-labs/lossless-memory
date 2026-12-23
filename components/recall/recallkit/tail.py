"""Bounded completed-line tail and registered raw references (design 12)."""
from contextlib import closing
import copy
import json
import time
import uuid
from .common import RecallError, canonical, check_deadline, epoch, fingerprint, sha
from .records import decode_read as decode, excluded

RAW_KEYS={'kind','version','server_id','series_id','token','record_id','source_id','src','byte_start','byte_length','part','record_sha256','captured_at'}


def scan(source,context,policy,generation,deadline,sources=None, isolated=()):
    catalog=source.catalog; cfg=policy['tail']; owners=set(context['search_scope'])
    if not cfg['enabled']: return [],[],[],False
    from .common import connect
    with connect(catalog.generation(generation)/'index_hoka.db') as db:
        inventory={r['src']:dict(r) for r in db.execute('SELECT * FROM inventory')}
    rows=[]; ends=[]; missing=[]; total=0; files=0
    for src,spec,path in (catalog.sources(owners=owners) if sources is None else sources):
        if not catalog.registry.source_owners[spec['source_id']]&owners: continue
        check_deadline(deadline)
        if src in isolated:continue
        source_rows=[];source_ends=[];mark=len(missing)
        try:
            start=inventory.get(src,{}).get('complete_bytes',0); size=path.stat().st_size
            if size<start:raise RecallError('source_changed')
            if size==start: continue
            if files>=cfg['max_files'] or total>=cfg['max_total_bytes']:
                missing.append(dict(source_id=spec['source_id'],stage='tail',error_code='stale_index')); continue
            budget=min(cfg['max_bytes_per_source'],cfg['max_total_bytes']-total)
            with path.open('rb') as stream:
                # Physical line numbers are retained; never decode the middle of a line.
                line_no=0
                if start:
                    while stream.tell()<start:
                        if line_no%100==0: check_deadline(deadline)
                        line=stream.readline()
                        if not line: raise RecallError('source_changed')
                        line_no+=1
                    if stream.tell()!=start: raise RecallError('source_changed')
                data=stream.read(min(size-start,budget))
            data=data[:data.rfind(b'\n')+1]; end=start+len(data)
            source_ends.append(dict(source_id=spec['source_id'],src=src,complete_bytes=end))
            files+=1; total+=len(data)
            if end<size: missing.append(dict(source_id=spec['source_id'],stage='tail',error_code='stale_index'))
            offset=start
            decoded=[]
            for n,raw in enumerate(data.splitlines(keepends=True),line_no):
                if n%100==0: check_deadline(deadline)
                if raw.strip():
                    try: pieces=decode(raw,spec,inventory.get(src,{}).get('session',path.stem))
                    except (ValueError,UnicodeError,KeyError): raise RecallError('source_changed')
                    for part,r in pieces:
                        if r.get('type','text') not in context['allowed_kinds'] or excluded(r['text'],catalog.registry.exclusion): continue
                        at=epoch(r['ts'])
                        if (spec['from'] and at<epoch(spec['from'])) or (spec['to'] and at>=epoch(spec['to'])): continue
                        r=dict(r,kind=r.get('type','text'),ts_epoch=at,owner=spec['owner'],source_id=spec['source_id'],src=src,
                               line_no=n,part=part,record_sha256=sha(raw.rstrip(b'\r\n')),byte_start=offset,byte_length=len(raw))
                        decoded.append(r)
                offset+=len(raw)
            if spec['ownership']['mode']=='paired':
                pending={}; mapping=spec['ownership']['assistant_owners']
                for i,r in enumerate(decoded):
                    r['owner']=mapping.get(r['actor']); sid=r.get('session') or ''
                    if r['kind']!='text': continue
                    if r['actor'] in mapping:
                        if sid in pending: decoded[pending[sid]]['owner']=mapping[r['actor']]
                        pending.pop(sid,None)
                    elif r['actor'] in spec['ownership']['user_actors']: pending[sid]=i
                    else: pending.pop(sid,None)
            for r in decoded:
                if r['owner'] not in owners: continue
                r['session']=str(r.get('session') or '')
                r['record_id']=sha(canonical([r['owner'],r['session'],r['ts'],r['actor'],r['kind'],r['text']]).encode())
                source_rows.append(r)
            with path.open('rb') as stream:
                stream.seek(start)
                if stream.read(len(data))!=data: raise RecallError('source_changed')
        except (RecallError,OSError) as error:
            if isinstance(error,RecallError) and error.code not in ('source_changed','source_unreadable'):raise
            del missing[mark:]
            missing.append(dict(source_id=spec['source_id'],stage='tail',
                                error_code=error.code if isinstance(error,RecallError) else 'source_unreadable'))
            continue
        rows.extend(source_rows);ends.extend(source_ends)
    return rows,ends,missing,bool(missing)


def register(source,rows,req,context,generation,deadline):
    if not rows: return {}
    captured=time.time(); raw={}
    for row in rows:
        token=uuid.uuid4().hex
        attrs={k:row[k] for k in ('source_id','src','byte_start','byte_length','part','record_sha256','record_id','owner','actor','kind','ts','session')}
        raw[token]=dict(attrs,captured_at=captured)
    state=dict(raw=raw,record_ids=list(dict.fromkeys(r['record_id'] for r in rows)),generation=generation,snapshot=None,
               owners=list(context['search_scope']),profile_fingerprint=context['profile_fingerprint'],context_fingerprint=fingerprint(context),
               policy_fingerprint=context['policy_fingerprint'],request=req,request_fingerprint=fingerprint(req),resolved_time=None)
    state=source.cursors.create_series(state,deadline=deadline)
    result={}
    for token,attrs in raw.items():
        result[attrs['record_id']]=raw_ref(source,state,token,attrs)
    return result


def raw_ref(source,state,token,attrs):
    return dict(kind='raw',version=3,server_id=source.catalog.registry.server_id,series_id=state['series_id'],token=token,
        **{k:attrs[k] for k in ('record_id','source_id','src','byte_start','byte_length','part','record_sha256','captured_at')})


def resolve_raw(source,state,record_id,deadline):
    found=next(((token,a) for token,a in state['raw'].items() if a['record_id']==record_id),None)
    if not found: raise RecallError('invalid_cursor')
    token,a=found; spec=source.catalog.source_spec(a['src'])
    if spec['source_id']!=a['source_id']: raise RecallError('invalid_request')
    path=source.catalog.source_path(a['src'])
    with path.open('rb') as stream:
        stream.seek(a['byte_start']); raw=stream.read(a['byte_length'])
    check_deadline(deadline)
    if len(raw)!=a['byte_length'] or sha(raw.rstrip(b'\r\n'))!=a['record_sha256']: raise RecallError('source_changed')
    original=dict(decode(raw,spec,a['session'])).get(a['part'])
    if original is None: raise RecallError('source_changed')
    return dict(original,**{k:a[k] for k in ('owner','actor','kind','ts','session','record_id','source_id','src')},
                ts_epoch=epoch(a['ts']),_raw_ref=raw_ref(source,state,token,a))


def anchor(source,ref,context,deadline):
    if set(ref)!=RAW_KEYS or ref.get('version')!=3 or type(ref.get('version')) is not int: raise RecallError('invalid_request')
    state=source.cursors.load_series(ref['series_id'],context)
    attrs=state.get('raw',{}).get(ref['token'])
    if attrs is None or raw_ref(source,state,ref['token'],attrs)!=ref: raise RecallError('invalid_request')
    if attrs['owner'] not in context['search_scope']: raise RecallError('scope_denied')
    row=resolve_raw(source,state,attrs['record_id'],deadline)
    return [row],row,state


def read_raw(source,req,context,deadline,started):
    if req.get('cursor'):
        state,rid,offset=source.cursors.verify(req['cursor'],context)
        for key,value in req.get('explicit',{}).items():
            if state['request'].get(key)!=value: raise RecallError('invalid_cursor')
        return page_raw(source,state,context,rid,offset,deadline,started)
    rows,row,old=source._anchor_ref(req['ref'],context,deadline,req)
    kinds=source._kinds(req,context,row)
    if not source._eligible(row,req,context,kinds=kinds): raise RecallError('scope_denied')
    missing=[dict(source_id=row['source_id'],stage='index',error_code='stale_index')] if req.get('before') or req.get('after') or req.get('before_minutes') or req.get('after_minutes') else []
    raw={token:a for token,a in old['raw'].items() if a['record_id']==row['record_id']}
    state=dict(raw=raw,record_ids=[row['record_id']],generation=old.get('generation'),snapshot=None,owners=[row['owner']],
        profile_fingerprint=context['profile_fingerprint'],context_fingerprint=fingerprint(context),policy_fingerprint=context['policy_fingerprint'],
        request=req,request_fingerprint=fingerprint(req),effective_request=req,kinds=kinds,boundary_unknown=not row['session'],
        missing_sources=missing,indexed_through=None,searched_sources=[row['source_id']],
        resolved_time=dict(since=req.get('since'),until=req.get('until'),session=row['session']))
    state=source.cursors.create_series(state,deadline=deadline)
    return page_raw(source,state,context,row['record_id'],0,deadline,started)


def page_raw(source,state,context,rid,offset,deadline,started):
    row=resolve_raw(source,state,rid,deadline)
    if row['kind'] not in context['allowed_kinds'] or row['owner'] not in context['search_scope']: raise RecallError('scope_denied')
    text=row['text']
    if offset>len(text): raise RecallError('invalid_cursor')
    count=min(state['request']['chars'],len(text)-offset)
    def response(n):
        item={k:row.get(k) for k in ('owner','actor','role','kind','ts','session','record_id')}
        item.update(text=text[offset:offset+n],begin=offset,end=offset+n,total=len(text),rank=None,ref=row['_raw_ref'],boundary_unknown=state['boundary_unknown'])
        token=source.cursors.encode_position(state['series_id'],rid,offset+n) if offset+n<len(text) else None
        return source._response(state,context,started,[item],token)
    value=response(count)
    if len(canonical(dict(value,id='0'*32)).encode())>131072:
        lo,hi=0,count
        while lo<hi:
            mid=(lo+hi+1)//2
            if len(canonical(dict(response(mid),id='0'*32)).encode())<=131072:lo=mid
            else:hi=mid-1
        if not lo: raise RecallError('response_too_large')
        value=response(lo)
    check_deadline(deadline); source.cursors.touch(state['series_id'])
    return value
