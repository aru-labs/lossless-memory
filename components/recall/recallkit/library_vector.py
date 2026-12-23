"""Existing shared-library batching/ranking, with explicit model and source groups."""
import math
import re
from pathlib import Path
import sqlite3
import struct
import threading
import time
from .common import (RecallError, check_deadline, connect, sha, fields, checked_path)


def pack(values):
    return struct.pack('<%df' % len(values), *values)


class Vectors:
    def __init__(self, catalog, encoder=None):
        self.catalog, self.shared = catalog, encoder
        self.settings = catalog.registry.model
        self.model = None
        self.condition = threading.Condition()
        self.busy, self.query_waiters = False, 0

    def model_path(self):
        """Offline with a cached snapshot: pass the snapshot directory so nothing is looked up remotely."""
        s = self.settings
        if s['offline'] and s['cache_dir'] and s['revision']:
            snapshot = Path(s['cache_dir']) / ('models--' + s['id'].replace('/', '--')) / 'snapshots' / s['revision']
            if snapshot.is_dir():
                return str(snapshot)
        return s['id']

    def encode(self, texts, query=False, deadline=None):
        if not self.settings['enabled']:
            raise RecallError('semantic_disabled')
        with self.condition:
            if query: self.query_waiters += 1
            try:
                while self.busy or (not query and self.query_waiters):
                    if deadline: check_deadline(deadline)
                    self.condition.wait(.05)
                if deadline: check_deadline(deadline)
                self.busy = True
            finally:
                if query: self.query_waiters -= 1
        try:
            prefix = self.settings['query_prefix' if query else 'passage_prefix']
            payload = [prefix + text for text in texts]
            if self.shared:
                result = self.shared(payload, deadline=deadline, query=query,
                                     batch_size=self.settings['batch_size'])
            elif self.settings['encoder_adapter'] == 'shared':
                raise RecallError('encoder_unavailable')
            else:
                if self.model is None:
                    from sentence_transformers import SentenceTransformer
                    path = self.model_path()
                    if path != self.settings['id']:
                        self.model = SentenceTransformer(path, device=self.settings['device'], local_files_only=True)
                    else:
                        self.model = SentenceTransformer(self.settings['id'],
                            revision=self.settings['revision'], device=self.settings['device'],
                            cache_folder=self.settings['cache_dir'], local_files_only=self.settings['offline'])
                result = self.model.encode(payload, normalize_embeddings=True,
                                           batch_size=self.settings['batch_size'])
            if deadline: check_deadline(deadline)
            return result
        finally:
            with self.condition:
                self.busy = False; self.condition.notify_all()

    def inputs(self, records, only=None):
        """Reproduce the old same-session-v2 text without reparsing source JSON. only={(owner,session),...} は差分で足す時(その会話だけ)。"""
        if only is None:
            rows=[dict(r) for r in records.execute("SELECT * FROM record WHERE kind IN ('text','action','doc') ORDER BY owner,session,ts_epoch,src,line_no")]
        else:
            rows=[]
            for owner,session in sorted(only):
                rows+=[dict(r) for r in records.execute("SELECT * FROM record WHERE kind IN ('text','action','doc') AND owner=? AND session=? ORDER BY ts_epoch,src,line_no",(owner,session))]
        groups={}
        for row in rows:
            spec=self.catalog.source_spec(row['src'])
            if spec['vector_group']=='hoka':
                if spec['context']!='same-session-v2': raise RecallError('index_model_mismatch')
                groups.setdefault((row['owner'],row['session']),[]).append(row)
        result={}
        for group in groups.values():
            texts=[r for r in group if r['kind']=='text']
            positions={r['record_id']:i for i,r in enumerate(texts)}
            for row in group:
                if row['kind']=='doc':
                    result[row['record_id']]=row['text'][:1600];continue
                i=positions.get(row['record_id']); pieces=[]
                if row['session'] and i is not None and i>0: pieces.append(texts[i-1]['text'][:400])
                pieces.append(row['text'][:1600])
                if row['session'] and i is not None and i+1<len(texts): pieces.append(texts[i+1]['text'][:400])
                result[row['record_id']]='\n'.join(pieces)
        return result

    def _verify_migration(self, previous, inputs, migration):
        model=migration['value']['model']; old=migration['manifest']
        keys=('id','dim','revision','query_prefix','passage_prefix','context','files')
        fields(model,keys,keys)
        for key,old_key in (('id','model'),('dim','dim'),('context','context_version')):
            if model[key]!=old.get(old_key): raise RecallError('migration_required','model.'+key)
        for key in ('id','dim','revision','query_prefix','passage_prefix'):
            if model[key]!=self.settings[key]: raise RecallError('migration_required','model.'+key)
        if (type(model['dim']) is not int or not isinstance(model['revision'],str) or not model['revision']
                or model['context']!='same-session-v2' or not isinstance(model['files'],list) or not model['files']):
            raise RecallError('migration_required','model')
        seen=set()
        for entry in model['files']:
            fields(entry,('path','sha256'),('path','sha256'))
            if not isinstance(entry['sha256'],str) or not re.fullmatch('[a-fA-F0-9]{64}',entry['sha256']):
                raise RecallError('migration_required','model.files')
            path=checked_path(entry['path'],migration['parent'])
            if path in seen or sha(path.read_bytes())!=entry['sha256'].lower():
                raise RecallError('migration_required','model.files')
            seen.add(path)
        samples=previous.execute('SELECT * FROM embedding ORDER BY record_id LIMIT 8').fetchall()
        for row in samples:
            text=inputs.get(row['record_id'])
            if text is None or sha(('e5|same-session-v2|'+text).encode())!=row['input_hash']:
                raise RecallError('migration_required','input_hash')
        if samples:
            encoded=self.encode([inputs[r['record_id']] for r in samples])
            if len(encoded)!=len(samples): raise RecallError('migration_required','encoder')
            for row,value in zip(samples,encoded):
                value=value.tolist() if hasattr(value,'tolist') else list(value)
                if len(row['vector'])!=self.settings['dim']*4 or len(value)!=self.settings['dim']:
                    raise RecallError('migration_required','vector')
                saved=struct.unpack('<%df'%self.settings['dim'],row['vector'])
                if not all(math.isfinite(x) for x in (*saved,*value)):
                    raise RecallError('migration_required','vector')
                norm=math.sqrt(sum(x*x for x in saved)*sum(x*x for x in value))
                if not norm or sum(a*b for a,b in zip(saved,value))/norm<.999:
                    raise RecallError('migration_required','prefix')
        return len(samples)

    def build(self, directory, records, old_manifest, deadline=None):
        migration=self.catalog._migration
        previous=None; db=None
        counts=dict(vector_indexed=0,vectors_reused=0,vectors_encoded=0,
                    main_vectors_encoded=0,embed_failed=0,verify_encode=0)
        try:
            inputs=self.inputs(records)
            if migration:
                path=migration['directory']/'vector_hoka.db'
                if not path.is_file(): raise RecallError('migration_required','vector_file')
                previous=connect(path)
                counts['verify_encode']=self._verify_migration(previous,inputs,migration)
            else:
                try:
                    old,manifest=self.catalog.current()
                    path=old/'vector_hoka.db'
                    if path.exists():
                        if manifest.get('model_fingerprint')!=self.catalog.registry.model_hash:
                            raise RecallError('index_model_mismatch')
                        previous=connect(path)
                except RecallError as error:
                    if error.code!='index_not_ready': raise
            db=sqlite3.connect(directory/'vector_hoka.db')
            db.execute('CREATE TABLE embedding(record_id TEXT PRIMARY KEY,input_hash TEXT,vector BLOB)')
            pending=[]
            allow_legacy=bool(migration or old_manifest.get('legacy_input_hashes'))
            for rid,text in inputs.items():
                if deadline: check_deadline(deadline)
                key=sha((self.catalog.registry.model_hash+'|same-session-v2|'+text).encode())
                old_key=sha(('e5|same-session-v2|'+text).encode())
                cached=previous.execute('SELECT input_hash,vector FROM embedding WHERE record_id=?',(rid,)).fetchone() if previous else None
                if cached and (cached['input_hash']==key or (allow_legacy and cached['input_hash']==old_key)):
                    if len(cached['vector'])!=self.settings['dim']*4: raise RecallError('index_model_mismatch')
                    db.execute('INSERT INTO embedding VALUES (?,?,?)',(rid,cached['input_hash'],cached['vector']))
                    counts['vectors_reused']+=1
                elif migration:
                    raise RecallError('migration_required','input_hash')
                elif self.settings['enabled']:
                    pending.append((rid,key,text))
            if migration and previous.execute('SELECT COUNT(*) FROM embedding').fetchone()[0]!=counts['vectors_reused']:
                raise RecallError('migration_required','vector_coverage')
            batch=self.settings['batch_size']; offset=0
            while offset<len(pending):
                if deadline: check_deadline(deadline)
                chunk=pending[offset:offset+batch]
                try:
                    values=self.encode([r[2] for r in chunk],deadline=deadline)
                except RecallError: raise
                except Exception as error:
                    if 'out of memory' in str(error).lower() and batch>1:
                        batch//=2; continue
                    raise RecallError('index_failed','embedding') from error
                if len(values)!=len(chunk): raise RecallError('index_model_mismatch')
                for (rid,key,_),value in zip(chunk,values):
                    value=value.tolist() if hasattr(value,'tolist') else value
                    if len(value)!=self.settings['dim'] or not all(math.isfinite(x) for x in value):
                        raise RecallError('index_model_mismatch')
                    db.execute('INSERT INTO embedding VALUES (?,?,?)',(rid,key,pack(value)))
                counts['vectors_encoded']+=len(chunk); offset+=len(chunk)
            if deadline: check_deadline(deadline)
            counts['vector_indexed']=db.execute('SELECT COUNT(*) FROM embedding').fetchone()[0]
            db.commit()
            return counts
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,RecallError) as error:
            if migration:
                if isinstance(error,RecallError) and error.code=='migration_required': raise
                raise RecallError('migration_required','model_verification') from error
            raise
        finally:
            if db: db.close()
            if previous: previous.close()

    def append(self, directory, records, groups, deadline=None):
        """差分で足す(2026-10-21): 触った会話と、意味の数字が無い記録の会話だけ入力を作り直し、
        指紋が違う物と無い物だけ意味の数字を付けて、今の世代の vector_hoka.db に書き足す。ほかの行は触らない。"""
        counts=dict(vector_indexed=0,vectors_reused=0,vectors_encoded=0,main_vectors_encoded=0,embed_failed=0,verify_encode=0)
        path=directory/'vector_hoka.db'
        if not path.is_file(): raise RecallError('semantic_index_unavailable')
        db=sqlite3.connect(path,timeout=30)
        try:
            db.execute('PRAGMA journal_mode=WAL')
            have={r[0] for r in db.execute('SELECT record_id FROM embedding')}
            groups=set(groups)
            for r in records.execute("SELECT owner,session,record_id,src FROM record WHERE kind IN ('text','action','doc')"):
                if r['record_id'] not in have and self.catalog.source_spec(r['src'])['vector_group']=='hoka':
                    groups.add((r['owner'],r['session']))   # 前に途中で止まった分も拾う
            inputs=self.inputs(records,groups) if groups else {}
            pending=[]
            for rid,text in inputs.items():
                if deadline: check_deadline(deadline)
                key=sha((self.catalog.registry.model_hash+'|same-session-v2|'+text).encode())
                cached=db.execute('SELECT input_hash FROM embedding WHERE record_id=?',(rid,)).fetchone()
                if cached and cached[0]==key: counts['vectors_reused']+=1
                elif self.settings['enabled']: pending.append((rid,key,text))
            batch=self.settings['batch_size']; offset=0
            while offset<len(pending):
                if deadline: check_deadline(deadline)
                chunk=pending[offset:offset+batch]
                try:
                    values=self.encode([r[2] for r in chunk],deadline=deadline)
                except RecallError: raise
                except Exception as error:
                    if 'out of memory' in str(error).lower() and batch>1:
                        batch//=2; continue
                    raise RecallError('index_failed','embedding') from error
                if len(values)!=len(chunk): raise RecallError('index_model_mismatch')
                for (rid,key,_),value in zip(chunk,values):
                    value=value.tolist() if hasattr(value,'tolist') else value
                    if len(value)!=self.settings['dim'] or not all(math.isfinite(x) for x in value):
                        raise RecallError('index_model_mismatch')
                    db.execute('INSERT OR REPLACE INTO embedding VALUES (?,?,?)',(rid,key,pack(value)))
                counts['vectors_encoded']+=len(chunk); offset+=len(chunk)
            counts['vector_indexed']=db.execute('SELECT COUNT(*) FROM embedding').fetchone()[0]
            db.commit()
            return counts
        finally:
            db.close()

    def search(self, snapshot, positions, query, deadline, missing=None):
        import numpy as np
        q=np.asarray(self.encode([query],query=True,deadline=deadline)[0],dtype=np.float32).reshape(-1)
        dim=self.settings['dim']
        if q.shape!=(dim,) or not np.isfinite(q).all():raise RecallError('index_model_mismatch')
        result={};groups=[]
        unavailable=getattr(snapshot,'unavailable_paths',{})
        layer=snapshot.bundle.layer
        notified={(item.get('source_id'),item.get('error_code')) for item in (missing or []) if item.get('stage')=='semantic'}
        def note(affected,code):
            if missing is not None:
                for source_code in np.unique(layer.codes['source_id'][affected]):
                    source_id=layer.strings['source_id'][int(source_code)]
                    if (source_id,code) not in notified:
                        missing.append(dict(source_id=source_id,stage='semantic',error_code=code))
                        notified.add((source_id,code))
        for path in unavailable:
            path_id=layer.main_path_ids.get(path)
            if path_id is None:continue
            affected=positions[layer.main_path_codes[positions]==path_id]
            note(affected,'source_unreadable')
        hp=snapshot.hoka_pos[positions]
        if np.any(snapshot.bundle.layer.group[positions]==1):
            lookup={int(v):int(p) for v,p in zip(hp,positions) if v>=0}
            groups.append(('hoka',snapshot.hoka_matrix,np.sort(hp[hp>=0]),lookup))
        for path in sorted(snapshot.main_pos):
            mp=snapshot.main_pos[path][positions]
            okay=snapshot.main_ok[path][positions]
            valid=(mp>=0)&okay
            # Missing vectors are an ordinary mirror lag, not a mismatch.
            note(positions[(mp>=0)&~okay],'index_model_mismatch')
            if np.any(valid):
                lookup={int(v):int(p) for v,p in zip(mp[valid],positions[valid])}
                groups.append(('main:'+path,snapshot.main_matrix[path],np.sort(mp[valid]),lookup))
        for name,matrix,indices,lookup in groups:
            best=[]
            for offset in range(0,len(indices),4096):
                check_deadline(deadline)
                for start in range(offset,min(offset+4096,len(indices)),512):
                    check_deadline(deadline)
                    block_ids=indices[start:min(start+512,offset+4096)]
                    block=matrix[block_ids]
                    distances=1-block@q
                    for i in np.argsort(distances,kind='stable')[:68]:
                        row=snapshot.row(lookup[int(block_ids[i])])
                        best.append((float(distances[i]),row))
                    best.sort(key=lambda item:(item[0],item[1]['record_id']));best=best[:68]
            result[name]=[dict(row,method='vector',distance=distance) for distance,row in best]
        check_deadline(deadline)
        return result
