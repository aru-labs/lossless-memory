"""Generation and legacy-main read-only memory layers (design13, P7 round4).
No model, source-log parsing, automatic build or Service lock acquisition.
"""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import sys
import threading
import time
from zoneinfo import ZoneInfo
import numpy as np
from .common import RecallError, canonical, connect

FIELDS=('owner','kind','actor','source_id','session')


def matrix(blobs,dim):
    if blobs and {len(b) for b in blobs}!={dim*4}:raise RecallError('index_model_mismatch')
    value=np.frombuffer(b''.join(blobs),dtype='<f4').reshape(len(blobs),dim)
    if not np.isfinite(value).all():raise RecallError('index_model_mismatch')
    value.flags.writeable=False
    return value


class Generation:
    def __init__(self,catalog,generation,directory,revision=0):
        self.generation=generation;self.revision=revision;self.error=None;self.loaded=time.time()   # revision= 差分で足した版(2026-10-21)
        self.ids=[];self.src=[];self.main_text={};self.main_path={};self.symbols={k:{} for k in FIELDS}
        values={k:[] for k in FIELDS};epochs=[];lines=[];groups=[];specs={}
        with connect(directory/'index_hoka.db') as db:
            for raw in db.execute('SELECT rowid,record_id,owner,kind,actor,source_id,session,ts_epoch,src,line_no,text FROM record ORDER BY rowid'):
                pos=len(self.ids);src=raw['src']
                if src not in specs:specs[src]=catalog.source_spec(src)
                spec=specs[src];group={'none':0,'hoka':1,'main':2}[spec['vector_group']]
                self.ids.append(raw['record_id']);self.src.append(src);epochs.append(raw['ts_epoch']);lines.append(raw['line_no']);groups.append(group)
                for name in FIELDS:
                    table=self.symbols[name];value=raw[name]
                    if value not in table:table[value]=len(table)
                    values[name].append(table[value])
                if group==2:self.main_text[pos]=raw['text'];self.main_path[pos]=spec['legacy_vector_db']
        self.codes={name:np.asarray(v,dtype=np.int32) for name,v in values.items()}
        self.strings={name:list(table) for name,table in self.symbols.items()}
        self.ts=np.asarray(epochs,dtype=np.float64);self.line_no=np.asarray(lines,dtype=np.int64)
        self.group=np.asarray(groups,dtype=np.int8);self._hours={};self._hours_lock=threading.Lock()
        self.main_path_ids={path:i for i,path in enumerate(sorted(set(self.main_path.values())))}
        self.main_path_codes=np.full(len(self.ids),-1,dtype=np.int32)
        for pos,path in self.main_path.items():self.main_path_codes[pos]=self.main_path_ids[path]
        self.main_path_codes.flags.writeable=False
        path=directory/'vector_hoka.db' 
        if not path.is_file():raise RecallError('semantic_index_unavailable')
        with connect(path) as db:rows=db.execute('SELECT rowid,record_id,vector FROM embedding ORDER BY rowid').fetchall()
        self.hoka_matrix=matrix([r['vector'] for r in rows],catalog.registry.model['dim'])
        lookup={r['record_id']:i for i,r in enumerate(rows)}
        self.hoka_pos=np.asarray([lookup.get(rid,-1) if self.group[i]==1 else -1 for i,rid in enumerate(self.ids)],dtype=np.int32)
        for array in [*self.codes.values(),self.ts,self.line_no,self.group,self.hoka_pos]:array.flags.writeable=False
        self.rows=len(self.ids);self.bytes=self.hoka_matrix.nbytes+sum(v.nbytes for v in self.codes.values())+self.ts.nbytes+self.line_no.nbytes+self.group.nbytes+self.hoka_pos.nbytes+self.main_path_codes.nbytes

    def hours(self,tz_name):
        with self._hours_lock:
            if tz_name not in self._hours:
                tz=ZoneInfo(tz_name)
                value=np.fromiter((datetime.fromtimestamp(x,tz).hour for x in self.ts),dtype=np.int8,count=len(self.ts))
                value.flags.writeable=False;self._hours[tz_name]=value
            return self._hours[tz_name]

    def row(self,pos):
        pos=int(pos)
        out=dict(record_id=self.ids[pos],src=self.src[pos],ts_epoch=float(self.ts[pos]),line_no=int(self.line_no[pos]))
        out.update({name:self.strings[name][self.codes[name][pos]] for name in FIELDS})
        if pos in self.main_text:out['text']=self.main_text[pos]
        return out

    def eligible(self,owners,kinds,since,until,session,actors,who,ctx,window,tz_name,registry):
        def member(name,items):
            symbols=self.symbols[name]
            return np.isin(self.codes[name],[symbols[x] for x in items if x in symbols])
        mask=member('owner',owners)&member('kind',kinds)
        if since is not None:mask&=self.ts>=since
        if until is not None:mask&=self.ts<until
        if session is not None:mask&=member('session',[session])
        if actors:mask&=member('actor',actors)
        if who!='both':
            allowed=np.zeros(len(self.ids),dtype=np.bool_)
            for spec in registry.sources.values():
                wanted=spec['self_actors'] if who=='self' else spec['user_actors'].get(ctx['user_id'],[])
                if not wanted:continue
                part=member('source_id',[spec['source_id']])&member('actor',wanted)
                if who=='self':part&=member('owner',[ctx['self_owner']])
                allowed|=part
            mask&=allowed
        if window:
            hours=self.hours(tz_name);mask&=(hours>=window[0])&(hours<window[1])
        return np.flatnonzero(mask).astype(np.int64,copy=False)


