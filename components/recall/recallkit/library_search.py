"""Scoped exact/semantic/tail candidates and policy ranking (protocol 3).
Adapted from source_snapshot/library/library_search.py. No automatic build.
"""
from collections import OrderedDict
import copy
from datetime import datetime
import sqlite3
import time
from zoneinfo import ZoneInfo
from .common import RecallError, RESPONSE_KEYS, canonical, check_deadline, connect, error_response, fingerprint
from .query_words import keyword_variants, fts_terms, matches
from .ranking import rank
from .time_query import resolve
from . import tail
from .library_source import Source
from .library_snapshot import Snapshot


class Search:
    def __init__(self,catalog,vectors=None,source=None):
        self.catalog=catalog; self.vectors=vectors
        self.source=source or Source(catalog)
        self.cache=OrderedDict()
        self.snapshot=Snapshot(catalog)

    def _bridge(self,row,generation,ctx,policy,deadline,missing=None):
        minutes=policy['bridge_minutes']
        if not minutes or 'text' not in ctx['allowed_kinds']:return []
        with connect(self.catalog.generation(generation)/'index_hoka.db') as db:
            db.set_progress_handler(lambda:int(time.time()>=deadline),2000)
            ids=[r[0] for r in db.execute("SELECT record_id FROM record WHERE owner=? AND kind='text' AND ts_epoch BETWEEN ? AND ? ORDER BY ABS(ts_epoch-?) ASC,ts_epoch ASC LIMIT 5",(row['owner'],row['ts_epoch']-minutes*60,row['ts_epoch']+minutes*60,row['ts_epoch']))]
        rows={r['record_id']:r for r in self.source._index_rows(generation,[row['owner']],record_ids=ids)}
        result=[]
        for rid in ids:
            try:
                if rid not in rows:raise RecallError('source_changed')
                original=self.source._original(rows[rid],deadline)
            except RecallError as error:
                if error.code not in ('source_changed','source_unreadable'):raise
                if missing is not None:missing.append(dict(source_id=row['source_id'],stage='bridge',error_code=error.code))
                continue
            state=dict(generation=generation,snapshot=None)
            result.append(dict(ref=self.source._ref(rows[rid],state),ts=rows[rid]['ts'],actor=rows[rid]['actor'],snippet=original['text'][:300]))
        return result

    def _where(self,req,ctx,period,kinds):
        owners=self.source._owners(req,ctx)
        clauses=['r.owner IN ('+','.join('?' for _ in owners)+')','r.kind IN ('+','.join('?' for _ in kinds)+')']
        args=owners+list(kinds)
        for value,clause in ((period['since'],'r.ts_epoch>=?'),(period['until'],'r.ts_epoch<?'),(req.get('session'),'r.session=?')):
            if value is not None:clauses.append(clause);args.append(value)
        if req.get('actors'):
            clauses.append('r.actor IN ('+','.join('?' for _ in req['actors'])+')'); args+=req['actors']
        who=req.get('who','both')
        if who!='both':
            cases=[]
            for spec in self.catalog.registry.sources.values():
                actors=spec['self_actors'] if who=='self' else spec['user_actors'].get(ctx['user_id'],[])
                if not actors:continue
                parts=['r.source_id=?','r.actor IN ('+','.join('?' for _ in actors)+')']
                args.extend([spec['source_id'],*actors])
                if who=='self':parts.append('r.owner=?');args.append(ctx['self_owner'])
                cases.append('('+' AND '.join(parts)+')')
            # ai= every actor that is not the user (any owner's AI side).
            if who=='ai':
                if cases:clauses.append('NOT ('+' OR '.join(cases)+')')
            else:clauses.append('('+' OR '.join(cases)+')' if cases else '0')
        shelf=req.get('heat')
        if shelf is not None:
            clauses.append('r.record_id IN (SELECT record_id FROM heat'+(')' if shelf=='all' else ' WHERE shelf=?)'))
            if shelf!='all':args.append(shelf)
        return ' AND '.join(clauses),args

    def query(self,req,context,deadline):
        started=time.time(); req=copy.deepcopy(req); ctx=copy.deepcopy(dict(context))
        try:return self._query(req,ctx,deadline,started)
        except RecallError as error:return error_response(error.code,started)
        except sqlite3.OperationalError as error:
            return error_response('timeout' if time.time()>=deadline else 'index_failed',started)
        except OSError as error:
            return error_response('timeout' if time.time()>=deadline else 'index_failed',started)
        except (ValueError,TypeError,KeyError):return error_response('index_failed',started)

    def _query(self,req,ctx,deadline,started):
        check_deadline(deadline)
        if req.get('mode','manual')=='auto' and not ctx['auto_enabled']:raise RecallError('scope_denied')
        policy=self.catalog.registry.policies[ctx['client_id']]
        if fingerprint(policy)!=ctx['policy_fingerprint']:raise RecallError('config_mismatch')
        directory,manifest=self.catalog.current(); generation=manifest['generation']
        shelf=req.get('heat');heat_filter=None
        if shelf is not None:
            if not self.catalog.has_heat(directory):raise RecallError('feature_not_enabled','heat')
            if shelf!='all' and shelf not in self.catalog.registry.heat['shelves']:raise RecallError('invalid_request','heat')
            with connect(directory/'index_hoka.db') as heat_db:
                heat_filter={r[0] for r in heat_db.execute('SELECT record_id FROM heat'+('' if shelf=='all' else ' WHERE shelf=?'),() if shelf=='all' else (shelf,))}
        period=resolve(req['query'],{k:req.get(k) for k in ('since','until')},ctx['timezone'],policy,req['now'])
        plan=keyword_variants(period['query'],policy,req.get('must',[])); plan['intent']=req.get('intent','event')
        effective=dict(req,since=period['since'],until=period['until'])
        # P10 v3.5: without a stated time or session, catalog lines of the same book count once (first kept).
        merge=period['since'] is None and period['until'] is None and not req.get('session')
        first_line={}
        def fresh(row):
            if not merge or row.get('kind')!='doc' or not row.get('session'):return True
            return first_line.setdefault(row['session'],row['record_id'])==row['record_id']
        kinds=self.source._kinds(req,ctx)
        where,args=self._where(req,ctx,period,kinds)
        sources=list(self.catalog.sources(owners=self.source._owners(req,ctx)))
        raw_rows,ends,missing,tail_partial=tail.scan(self.source,ctx,policy,generation,deadline,sources=sources,isolated={r['src'] for r in manifest.get('isolated_sources',[])})
        requested=set(self.source._owners(req,ctx))
        for item in manifest.get('isolated_sources',[]):
            spec=self.catalog.source_spec(item['src'])
            if (spec['source_id']!=item['source_id'] or spec['ownership']['mode']!='fixed' or spec['owner']!=item['owner']):
                raise RecallError('config_mismatch')
            if item['owner'] in requested:
                missing.append(dict(source_id=item['source_id'],stage='index',error_code=item['error_code']))
        stable_req={k:v for k,v in req.items() if k not in ('now','deadline_ms')}
        key=fingerprint(dict(server_id=self.catalog.registry.server_id,generation=generation,revision=manifest.get('revision',0),
            profile_fingerprint=ctx['profile_fingerprint'],policy_fingerprint=ctx['policy_fingerprint'],
            request=stable_req,resolved_time=period['resolved_time'],tail_ends=ends,isolation=missing,borrowed=[Snapshot._key(p) for p in sorted({spec['legacy_vector_db'] for spec in self.catalog.registry.sources.values() if spec['vector_group']=='main' and self.catalog.registry.source_owners[spec['source_id']]&requested})]))
        cached=self.cache.get(key)
        if cached and time.time()-cached[0]<60:
            try:
                value=copy.deepcopy(cached[1])
                indexed=[r for r in value['rows'] if r['ref']['kind']!='raw']
                bridges=[b for r in value['rows'] for b in r.get('bridge',[])]
                originals={r['record_id']:r for r in self.source._index_rows(generation,self.source._owners(req,ctx),record_ids=[r['record_id'] for r in indexed]+[b['ref']['record_id'] for b in bridges])}
                for bridge in bridges:
                    original=originals.get(bridge['ref']['record_id'])
                    if original is None:raise RecallError('source_changed')
                    self.source._original(original,deadline)
                for row in value['rows']:
                    if row['ref']['kind']=='raw':tail.anchor(self.source,row['ref'],ctx,deadline)
                    else:
                        original=originals.get(row['record_id'])
                        if original is None:raise RecallError('source_changed')
                        self.source._original(original,deadline)
                check_deadline(deadline);value['elapsed_ms']=int((time.time()-started)*1000)
                return value
            except RecallError as error:
                if error.code not in ('source_changed','source_unreadable'):raise
                self.cache.pop(key,None)
        window=period['time_window']; tz=ZoneInfo(ctx['timezone'])
        def valid(row):
            if not self.source._eligible(row,effective,ctx,kinds=kinds):return False
            if window and not window[0]<=datetime.fromtimestamp(row['ts_epoch'],tz).hour<window[1]:return False
            return words_ok(row)
        def words_ok(row):
            if any(matches(row['text'],word) for word in req.get('exclude',[])):return False
            return all(matches(row['text'],word) for word in plan['must'])
        def lexical(row,partial=False):
            groups=plan['variants']
            return (not groups) or any((any if partial else all)(matches(row['text'],t) for t in group) for group in groups)
        truncated=False; columns={}
        with connect(directory/'index_hoka.db') as db:
            sql_deadline=deadline
            db.set_progress_handler(lambda:int(time.time()>=sql_deadline),2000)
            strict=[]; partial=[]
            for any_term in (False,True):
                if any_term and len(strict)>=req.get('limit',6):break
                # Full-text candidate ranking comes from the existing bigram index.
                queries=[fts_terms(g,any_term) for g in plan['variants']]
                match=' OR '.join('('+q+')' for q in queries if q)
                single=any(len(t)==1 for g in plan['variants'] for t in g)
                if match and not single:
                    sql='SELECT r.* FROM fts JOIN record r ON r.record_id=fts.record_id WHERE '+where+' AND fts MATCH ? ORDER BY fts.rank,r.ts_epoch DESC,r.record_id'
                    values=[*args,match]
                else:
                    sql='SELECT r.* FROM record r WHERE '+where+' ORDER BY r.ts_epoch DESC,r.record_id';values=args
                target=partial if any_term else strict; seen={r['record_id'] for r in strict}
                for raw in db.execute(sql,values):
                    check_deadline(deadline); row=dict(raw)
                    if row['record_id'] in seen or not valid(row) or not lexical(row,any_term) or not fresh(row):continue
                    if len(target)>=68:truncated=True;break
                    target.append(row);seen.add(row['record_id'])
            columns['strict']=strict
            if partial:columns['partial']=partial
            semantic='disabled' if not self.catalog.registry.model['enabled'] else 'skipped'
            want=req.get('semantic_mode',policy['semantic_mode'])=='always' or len(strict)<req.get('limit',6)
            if want and self.catalog.registry.model['enabled']:
                semantic_deadline=deadline-.3;sql_deadline=semantic_deadline
                semantic_columns={};semantic_truncated=False;vector_distances={}
                try:
                    owners=self.source._owners(req,ctx)
                    legacy_paths={spec['legacy_vector_db'] for spec in self.catalog.registry.sources.values()
                                  if spec['vector_group']=='main' and self.catalog.registry.source_owners[spec['source_id']]&set(owners)}
                    snap=self.snapshot.ready(generation,directory,legacy_paths,wait_until=semantic_deadline)
                    if snap is None:raise RecallError('timeout')
                    if snap.error:raise RecallError(snap.error)
                    who=req.get('who','both')
                    positions=snap.eligible(owners,kinds,period['since'],period['until'],req.get('session'),
                                            req.get('actors'),'both' if who=='ai' else who,ctx,window,ctx['timezone'])
                    if heat_filter is not None:
                        positions=positions[[snap.bundle.layer.ids[int(i)] in heat_filter for i in positions]]
                    semantic='empty' if len(positions)==0 else 'done'
                    if len(positions):
                        if self.vectors is None:raise RecallError('encoder_unavailable')
                        check_deadline(semantic_deadline)
                        vector_columns=self.vectors.search(snap,positions,req['query'],semantic_deadline,missing=missing)
                        check_deadline(semantic_deadline)
                        for name,rows in vector_columns.items():
                            ids=[r['record_id'] for r in rows[:68]]
                            full={r['record_id']:dict(r) for r in db.execute('SELECT r.* FROM record r WHERE record_id IN ('+','.join('?' for _ in ids)+')',ids)} if ids else {}
                            for vector_row in rows[:68]:
                                rid=vector_row['record_id']
                                if 'distance' in vector_row:
                                    vector_distances[rid]=min(vector_distances.get(rid,float('inf')),vector_row['distance'])
                                    full[rid]['distance']=vector_distances[rid]
                            candidates=[full[rid] for rid in ids if valid(full[rid])
                                        and (who!='ai' or self.source._eligible(full[rid],effective,ctx,kinds=kinds)) and fresh(full[rid])]
                            semantic_columns['vector:'+name]=candidates
                            if len(rows)>=68 or len(candidates)<len(ids):semantic_truncated=True
                    check_deadline(semantic_deadline)
                except RecallError as error:
                    if error.code!='timeout':raise
                    semantic='timeout'
                except (sqlite3.OperationalError,TimeoutError):
                    if time.time()<semantic_deadline:raise
                    semantic='timeout'
                else:
                    for group in semantic_columns.values():
                        for row in group:
                            if row['record_id'] in vector_distances:row['distance']=vector_distances[row['record_id']]
                    columns.update(semantic_columns);truncated=truncated or semantic_truncated
                finally:
                    sql_deadline=deadline
            heat_ids=frozenset()
            if self.catalog.has_heat(directory):
                ids=list({r['record_id'] for rows in columns.values() for r in rows})
                heat_ids=set()
                for offset in range(0,len(ids),500):
                    check_deadline(deadline);chunk=ids[offset:offset+500]
                    sql='SELECT record_id FROM heat WHERE record_id IN ('+','.join('?' for _ in chunk)+')'
                    values=chunk
                    if shelf is not None and shelf!='all':sql+=' AND shelf=?';values=[*chunk,shelf]
                    heat_ids.update(r[0] for r in db.execute(sql,values))
        index_ids={r['record_id'] for group in columns.values() for r in group}
        raw_candidates=[r for r in raw_rows if heat_filter is None and r['record_id'] not in index_ids and valid(r) and lexical(r,True) and fresh(r)]
        raw_candidates.sort(key=lambda r:(-r['ts_epoch'],r['record_id']))
        if len(raw_candidates)>68:truncated=True
        columns['tail']=raw_candidates[:68]
        raw_refs=tail.register(self.source,columns['tail'],req,ctx,generation,deadline)
        ranked=rank(columns,plan,policy,req['now'],heat_ids=heat_ids) if heat_ids else rank(columns,plan,policy,req['now'])
        def ref(row):
            if row['record_id'] in raw_refs:return raw_refs[row['record_id']]
            return dict(kind='index',version=3,server_id=self.catalog.registry.server_id,generation=generation,
                        **{k:row[k] for k in ('record_id','source_id','src','line_no','part','record_sha256')})
        limit=req.get('limit',6);owners=self.source._owners(req,ctx)
        selected=[];rejected=set();position=0
        # Verify originals only until the requested rows are filled, as before the isolation fix.
        # Later candidates stay unverified for choices/timeline (unchanged); rejected ones are removed.
        while len(selected)<limit and position<len(ranked):
            chunk=ranked[position:position+limit-len(selected)];position+=len(chunk)
            originals={r['record_id']:r for r in self.source._index_rows(generation,owners,record_ids=[r['record_id'] for r in chunk if r['record_id'] not in raw_refs])}
            verified=set();by_source={}
            for row in originals.values():by_source.setdefault(row['src'],[]).append(row)
            for group in by_source.values():
                try:verified.update(self.source._originals(group,deadline))
                except RecallError as error:
                    if error.code not in ('source_changed','source_unreadable'):raise
                    # Only an affected group needs the individual rejection path below.
            # Healthy candidate groups open each source once, not once per ranked row.
            for row in chunk:
                try:
                    if row['record_id'] in raw_refs:tail.anchor(self.source,raw_refs[row['record_id']],ctx,deadline)
                    else:
                        original=originals.get(row['record_id'])
                        if original is None:raise RecallError('source_changed')
                        if row['record_id'] not in verified:self.source._original(original,deadline)
                except RecallError as error:
                    if error.code not in ('source_changed','source_unreadable'):raise
                    rejected.add(row['record_id'])
                    missing.append(dict(source_id=row['source_id'],stage='original',error_code=error.code))
                    continue
                selected.append(row)
        ranked=[r for r in ranked if r['record_id'] not in rejected]
        output=[]
        for r in selected:
            item={k:r[k] for k in ('owner','actor','role','kind','ts','session','record_id','rank')}
            item.update(ref=ref(r),snippet=r['text'][:300],boundary_unknown=not bool(r['session']),
                        check=not any(c in r['explain']['column_ranks'] for c in ('strict','partial','tail'))
                              and r.get('distance') is not None and r['distance']>policy['ranking']['check_distance'])
            if r['kind']=='doc':item['bridge']=self._bridge(r,generation,ctx,policy,deadline,missing)
            if req.get('explain'):item['explain']=r['explain']
            output.append(item)
        choices=[]
        cfg=policy['ranking']
        if period['since'] is None and ranked and ranked[0]['score']>0:
            top=ranked[0]['score']
            close=[r for r in ranked if (top-r['score']<=cfg['choice_margin'] if cfg['method']=='points' else (top-r['score'])/top<=cfg['choice_relative_margin'])]
            days={datetime.fromtimestamp(r['ts_epoch'],tz).date().isoformat() for r in close}
            if len(days)>1:choices=sorted(days)
        timeline=None
        if req.get('timeline'):
            days={}; months={}
            for r in ranked:
                day=datetime.fromtimestamp(r['ts_epoch'],tz).date().isoformat()
                days.setdefault(day,[]).append(r);months[day[:7]]=months.get(day[:7],0)+1
            timeline=dict(days=[dict(date=d,count=len(rs),refs=[ref(r) for r in rs[:6]]) for d,rs in sorted(days.items())],
                          months=[dict(month=m,count=n) for m,n in sorted(months.items())])
        missing=list({canonical(item):item for item in missing}.values())
        value=dict.fromkeys(RESPONSE_KEYS)
        value.update(version=3,id=None,ok=True,status='needs_selection' if choices else 'ok' if output else 'empty',error_code=None,
            rows=output,cursor=None,retrieval_status='partial' if missing or semantic=='timeout' else 'complete',
            server_id=self.catalog.registry.server_id,generation=generation,resolved_time=period['resolved_time'],timezone=ctx['timezone'],
            searched_sources=sorted({spec['source_id'] for _,spec,_ in sources
                                     if self.catalog.registry.source_owners[spec['source_id']]&set(self.source._owners(req,ctx))}),
            missing_sources=missing,semantic_status=semantic,tail_status='partial' if tail_partial else 'done' if ends else 'empty' if policy['tail']['enabled'] else 'disabled',
            candidate_count=len(ranked),selected_count=len(output),returned_records=len(output),has_more=False,truncated=truncated,
            elapsed_ms=int((time.time()-started)*1000),diagnostic_delivery_failed=False,needs_time_choice=bool(choices),choices=choices,
            explain=dict(terms=plan['terms'],dropped_terms=plan['dropped_terms'],resolved_time=period['resolved_time']) if req.get('explain') else None,
            timeline=timeline)
        check_deadline(deadline)
        if len(canonical(value).encode())>131072:raise RecallError('response_too_large')
        if value['retrieval_status']=='complete' and value['status'] in ('ok','empty','needs_selection'):
            self.cache[key]=(time.time(),copy.deepcopy(value))
            if len(self.cache)>256:self.cache.popitem(last=False)
        return value
