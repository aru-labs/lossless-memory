"""Verified chronological reading and raw snapshots; no search/build/model calls.
Selection and paging inherit source_snapshot/recall_select.py and library_source.py.
"""
from contextlib import closing
import copy
import json
import sqlite3
import time
import uuid
from pathlib import Path
from .common import (RecallError, RESPONSE_KEYS, canonical, check_deadline, connect,
                     epoch, error_response, fingerprint, sha)
from .cursor import CursorStore
from .records import decode_read as decode, excluded, is_summary
from .library_index import outside_period

INDEX_REF={'kind','version','server_id','generation','record_id','source_id','src','line_no','part','record_sha256'}
SNAP_REF=(INDEX_REF-{'generation'})|{'snapshot_id','series_id'}
ATTRS=('owner','actor','role','kind','ts','session','model')


def order(row):
    return row['ts_epoch'],row['src'],row['line_no'],row['part'],row['record_id']


class Source:
    def __init__(self,catalog,boot_id=None):
        self.catalog=catalog
        self.cursors=CursorStore(catalog,boot_id)
        self._snapshot_details={}
        self._continuation_cache={}

    def _owners(self,req,ctx):
        value=req.get('owner',ctx['self_owner'])
        owners=list(ctx['search_scope']) if value=='all' else [value]
        if not owners or set(owners)-set(ctx['search_scope']): raise RecallError('scope_denied')
        return owners

    def _kinds(self,req,ctx,center=None):
        wanted=req.get('kind')
        if wanted is None: wanted=['text',center['kind']] if center else ['text']
        allowed=set(wanted)&set(ctx['allowed_kinds'])
        if not allowed or (center and center['kind'] not in allowed): raise RecallError('kind_mismatch')
        return sorted(allowed)

    def _eligible(self,row,req,ctx,*,actors=True,kinds=None):
        if row.get('kind')=='text' and is_summary(row.get('text')): return False
        if row['owner'] not in self._owners(req,ctx): return False
        if row['kind'] not in (kinds or self._kinds(req,ctx)): return False
        if req.get('session') is not None and row['session']!=req['session']: return False
        if req.get('since') is not None and row['ts_epoch']<req['since']: return False
        if req.get('until') is not None and row['ts_epoch']>=req['until']: return False
        if actors:
            if req.get('actors') and row['actor'] not in req['actors']: return False
            spec=self.catalog.source_spec(row['src'])
            if req.get('who')=='self' and (row['owner']!=ctx['self_owner'] or row['actor'] not in spec['self_actors']): return False
            if req.get('who')=='user' and row['actor'] not in spec['user_actors'].get(ctx['user_id'],[]): return False
            if req.get('who')=='ai' and row['actor'] in spec['user_actors'].get(ctx['user_id'],[]): return False
        return True

    def _index_rows(self,generation,owners,record_ids=None,*,since=None,until=None,session=None):
        directory=self.catalog.generation(generation)
        if not owners or record_ids is not None and not record_ids: return []
        where=['r.owner IN ('+','.join('?' for _ in owners)+')']; values=list(owners)
        if record_ids is not None:
            where.append('r.record_id IN ('+','.join('?' for _ in record_ids)+')')
            values.extend(record_ids)
        for value,clause in ((since,'r.ts_epoch>=?'),(until,'r.ts_epoch<?'),(session,'r.session=?')):
            if value is not None: where.append(clause); values.append(value)
        query=('SELECT r.*,l.src AS locator_src,l.line_no AS locator_line,l.part AS locator_part,l.hash AS locator_hash '
               'FROM record r JOIN locator l ON r.record_id=l.record_id WHERE '+' AND '.join(where)+
               ' ORDER BY r.ts_epoch,l.src,l.line_no,l.part,r.record_id')
        grouped={}; specs={}
        with connect(directory/'index_hoka.db') as db:
            for raw in db.execute(query,values):
                src=raw['locator_src']
                if src not in specs: specs[src]=self.catalog.source_spec(src)
                loc=dict(source_id=specs[src]['source_id'],src=src,line_no=raw['locator_line'],part=raw['locator_part'],
                         byte_start=None,byte_length=None,record_sha256=raw['locator_hash'])
                rid=raw['record_id']
                if rid not in grouped:
                    row={k:raw[k] for k in raw.keys() if not k.startswith('locator_')}
                    row.update({k:loc[k] for k in ('source_id','src','line_no','part','record_sha256')})
                    row.update(locators=[],model=None)
                    grouped[rid]=row
                grouped[rid]['locators'].append(loc)
        return list(grouped.values())

    def _snapshot_rows(self,snapshot):
        with closing(self.cursors.connection()) as db:
            saved=db.execute('SELECT complete FROM snapshot WHERE id=?',(snapshot,)).fetchone()
            if not saved or saved[0]!=1: raise RecallError('source_generation_expired')
            rows=[]
            for raw in db.execute('SELECT * FROM snapshot_record WHERE snapshot_id=? ORDER BY ts_epoch,src,line_no,part,record_id',(snapshot,)):
                row=json.loads(raw['attrs_json']); locs=json.loads(raw['locator_json'])
                row.update(record_id=raw['record_id'],ts_epoch=raw['ts_epoch'],locators=locs)
                row.update({k:locs[0][k] for k in ('source_id','src','line_no','part','record_sha256')})
                rows.append(row)
        return rows

    def resolve_row(self,state,record_id):
        if state.get('raw'):
            from .tail import resolve_raw
            return resolve_raw(self,state,record_id,time.time()+8)
        request=state.get('effective_request',{})
        rows=self._snapshot_rows(state['snapshot']) if state.get('snapshot') else self._index_rows(
            state['generation'],state['owners'],record_ids=[record_id],since=request.get('since'),
            until=request.get('until'),session=request.get('session'))
        row=next((r for r in rows if r['record_id']==record_id),None)
        if row is None: raise RecallError('invalid_cursor')
        return row

    def _original(self,row,deadline):
        original=None
        for loc in row['locators']:
            check_deadline(deadline)
            path=self.catalog.source_path(loc['src'])
            try:
                with path.open('rb') as stream:
                    if loc['byte_start'] is not None:
                        stream.seek(loc['byte_start']); raw=stream.read(loc['byte_length'])
                    else:
                        raw=None
                        for n,line in enumerate(stream):
                            if n%100==0: check_deadline(deadline)
                            if n==loc['line_no']: raw=line; break
                if raw is None or sha(raw.rstrip(b'\r\n'))!=loc['record_sha256']: raise RecallError('source_changed')
                found=dict(decode(raw,self.catalog.source_spec(loc['src']),row['session'])).get(loc['part'])
                if found is None or ('text' in row and found['text']!=row['text']): raise RecallError('source_changed')
                if original is not None and found['text']!=original['text']: raise RecallError('source_changed')
                original=found
            except OSError as error: raise RecallError('source_unreadable') from error
            except (ValueError,UnicodeError,KeyError) as error: raise RecallError('source_changed') from error
        return original

    def _originals(self, rows, deadline):
        """Verify each locator while opening each registered file only once.

        Native captures supply offsets; older line locators use one line scan.
        This cache lives for this call only. Page/ref reads verify the source again.
        """
        grouped={}; originals={}
        for row in rows:
            for loc in row['locators']:
                grouped.setdefault(loc['src'],[]).append((row,loc))
        def accept(row,loc,raw,spec):
            check_deadline(deadline)
            if raw is None or sha(raw.rstrip(b'\r\n'))!=loc['record_sha256']:
                raise RecallError('source_changed')
            found=dict(decode(raw,spec,row['session'])).get(loc['part'])
            prior=originals.get(row['record_id'])
            attributes=('ts','actor','role','type','text')
            if (found is None or found['text']!=row['text']
                    or prior is not None and any(prior.get(k)!=found.get(k) for k in attributes)):
                raise RecallError('source_changed')
            originals[row['record_id']]=found
        try:
            for src, entries in grouped.items():
                check_deadline(deadline)
                spec=self.catalog.source_spec(src)
                with self.catalog.source_path(src).open('rb') as stream:
                    by_line={}
                    for row,loc in entries:
                        if loc['byte_start'] is None:
                            by_line.setdefault(loc['line_no'],[]).append((row,loc))
                        else:
                            stream.seek(loc['byte_start'])
                            accept(row,loc,stream.read(loc['byte_length']),spec)
                    if by_line:
                        stream.seek(0); last=max(by_line)
                        for n,raw in enumerate(stream):
                            if n%100==0:check_deadline(deadline)
                            for row,loc in by_line.pop(n,()):accept(row,loc,raw,spec)
                            if n>=last:break
                        if by_line:raise RecallError('source_changed')
        except OSError as error:raise RecallError('source_unreadable') from error
        except (ValueError,UnicodeError,KeyError) as error:raise RecallError('source_changed') from error
        return originals


    def _ref(self,row,state):
        out=dict(kind='snapshot' if state.get('snapshot') else 'index',version=3,
                 server_id=self.catalog.registry.server_id,record_id=row['record_id'])
        out.update({k:row[k] for k in ('source_id','src','line_no','part','record_sha256')})
        if state.get('snapshot'): out.update(snapshot_id=state['snapshot'],series_id=state['series_id'])
        else: out['generation']=state['generation']
        return out

    def _anchor_ref(self,ref,ctx,deadline,req=None):
        if isinstance(ref,dict) and ref.get('kind')=='raw':
            from .tail import anchor
            return anchor(self,ref,ctx,deadline)
        if not isinstance(ref,dict): raise RecallError('invalid_request','ref')
        keys=SNAP_REF if ref.get('kind')=='snapshot' else INDEX_REF
        if (set(ref)!=keys or ref.get('kind') not in ('snapshot','index') or type(ref.get('version')) is not int
                or ref['version']!=3 or type(ref['line_no']) is not int or ref['line_no']<0
                or type(ref['part']) is not int or ref['part']<0): raise RecallError('invalid_request','ref')
        if ref['server_id']!=self.catalog.registry.server_id: raise RecallError('scope_denied')
        if ref['kind']=='snapshot':
            old=self.cursors.load_series(ref['series_id'],ctx)
            if old['snapshot']!=ref['snapshot_id'] or ref['record_id'] not in old['record_ids']: raise RecallError('invalid_cursor')
            state=dict(snapshot=ref['snapshot_id'],generation=None,owners=list(ctx['search_scope']))
            rows=self._snapshot_rows(ref['snapshot_id'])
        else:
            state=dict(snapshot=None,generation=ref['generation'],owners=list(ctx['search_scope']))
            rows=self._index_rows(ref['generation'],list(ctx['search_scope']),record_ids=[ref['record_id']])
        row=next((r for r in rows if r['record_id']==ref['record_id']),None)
        if row is None: raise RecallError('scope_denied')
        if not any(all(loc[k]==ref[k] for k in ('source_id','src','line_no','part','record_sha256')) for loc in row['locators']):
            raise RecallError('invalid_request','ref')
        self._original(row,deadline)
        if ref['kind']=='index':
            req=req or {}
            rows=self._index_rows(ref['generation'],self._owners(req,ctx),since=req.get('since'),
                until=req.get('until'),session=req.get('session') if req.get('session') is not None else row['session'] or None)
        return rows,row,state

    def _anchor_time_rows(self, generation, owners, req, ctx):
        # Locate the time anchor in SQLite, then load only its own session.
        where=['owner IN ('+','.join('?' for _ in owners)+')']
        values=list(owners)
        kinds=self._kinds(req,ctx)
        where.append('kind IN ('+','.join('?' for _ in kinds)+')'); values.extend(kinds)
        for value,clause in ((req.get('since'),'ts_epoch>=?'),(req.get('until'),'ts_epoch<?'),(req.get('session'),'session=?')):
            if value is not None:where.append(clause);values.append(value)
        if req.get('actors'):
            where.append('actor IN ('+','.join('?' for _ in req['actors'])+')');values.extend(req['actors'])
        chosen=[];moment=None
        with connect(self.catalog.generation(generation)/'index_hoka.db') as db:
            for direction,condition in (('ASC','ts_epoch>=?'),('DESC','ts_epoch<?')):
                sql='SELECT * FROM record WHERE '+' AND '.join(where+[condition])+' ORDER BY ts_epoch '+direction
                for raw in db.execute(sql,[*values,req['at']]):
                    row=dict(raw)
                    if moment is not None and row['ts_epoch']!=moment:break
                    if self._eligible(row,req,ctx,kinds=kinds):
                        chosen.append(row);moment=row['ts_epoch']
                if chosen:break
        rows={}
        for center in chosen:
            found=self._index_rows(generation,[center['owner']],session=center['session']) if center.get('session') else self._index_rows(generation,[center['owner']],record_ids=[center['record_id']])
            rows.update((r['record_id'],r) for r in found)
        return sorted(rows.values(),key=order)

    def _select(self,rows,req,ctx,base=None):
        mode=req['read_mode']
        kinds=self._kinds(req,ctx,base)
        eligible=[r for r in rows if self._eligible(r,req,ctx,kinds=kinds)]
        if mode=='range': return eligible,False,None
        if base is None:
            if not eligible: return [],False,None
            if mode=='latest': base=eligible[-1]
            else:
                later=[r for r in eligible if r['ts_epoch']>=req['at']]
                moment=later[0]['ts_epoch'] if later else eligible[-1]['ts_epoch']
                centers=[r for r in eligible if r['ts_epoch']==moment]
                if len(centers)>1: return [],False,centers
                base=centers[0]
        if not self._eligible(base,req,ctx,kinds=kinds): raise RecallError('scope_denied')
        if not base['session']: return [base],True,None
        neighbors=[r for r in rows if r['owner']==base['owner'] and r['session']==base['session']
                   and self._eligible(r,req,ctx,actors=False,kinds=kinds)]
        i=next(i for i,r in enumerate(neighbors) if r['record_id']==base['record_id'])
        chosen={r['record_id'] for r in neighbors[max(0,i-req.get('before',0)):i+req.get('after',0)+1]}
        before_minutes=req.get('before_minutes',0);after_minutes=req.get('after_minutes',0)
        if before_minutes or after_minutes:
            point=req.get('at') if req.get('at') is not None else base['ts_epoch']
            lower=point-before_minutes*60;upper=point+after_minutes*60
            chosen.update(r['record_id'] for r in neighbors if lower<=r['ts_epoch']<=upper)
        return [r for r in neighbors if r['record_id'] in chosen],False,None

    def _partial(self,generation,owners,sources=None):
        missing=[]; through={}
        with connect(self.catalog.generation(generation)/'index_hoka.db') as db:
            known={r['src']:dict(r) for r in db.execute('SELECT * FROM inventory')}
        for src,spec,path in (self.catalog.sources(owners=owners) if sources is None else sources):
            if not self.catalog.registry.source_owners[spec['source_id']]&set(owners): continue
            inv=known.get(src)
            through[src]=inv['complete_bytes'] if inv else 0
            try:
                size=path.stat().st_size
                if size>through[src]: missing.append(dict(source_id=spec['source_id'],stage='index',error_code='stale_index'))
            except OSError: missing.append(dict(source_id=spec['source_id'],stage='read',error_code='source_unreadable'))
        return missing,through

    def _scan(self,src,spec,path,end,deadline,only=None):
        rows=[]; session=path.stem; data=bytearray(); offset=0
        try:
            with path.open('rb') as stream:
                for n,raw in enumerate(stream):
                    if n%100==0: check_deadline(deadline)
                    if offset+len(raw)>end or not raw.endswith(b'\n'): break
                    data.extend(raw); at=offset; offset+=len(raw)
                    if not raw.strip(): continue
                    # Compact reads one session: skip lines that cannot belong to it before decoding.
                    if only is not None and spec['format']=='seven_field_daily':
                        needles=(only,) if isinstance(only,bytes) else only
                        if not any(token in raw for token in needles): continue
                    try:
                        if n==0 and spec['format']=='codex':
                            meta=json.loads(raw.decode('utf-8-sig'))
                            if meta.get('type')=='session_meta': session=(meta.get('payload') or {}).get('id') or session
                        normalized=decode(raw,spec,session)
                    except (ValueError,UnicodeError,KeyError,TypeError) as error:
                        raise RecallError('source_changed') from error
                    for part,r in normalized:
                        loc=dict(source_id=spec['source_id'],src=src,line_no=n,part=part,byte_start=at,byte_length=len(raw),record_sha256=sha(raw.rstrip(b'\r\n')))
                        rows.append(dict(r,kind=r.get('type','text'),locators=[loc]))
        except OSError as error: raise RecallError('source_unreadable') from error
        if spec['ownership']['mode']=='paired':
            pending={}; mapped=spec['ownership']['assistant_owners']
            for i,r in enumerate(rows):
                r['owner']=mapped.get(r.get('actor')); sid=str(r.get('session') or '')
                if r['kind']!='text': continue
                if r.get('actor') in mapped:
                    if sid in pending: rows[pending[sid]]['owner']=mapped[r['actor']]
                    pending.pop(sid,None)
                elif r.get('actor') in spec['ownership']['user_actors']: pending[sid]=i
                else: pending.pop(sid,None)
        else:
            for r in rows: r['owner']=spec['owner']
        return rows,bytes(data)

    def latest_session(self,owner,*,sources=None,deadline=None):
        from .boundary import latest_record
        found=[]
        for src,spec,path in (self.catalog.sources(owners=[owner]) if sources is None else sources):
            if spec['ownership']['mode']!='fixed' or spec['owner']!=owner or self._no_session_rows(spec):continue
            if self._outside_period(spec,path):continue
            item=latest_record(spec,path,deadline=deadline,exclusion=self.catalog.registry.exclusion)
            if item is not None:found.append((item[0],src,item[1]))
        if found:return max(found)[2]
        raise RecallError('boundary_unavailable','session')

    def _log_marks(self,log_path,kinds=('startup','clear','fork')):
        """区切りの記録(session_start.log)から kinds の行だけを (ts,session) で返す(既定 startup と clear と fork= 2026-11-05 fork も新しい会話の始まり・常駐の write_session_marks と同じ決まり・--compact は compact)。読めなければ空。"""
        from datetime import datetime
        out=[]
        skip=[str(s).lower() for s in self.catalog.registry.session_marks.get('skip_cwd_suffix',[])]
        try: text=Path(log_path).read_text(encoding='utf-8',errors='replace')
        except OSError: return out
        for raw in text.splitlines():
            try: o=json.loads(raw)
            except ValueError: continue
            if not isinstance(o,dict) or o.get('source') not in kinds or not o.get('session_id') or not o.get('ts'): continue
            if any(str(o.get('cwd') or '').lower().endswith(s) for s in skip): continue
            try: at=datetime.fromisoformat(str(o['ts']))
            except ValueError: continue
            if at.tzinfo is None: at=at.replace(tzinfo=self.catalog.registry.tz)
            out.append((at.isoformat(),str(o['session_id'])))
        return out

    def _pending_compacts(self,owner,sid,relevant,rows):
        """2026-10-22 圧縮の直後= 会話の紙に要約の行(圧縮の印)がまだ写っていない間(常駐は 5 分ごとに写す)も、区切りの記録の compact で区切る。
        まだ写っていない圧縮= そのセッションの写した最後の行より後の compact で、どの印とも 2 秒以内でない物(区切りの記録の時刻は秒に丸め・差は実測 1 秒未満)。
        2 秒以内に並ぶ compact は 1 つにまとめる。区切りの記録を持たない持ち主・写した行の無いセッションはそのまま。"""
        entry=self.catalog.registry.session_marks['owners'].get(owner)
        if not entry: return relevant
        last=max((r['ts_epoch'] for r in rows if r['owner']==owner and r['session']==sid),default=None)
        if last is None: return relevant
        known=[m['ts_epoch'] for m in relevant if m['session']==sid and m['event']=='compact']
        added=[]
        for ts,session in self._log_marks(entry['log'],kinds=('compact',)):
            at=epoch(ts)
            if session!=sid or any(abs(at-k)<=2 for k in known): continue
            added.append(dict(ts=ts,ts_epoch=at,owner=owner,session=sid,event='compact',pending=at>last)); known.append(at)
        return sorted(relevant+added,key=lambda m:m['ts_epoch']) if added else relevant

    @staticmethod
    def _no_session_rows(spec):
        """A source without boundaries and without text rows never contributes to session reads."""
        return spec['boundary']['mode']=='none' and 'text' not in spec['allowed_kinds']

    def _outside_period(self,spec,path):
        """Daily files wholly outside a source period (one-day margin) are not read (same rule as the index side)."""
        return outside_period(spec,path,self.catalog.registry.tz)

    def _external_session_marks(self,owner):
        """registry.session_marks(常駐が写した印の紙)と区切りの記録そのものから、その持ち主の印を (ts,session) で重複なく返す。
        つないでいない持ち主(紙の行が無い)は None。常駐の写しは 5 分遅れるので、区切りの記録も直に読む。"""
        entry=self.catalog.registry.session_marks['owners'].get(owner)
        if not entry: return None
        try: data=Path(entry['path']).read_bytes()
        except OSError: raise RecallError('boundary_unavailable')
        seen=set(); out=[]
        for raw in data.splitlines():
            if not raw.strip(): continue
            mark=json.loads(raw)
            if not {'ts','session','event','owner'}<=set(mark): raise RecallError('boundary_unavailable')
            if mark['owner']==owner and (mark['ts'],mark['session']) not in seen:
                seen.add((mark['ts'],mark['session'])); out.append(dict(mark,ts_epoch=epoch(mark['ts'])))
        for ts,session in self._log_marks(entry['log']):
            if (ts,session) not in seen:
                seen.add((ts,session)); out.append(dict(ts=ts,session=session,event='session',owner=owner,ts_epoch=epoch(ts)))
        return out

    def _last_text_epoch(self,owner,sources,deadline):
        from .boundary import latest_record
        found=[]
        for src,spec,path in sources:
            if spec['ownership']['mode']!='fixed' or spec['owner']!=owner or self._no_session_rows(spec):continue
            if self._outside_period(spec,path):continue
            item=latest_record(spec,path,deadline=deadline,text_only=True,exclusion=self.catalog.registry.exclusion)
            if item is not None:found.append(item[0])
        return max(found) if found else None

    def make_snapshot(self,req,context,deadline,sources=None):
        owners=self._owners(req,context); files=[]; captured=[]; all_rows=[]; marks=[]
        sources=[(src,spec,path,path.stat().st_size) for src,spec,path in
                 (self.catalog.sources(owners=owners) if sources is None else sources)
                 if self.catalog.registry.source_owners[spec['source_id']]&set(owners) and not self._outside_period(spec,path) and not self._no_session_rows(spec)]
        raw_links={s['raw_source'] for s in self.catalog.registry.sources.values() if s['raw_source']}
        owner=owners[0]; sid=req.get('session')
        if not sid: raise RecallError('boundary_unavailable')
        narrow=req['read_mode']=='compact' and bool(req.get('session'))
        def absorb(src,spec,path,end,only,keep=None):
            """一枚の紙を読んで行と印を集める。only= その文字列を含む行だけ解く(seven_field_daily)・keep= そのセッションの行だけ残す。"""
            rows,data=self._scan(src,spec,path,end,deadline,only)
            captured.append((path,data))
            files.append(dict(source_id=spec['source_id'],src=src,complete_bytes=len(data)))
            for r in rows:
                if r['owner'] not in owners: continue
                r['session']=str(r.get('session') or '')
                if keep is not None and r['session'] not in ((keep,) if isinstance(keep,str) else keep): continue
                at=epoch(r['ts'])
                if (spec['from'] and at<epoch(spec['from'])) or (spec['to'] and at>=epoch(spec['to'])): continue
                if excluded(r['text'],self.catalog.registry.exclusion): continue
                loc=r['locators'][0]
                r.update({k:loc[k] for k in ('src','line_no','part','source_id','record_sha256')})
                r['ts_epoch']=at
                r['record_id']=sha(canonical([r['owner'],r['session'],r['ts'],r['actor'],r['kind'],r['text']]).encode())
                boundary=spec['boundary']['mode']; event=None
                if boundary in ('codex_event','claude_meta'):
                    if r['kind']=='meta' and (r['text']=='context_compacted' or r['text'].startswith('This session is being continued')): event='compact'
                    if r['kind']=='event':
                        try: event=json.loads(r['text']).get('event')
                        except (ValueError,AttributeError): pass
                if event: marks.append(dict(ts_epoch=at,owner=r['owner'],session=r['session'],event=event))
                all_rows.append(r)
            if spec['boundary']['mode']=='external_marks':
                mpath=Path(spec['boundary']['path']); mend=mpath.stat().st_size
                with mpath.open('rb') as stream: mdata=stream.read(mend)
                mdata=mdata[:mdata.rfind(b'\n')+1]; captured.append((mpath,mdata))
                for raw in mdata.splitlines():
                    mark=json.loads(raw)
                    if not {'ts','session','event','owner'}<=set(mark): raise RecallError('boundary_unavailable')
                    if mark['owner'] in owners: marks.append(dict(mark,ts_epoch=epoch(mark['ts'])))
        def key(r): return (r['owner'],r['session'],r['ts'],r['actor'],r['kind'],sha(r['text'].encode()))
        def dedupe_rows(rows):
            for raw_id in raw_links:
                imported=[r for r in rows if self.catalog.registry.sources[r['source_id']]['raw_source']==raw_id]
                raw_rows=[r for r in rows if r['source_id']==raw_id]
                imported_keys={key(r) for r in imported}
                by_session={}
                for r in raw_rows:
                    if key(r) in imported_keys: by_session[(r['owner'],r['session'])]=max(by_session.get((r['owner'],r['session']),('',-1,-1)),(r['src'],r['line_no'],r['part']))
                for r in imported:
                    if (r['owner'],r['session']) not in by_session: raise RecallError('boundary_unavailable')
                rows=[r for r in rows if r['source_id']!=raw_id or key(r) in imported_keys or
                      ((r['owner'],r['session']) in by_session and (r['src'],r['line_no'],r['part'])>by_session[(r['owner'],r['session'])])]
            return rows
        def dedupe():
            nonlocal all_rows
            all_rows=dedupe_rows(all_rows)
        external=self._external_session_marks(owner) if req['read_mode']=='session_previous' else None
        pending=None; chain=None
        if external is None:
            # --compact と、印の紙につないでいない持ち主の --session。
            # 日次の記録は必要な日の分だけを読み、検索期限を守る。
            #   日次の紙(seven_field_daily の YYYY-MM-DD)は新しい日から一日ずつ、同じ日の紙を全部読んでから決め直し、区切りが決まって
            #   次に古い日が前日の余白(下の速い道の 520 行と同じ決まり)の外になった所で止める。日次でない紙は最初に全部読む。
            #   決まらないまま一番古い日まで来たら、全部読んだのと同じ決め方(断る時も同じ)。選ぶ区切りと行は全部読む形と同じ。
            from datetime import datetime
            tz=self.catalog.registry.tz
            event='session' if req['read_mode']=='session_previous' else 'compact'
            only=str(req['session']).encode() if narrow else None; keep=req['session'] if narrow else None
            dated={}; undated=[]
            for item in sources:
                day=None
                if item[1]['format']=='seven_field_daily' and len(item[2].stem)==10:
                    try: day=datetime.fromisoformat(item[2].stem).replace(tzinfo=tz).timestamp()
                    except ValueError: day=None
                if day is None: undated.append(item)
                else: dated.setdefault(day,[]).append(item)
            days=sorted(dated,reverse=True)
            outer=[]
            for mark_owner in owners:   # 2026-10-21 区切りの印の紙(registry.session_marks)= 常駐が区切りの記録から写した「新しいセッション」の印
                found=self._external_session_marks(mark_owner)
                if found: outer.extend(found)
            def decide(rows,complete):
                """今読んだ行で区切りを決める。complete=False で決まらない時は None(もっと古い日を読む)。"""
                now_sid=sid
                relevant=sorted([m for m in marks+outer if m['owner']==owner],key=lambda m:m['ts_epoch'])
                if event=='session' and sources and all(p['boundary']['mode']=='codex_event' for _,p,_,_ in sources):
                    from .codex_previous import previous_window
                    return previous_window(rows,relevant,owner,now_sid,complete)
                if event=='compact':relevant=self._pending_compacts(owner,now_sid,relevant,rows)
                candidates=[m for m in relevant if m['session']==now_sid and m['event']==event]
                n=req.get('compact_n',1) if event=='compact' else 1
                if len(candidates)<n:
                    if complete: raise RecallError('boundary_unavailable')
                    return None
                end=candidates[-n]['ts_epoch']; now_pending=end if candidates[-n].get('pending') else None
                before=[m for m in relevant if m['event']==event and m['ts_epoch']<end
                        and (m['session']!=now_sid if event=='session' else m['session']==now_sid)]
                if event=='session':
                    # 2026-10-21: 会話が 1 行も無いセッション(一覧の画面などで立っただけの物)は、前のセッションとして選ばない
                    spoken={r['session'] for r in rows if r['owner']==owner and r['kind']=='text'}
                    if req.get('latest_session'):
                        last_spoken=max((r['ts_epoch'] for r in rows if r['owner']==owner and r['kind']=='text'),default=None)
                        session_marks=[m for m in relevant if m['event']=='session']
                        if session_marks and last_spoken is not None and session_marks[-1]['ts_epoch']>last_spoken and session_marks[-1]['session']!=now_sid:
                            now_sid=session_marks[-1]['session']
                            candidates=[m for m in relevant if m['session']==now_sid and m['event']=='session']
                            end=candidates[-1]['ts_epoch']
                            before=[m for m in relevant if m['event']=='session' and m['ts_epoch']<end and m['session']!=now_sid]
                    before=[m for m in before if m['session'] in spoken]
                    if not before:
                        if complete: raise RecallError('boundary_unavailable')
                        return None
                    now_sid=before[-1]['session']; start=before[-1]['ts_epoch']
                elif before: start=before[-1]['ts_epoch']
                else:
                    if not complete: return None
                    originals=[r['ts_epoch'] for r in rows if r['owner']==owner and r['session']==now_sid and r['kind'] in context['allowed_kinds'] and r['ts_epoch']<end]
                    if not originals: raise RecallError('boundary_unavailable')
                    start=min(originals)
                return now_sid,start,end,now_pending
            for src,spec,path,size in undated:
                check_deadline(deadline)
                absorb(src,spec,path,size,only,keep)
            decision=None
            for i,day in enumerate(days):
                for src,spec,path,size in dated[day]:
                    check_deadline(deadline)
                    absorb(src,spec,path,size,only,keep)
                last=i==len(days)-1
                decision=decide(dedupe_rows(list(all_rows)),last)
                if decision is not None and (last or days[i+1]+86400<=decision[1]-86400): break
            dedupe(); marks.extend(outer)
            if not days: decision=decide(all_rows,True)
            sid,start,end,pending=decision
        else:
            # Use the last actual exchange before the new session, even after resuming an older ID.
            relevant=sorted([m for m in external if m['event']=='session'],key=lambda m:m['ts_epoch'])
            mine=[m for m in relevant if m['session']==sid]
            if not mine: raise RecallError('boundary_unavailable')
            end=mine[-1]['ts_epoch']
            if req.get('latest_session'):
                last_spoken=self._last_text_epoch(owner,[(s,p,q) for s,p,q,_ in sources],deadline)
                if last_spoken is not None and relevant[-1]['ts_epoch']>last_spoken and relevant[-1]['session']!=sid:
                    sid=relevant[-1]['session']; end=relevant[-1]['ts_epoch']
            from .claude_previous import confirmed_silent, group_sources, last_spoken
            from .session_chain import continuation_chain
            entry=self.catalog.registry.session_marks['owners'][owner]
            current_sid=sid
            openings={m['session']:m['ts_epoch'] for m in relevant if m['ts_epoch']<end and m['session']!=sid}
            forks={marked for _,marked in self._log_marks(entry['log'],kinds=('fork',))}
            chains={}
            def chain_for(session):
                if session not in chains:
                    chains[session]=continuation_chain(entry,session,openings[session],end,relevant,
                        self.catalog.registry.tz,deadline,self._continuation_cache)
                return chains[session]
            def opening_at(session,at):
                opening=openings[session]
                if session in forks and at<=opening+2:
                    # The fork hook can lag the native handoff during startup.
                    return chain_for(session)[-1]['since']
                return opening
            groups=group_sources(sources,self.catalog.registry.tz)
            scanned=set()
            last=None; candidates=set()
            for day,items in groups:
                if day is not None and day>end: continue
                for src,spec,path,size in items:
                    check_deadline(deadline)
                    absorb(src,spec,path,size,None)
                    scanned.add((src,path))
                last,candidates=last_spoken(dedupe_rows(list(all_rows)),owner,openings,end,opening_at)
                if last is not None and day is not None and last>=day:
                    break
            if len(candidates)!=1: raise RecallError('boundary_unavailable')
            sid=candidates.pop()
            # A later resume of another ID with no visible speech may still be importing.
            # Never silently return the earlier session in that situation.
            later_resumes={resumed for ts,resumed in self._log_marks(entry['log'],kinds=('resume',))
                           if resumed not in (current_sid,sid) and last<epoch(ts)<end}
            for resumed in later_resumes:
                if not confirmed_silent(entry,resumed,last,end,deadline):
                    raise RecallError('boundary_unavailable', 'resume_without_confirmed_speech')
            chain=chain_for(sid)
            floor=chain[0]['since']-86400
            sessions=tuple(s['session'] for s in chain)
            needles=tuple(s.encode() for s in sessions)
            for day,items in groups:
                if day is not None and (day>end or day+86400<=floor): continue
                for src,spec,path,size in items:
                    if (src,path) not in scanned:
                        absorb(src,spec,path,size,needles,sessions)
            all_rows=[r for r in all_rows if any(r['session']==s['session'] and s['since']<=r['ts_epoch']<s['until'] for s in chain)]
            dedupe()
            start=chain[0]['since']
            # Keep original session IDs in returned references; only the series selects the leaf.
            lineage={s['session'] for s in chain}
        if req['read_mode']=='session_previous':
            original_start=start
            lineage={s['session'] for s in chain} if chain else {sid}
            prior=[r for r in all_rows if r['owner']==owner and r['session'] in lineage and original_start<=r['ts_epoch']<end]
            known=[m for m in marks if m['owner']==owner and m['session'] in lineage and m['event']=='compact' and original_start<=m['ts_epoch']<end]
            cuts=known
            for part_sid in lineage:
                cuts=self._pending_compacts(owner,part_sid,cuts,prior)
            cuts=[m for m in cuts if m['owner']==owner and m['session'] in lineage and m['event']=='compact' and original_start<=m['ts_epoch']<end
                  and (not chain or any(m['session']==s['session'] and s['since']<=m['ts_epoch']<s['until'] for s in chain))]
            cuts.sort(key=lambda m:m['ts_epoch'])
            if cuts:
                start=cuts[-1]['ts_epoch']; pending=start if cuts[-1].get('pending') else None
            fallback=None
            plain=req.get('who','both')=='both' and not req.get('actors') and req.get('kind') in (None,['text'])
            def spoken(at):
                return any(r['kind']=='text' and not is_summary(r.get('text')) and at<=r['ts_epoch']<end for r in prior)
            if plain and pending is None and not spoken(start):
                empty_start=start
                for at in sorted({original_start}|{m['ts_epoch'] for m in cuts if not m.get('pending') and m['ts_epoch']<start},reverse=True):
                    if spoken(at):
                        start=at; fallback=empty_start; break
        merged={}
        for r in all_rows:
            rid=r['record_id']
            if rid in merged: merged[rid]['locators'].extend(r['locators'])
            else: merged[rid]=r
        snapshot=uuid.uuid4().hex
        # Validate captured byte prefixes after decoding, before committing a complete snapshot.
        for path,data in captured:
            check_deadline(deadline)
            with path.open('rb') as stream:
                if stream.read(len(data))!=data: raise RecallError('source_changed')
        with closing(self.cursors.connection()) as db:
            with db:
                db.execute('INSERT INTO snapshot VALUES (?,?,?,?,?)',(snapshot,owner,sid,canonical(files),0))
                for r in merged.values():
                    if r['owner']!=owner or (r['session'] not in lineage if chain else r['session']!=sid): continue
                    locs=sorted(r['locators'],key=lambda l:(l['src'],l['line_no'],l['part']))
                    attrs={k:r.get(k) for k in ATTRS}
                    db.execute('INSERT INTO snapshot_record VALUES (?,?,?,?,?,?,?,?)',
                        (snapshot,r['record_id'],r['ts_epoch'],locs[0]['src'],locs[0]['line_no'],locs[0]['part'],canonical(locs),canonical(attrs)))
                check_deadline(deadline)
                db.execute('UPDATE snapshot SET complete=1 WHERE id=?',(snapshot,))
        recorded=max((r['ts_epoch'] for r in all_rows if r['owner']==owner and r['session']==sid and r['ts_epoch']<end),default=None) if pending else None
        self._snapshot_details[snapshot]=dict(since=start,until=end,session=sid,cut_by=req['read_mode'],pending_mark=pending,recorded_until=recorded)
        if chain and len(chain)>1: self._snapshot_details[snapshot]['session_chain']=chain
        if req['read_mode']=='session_previous' and fallback is not None:
            self._snapshot_details[snapshot]['fallback_from']=fallback
        return snapshot

    def _response(self,state,ctx,started,rows=None,cursor=None):
        result=dict.fromkeys(RESPONSE_KEYS)
        result.update(version=3,id=None,ok=True,status='ok' if rows else 'empty',rows=rows or [],cursor=cursor,
            retrieval_status='partial' if state.get('missing_sources') else 'complete',server_id=self.catalog.registry.server_id,
            generation=state.get('generation'),resolved_time=state['resolved_time'],timezone=ctx['timezone'],
            searched_sources=state['searched_sources'],missing_sources=state.get('missing_sources',[]),
            total_records=len(state['record_ids']),returned_records=len(rows or []),has_more=cursor is not None,
            truncated=False,indexed_through=state.get('indexed_through'),elapsed_ms=int((time.time()-started)*1000),
            diagnostic_delivery_failed=False,needs_time_choice=False)
        return result

    def _page(self,state,ctx,record_id,offset,deadline,started):
        if state.get('raw'):
            from .tail import page_raw
            return page_raw(self,state,ctx,record_id or state['record_ids'][0],offset,deadline,started)
        ids=state['record_ids']; index=ids.index(record_id) if record_id is not None else 0
        size=state['request']['page_size']; request=state['effective_request']
        records=self._snapshot_rows(state['snapshot']) if state.get('snapshot') else self._index_rows(
            state['generation'],state['owners'],record_ids=ids[index:index+size],since=request.get('since'),
            until=request.get('until'),session=request.get('session'))
        lookup={r['record_id']:r for r in records}
        output=[]; budget=state['request']['chars']; series=state['series_id']
        def token(i,o): return self.cursors.encode_position(series,ids[i],o) if i<len(ids) else None
        while index<len(ids) and len(output)<size and budget>0:
            row=lookup.get(ids[index])
            if row is None or not self._eligible(row,state['effective_request'],ctx,actors=False,kinds=state['kinds']): raise RecallError('invalid_cursor')
            original=self._original(row,deadline); text=original['text']
            if offset>len(text): raise RecallError('invalid_cursor')
            take=min(budget,len(text)-offset)
            def candidate(n):
                item={k:row.get(k) for k in ('owner','actor','role','kind','ts','session','record_id')}
                item.update(ref=self._ref(row,state),rank=None,text=text[offset:offset+n],begin=offset,end=offset+n,total=len(text),boundary_unknown=state['boundary_unknown'])
                i,o=(index+1,0) if offset+n==len(text) else (index,offset+n)
                response=self._response(state,ctx,started,output+[item],token(i,o))
                measured=dict(response,id='0'*32)
                return item,i,o,len(canonical(measured).encode())
            item,new_i,new_o,length=candidate(take)
            if length>131072:
                lo,hi=0,take
                while lo<hi:
                    mid=(lo+hi+1)//2
                    if candidate(mid)[3]<=131072: lo=mid
                    else: hi=mid-1
                if lo==0 and take>0:
                    if output: break
                    raise RecallError('response_too_large')
                item,new_i,new_o,length=candidate(lo)
                if length>131072: raise RecallError('response_too_large')
            output.append(item); budget-=item['end']-item['begin']; index,offset=new_i,new_o
        check_deadline(deadline)
        response=self._response(state,ctx,started,output,token(index,offset))
        if len(canonical(dict(response,id='0'*32)).encode())>131072: raise RecallError('response_too_large')
        self.cursors.touch(series); check_deadline(deadline)
        return response

    def read(self,req,context,deadline):
        started=time.time(); ctx=copy.deepcopy(dict(context)); req=copy.deepcopy(req)
        try:
            check_deadline(deadline)
            if req.get('mode','manual')=='auto' and not ctx['auto_enabled']: raise RecallError('scope_denied')
            if req.get('ref',{}).get('kind')=='raw' if isinstance(req.get('ref'),dict) else False:
                from .tail import read_raw
                return read_raw(self,req,ctx,deadline,started)
            if req.get('cursor'):
                raw_state,raw_rid,raw_offset=self.cursors.verify(req['cursor'],ctx)
                if raw_state.get('raw'):
                    from .tail import read_raw
                    return read_raw(self,req,ctx,deadline,started)
            if req.get('cursor'):
                state,rid,offset=self.cursors.verify(req['cursor'],ctx)
                for key,value in req.get('explicit',{}).items():
                    if state['request'].get(key)!=value: raise RecallError('invalid_cursor')
                return self._page(state,ctx,rid,offset,deadline,started)
            owners=self._owners(req,ctx); snapshot=None; generation=None; base=None
            sources=list(self.catalog.sources(owners=owners))
            state=dict(owners=owners,profile_fingerprint=ctx['profile_fingerprint'],context_fingerprint=fingerprint(ctx),
                policy_fingerprint=ctx['policy_fingerprint'],request_fingerprint=fingerprint(req),request=req,
                missing_sources=[],indexed_through=None)
            mode=req['read_mode']
            if mode in ('compact','session_previous'):
                with self.cursors.guard(deadline):
                    if req['session'] is None:req['session']=self.latest_session(owners[0],sources=sources,deadline=deadline)
                    snapshot=self.make_snapshot(req,ctx,deadline,sources=sources)
                    period=self._snapshot_details.pop(snapshot)
                    effective=dict(req,**{k:period[k] for k in ('since','until','session')},read_mode='range')
                    # Snapshot already contains only verified parent/child segments.
                    if period.get('session_chain'): effective['session']=None
                    rows=self._snapshot_rows(snapshot)
                    selected,unknown,choices=self._select(rows,effective,ctx)
                    state.update(snapshot=snapshot,generation=None,effective_request=effective,resolved_time=period,
                        record_ids=[r['record_id'] for r in selected],boundary_unknown=unknown,kinds=self._kinds(effective,ctx),
                        searched_sources=sorted({r['source_id'] for r in selected}))
                    if period.get('pending_mark') is not None:   # 2026-10-22 圧縮の直後= 写した最後の行より後はまだ無い= 一部だけ(仕様書の partial)
                        state['missing_sources']=[dict(source_id=s,stage='import',error_code='not_imported') for s in (state['searched_sources'] or ['records'])]
                    state=self.cursors.create_series(state,guarded=True,deadline=deadline)
            else:
                if mode=='anchor' and req.get('ref'):
                    rows,base,saved=self._anchor_ref(req['ref'],ctx,deadline,req)
                    snapshot,generation=saved['snapshot'],saved['generation']
                else:
                    generation=self.catalog.current()[1]['generation']
                    rows=(self._anchor_time_rows(generation,owners,req,ctx) if mode=='anchor'
                          else self._index_rows(generation,owners,since=req.get('since'),until=req.get('until'),session=req.get('session')))
                selected,unknown,choices=self._select(rows,req,ctx,base)
                state.update(snapshot=snapshot,generation=generation,effective_request=req,resolved_time=dict(since=req.get('since'),until=req.get('until'),session=req.get('session')),
                    record_ids=[r['record_id'] for r in selected],boundary_unknown=unknown,kinds=self._kinds(req,ctx,base),
                    searched_sources=sorted({r['source_id'] for r in rows}))
                if generation: state['missing_sources'],state['indexed_through']=self._partial(generation,owners,sources=sources)
                state=self.cursors.create_series(state,deadline=deadline)
                if choices:
                    response=self._response(state,ctx,started)
                    response.update(status='needs_selection',choices=[self._ref(r,state) for r in choices],total_records=None)
                    return response
            return self._page(state,ctx,None,0,deadline,started)
        except RecallError as error:
            response = error_response(error.code, started)
            if error.field == 'resume_without_confirmed_speech':
                response['explain'] = {'reason': error.field}
            return response
        except OSError: return error_response('source_unreadable',started)
        except (ValueError,UnicodeError,KeyError,TypeError,sqlite3.Error): return error_response('index_failed',started)

    def close(self):
        self.cursors.close()