class Main:
    def __init__(self,key,dim):
        self.key=key;self.error=None;self.loaded=time.time()
        import sqlite_vec
        with connect(key[0]) as db:
            db.enable_load_extension(True);sqlite_vec.load(db);db.enable_load_extension(False)
            meta=db.execute('SELECT rowid,src_day,line_no,text,session FROM meta ORDER BY rowid').fetchall()
            vectors={r['rowid']:r['embedding'] for r in db.execute('SELECT rowid,embedding FROM vec')}
        joined=[r for r in meta if r['rowid'] in vectors]
        self.matrix=matrix([vectors[r['rowid']] for r in joined],dim)
        self.lookup={(r['src_day'],r['line_no']):i for i,r in enumerate(joined)}
        self.text=[r['text'] for r in joined];self.session=[str(r['session'] or '') for r in joined]
        self.rows=len(joined);self.bytes=self.matrix.nbytes


class Bundle:
    def __init__(self,generation,mains,registry):
        self.layer=generation;self.mains=mains;self.registry=registry;self.main_pos={};self.main_ok={}
        if generation.error:return
        for path,main in mains.items():
            if main.error:continue
            positions=np.full(generation.rows,-1,dtype=np.int32);okay=np.ones(generation.rows,dtype=np.bool_)
            for i,wanted_path in generation.main_path.items():
                if wanted_path!=path:continue
                pos=main.lookup.get((generation.src[i],int(generation.line_no[i])),-1);positions[i]=pos
                if pos>=0:okay[i]=(main.text[pos]==generation.main_text[i] and main.session[pos]==generation.strings['session'][generation.codes['session'][i]])
            positions.flags.writeable=False;okay.flags.writeable=False
            self.main_pos[path]=positions;self.main_ok[path]=okay

    def eligible(self,owners,kinds,since,until,session,actors,who,ctx,window,tz_name):
        return self.layer.eligible(owners,kinds,since,until,session,actors,who,ctx,window,tz_name,self.registry)

    def row(self,pos):return self.layer.row(pos)
    def hours(self,tz_name):return self.layer.hours(tz_name)


class Ready:
    """A request-local view; layer storage is shared and replaced atomically."""
    def __init__(self,bundle,paths):
        self.bundle=bundle;g=bundle.layer
        self.error=g.error
        self.unavailable_paths={p:bundle.mains[p].error for p in paths if bundle.mains[p].error}
        paths=set(paths)-set(self.unavailable_paths)
        if self.error:return
        self.hoka_pos=g.hoka_pos;self.hoka_matrix=g.hoka_matrix
        self.main_pos={p:bundle.main_pos[p] for p in paths};self.main_ok={p:bundle.main_ok[p] for p in paths}
        self.main_matrix={p:bundle.mains[p].matrix for p in paths}
        self.matrix_bytes=g.hoka_matrix.nbytes+sum(m.matrix.nbytes for m in bundle.mains.values() if not m.error)
        self.rows=g.rows

    def eligible(self,*args):return self.bundle.eligible(*args)
    def row(self,pos):return self.bundle.row(pos)
    def hours(self,tz_name):return self.bundle.hours(tz_name)


class Snapshot:
    def __init__(self,catalog):
        self.catalog=catalog;self.condition=threading.Condition();self._bundle=None;self._target=None;self._thread=None

    @staticmethod
    def _key(path):
        try:
            stat=Path(path).stat();return (path,stat.st_size,stat.st_mtime_ns)
        except OSError:return (path,None,None)

    @staticmethod
    def _retry(layer):return layer.error is not None and time.time()-layer.loaded>=60

    def _valid(self,bundle,target):
        if bundle is None or bundle.layer.generation!=target[0] or getattr(bundle.layer,'revision',0)!=target[3] or self._retry(bundle.layer):return False
        return all(path in bundle.mains and bundle.mains[path].key==key and not self._retry(bundle.mains[path]) for path,key in target[2].items())

    def refresh(self):
        try:directory,manifest=self.catalog.current()
        except RecallError as error:
            if error.code=='index_not_ready':return
            raise
        paths={s['legacy_vector_db'] for s in self.catalog.registry.sources.values() if s['vector_group']=='main'}
        target=(manifest['generation'],directory,{p:self._key(p) for p in paths},int(manifest.get('revision',0) or 0))
        with self.condition:
            self._target=target
            if self._valid(self._bundle,target):return
            if self._thread is None or not self._thread.is_alive():
                self._thread=threading.Thread(target=self._load,daemon=True,name='recall-snapshot');self._thread.start()

    def _read(self,loader,*,generation=None,path=None,key=None,revision=0):
        start=time.perf_counter()
        try:layer=loader()
        except RecallError as error:layer=SimpleNamespace(error=error.code,loaded=time.time(),generation=generation,revision=revision,key=key,rows=0,bytes=0)
        except (OSError,sqlite3.Error):layer=SimpleNamespace(error='index_failed',loaded=time.time(),generation=generation,revision=revision,key=key,rows=0,bytes=0)
        print(canonical(dict(stage='snapshot',generation=generation,revision=revision,path=path,rows=layer.rows,bytes=layer.bytes,elapsed_ms=(time.perf_counter()-start)*1000,error=layer.error)),file=sys.stderr)
        return layer

    def _load(self):
        while True:
            with self.condition:target=self._target;old=self._bundle
            generation,directory,keys,revision=target
            if old and old.layer.generation==generation and getattr(old.layer,'revision',0)==revision and not self._retry(old.layer):g=old.layer
            else:g=self._read(lambda:Generation(self.catalog,generation,directory,revision),generation=generation,revision=revision)
            mains={}
            for path,key in keys.items():
                prior=old.mains.get(path) if old else None
                mains[path]=prior if prior and prior.key==key and not self._retry(prior) else self._read(lambda p=path,k=key:Main(k,self.catalog.registry.model['dim']),path=path,key=key)
            bundle=Bundle(g,mains,self.catalog.registry)
            with self.condition:
                self._bundle=bundle;self.condition.notify_all()
                if self._target==target:
                    self._thread=None
                    return

    def ready(self,generation,directory,legacy_paths,wait_until):
        self.refresh();paths=set(legacy_paths)
        with self.condition:
            while True:
                bundle=self._bundle;target=self._target
                if bundle and bundle.layer.generation==generation and (target is None or getattr(bundle.layer,'revision',0)==target[3]) and not self._retry(bundle.layer):
                    okay=all(p in bundle.mains and target and p in target[2] and bundle.mains[p].key==target[2][p] and not self._retry(bundle.mains[p]) for p in paths)
                    if okay:return Ready(bundle,paths)
                left=wait_until-time.time()
                if left<=0:return None
                self.condition.wait(min(.05,left))
