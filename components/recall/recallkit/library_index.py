"""Catalog generations; migration preserves existing IDs, locators and raw bytes.
Adapted from source_snapshot/library/library_index.py (shared library).
"""
import json
from itertools import groupby
import re
import sqlite3
import time
import uuid
from pathlib import Path
from .common import (RecallError, LibraryError, ProcessLock, atomic_json, canonical,
                     check_deadline, connect, epoch, fingerprint, safe_path, sha,
                     load_json, fields, checked_path)
from .records import decode, excluded

RECORD_COLUMNS = ('record_id','owner','actor','role','kind','ts','ts_epoch',
                  'session','src','line_no','record_sha256','text','part','source_id')
SCHEMA = '''
CREATE TABLE record(record_id TEXT PRIMARY KEY,owner TEXT,actor TEXT,role TEXT,
 kind TEXT,ts TEXT,ts_epoch REAL,session TEXT,src TEXT,line_no INTEGER,
 record_sha256 TEXT,text TEXT,part INTEGER DEFAULT 0,source_id TEXT);
CREATE VIRTUAL TABLE fts USING fts5(record_id UNINDEXED,bigram);
CREATE TABLE locator(record_id TEXT,src TEXT,line_no INTEGER,hash TEXT,part INTEGER,
 PRIMARY KEY(src,line_no,part));
CREATE TABLE inventory(src TEXT PRIMARY KEY,size INTEGER,mtime_ns INTEGER,
 physical_lines INTEGER,complete_bytes INTEGER,source_fingerprint TEXT,session TEXT);
CREATE TABLE source_counts(src TEXT PRIMARY KEY,value TEXT);
CREATE TABLE source_state(src TEXT PRIMARY KEY,prefix_sha256 TEXT);
CREATE TABLE ownership(src TEXT,line_no INTEGER,part INTEGER,owner TEXT,session TEXT,
 PRIMARY KEY(src,line_no,part));
CREATE TABLE conflict(src TEXT,line_no INTEGER,hash TEXT,preferred_record_id TEXT,reason TEXT);
CREATE TABLE heat(record_id TEXT,shelf TEXT,trigger_record_id TEXT,PRIMARY KEY(record_id,shelf));
CREATE INDEX heat_shelf ON heat(shelf,record_id);
CREATE INDEX by_session ON record(owner,session,ts_epoch,src,line_no,record_id);
CREATE INDEX by_owner ON record(owner,kind,ts_epoch);
'''


def bigram(text):
    text = ''.join(str(text).casefold().split())
    return ' '.join(text[i:i+2] for i in range(len(text)-1)) if len(text)>1 else text


def complete_data(path, size=None):
    with path.open('rb') as stream:
        data = stream.read() if size is None else stream.read(size)
    return data[:data.rfind(b'\n')+1]


def same_prefix(path, data, code='source_changed'):
    try:
        with path.open('rb') as stream:
            if stream.read(len(data)) != data:
                raise RecallError(code)
    except OSError as error:
        raise RecallError(code) from error


def outside_period(spec, path, tz):
    """Daily files wholly outside a source period (one-day margin) are neither indexed nor read."""
    if spec['format']!='seven_field_daily' or not (spec['from'] or spec['to']) or len(path.stem)!=10: return False
    try:
        from datetime import datetime
        start=datetime.fromisoformat(path.stem).replace(tzinfo=tz).timestamp()
    except ValueError: return False
    return bool((spec['to'] and start>=epoch(spec['to'])+86400) or (spec['from'] and start+86400<=epoch(spec['from'])-86400))


class Catalog:
    def __init__(self, registry):
        self.registry, self.library = registry, registry.catalog_dir
        self._migration = None
        self._ensured_indexes = set()
        self._heat_tables = {}
        self._source_paths = {}

    def source_spec(self, src):
        return self.registry.source_for(src)

    def sources(self, owners=None):
        def depth(spec):
            parent = spec.get('fallback_for')
            return 0 if not parent else 1+depth(self.registry.sources[parent])
        for spec in sorted(self.registry.sources.values(), key=lambda s:(depth(s),s['source_id'])):
            if spec['enabled'] and (owners is None or self.registry.source_owners[spec['source_id']] & set(owners)):
                for path in sorted(Path(spec['root']).glob('*.jsonl')):
                    if outside_period(spec,path,self.registry.tz): continue
                    yield spec['prefix']+'/'+path.stem, spec, self._source_path(spec['root'],path.name)

    def source_path(self, src):
        spec = self.source_spec(src)
        name = src[len(spec['prefix'])+1:]
        if not spec['enabled'] or '/' in name or '\\' in name:
            raise RecallError('invalid_source')
        return self._source_path(spec['root'],name+'.jsonl')

    def _source_path(self, root, name):
        key=(root,name);mtime=Path(root).stat().st_mtime_ns
        cached=self._source_paths.get(key)
        if cached is None or cached[0]!=mtime:
            cached=(mtime,safe_path(root,name));self._source_paths[key]=cached
        return cached[1]

    def current(self):
        try:
            manifest = load_json(self.library/'current.json')
        except RecallError as error:
            if not (self.library/'current.json').exists():
                raise RecallError('index_not_ready') from error
            raise RecallError('index_failed') from error
        try:
            return self.generation(manifest['generation']), manifest
        except (KeyError,TypeError) as error:
            raise RecallError('index_failed') from error

    def generation(self, value):
        if not re.fullmatch('[a-f0-9]{32}',str(value)):
            raise RecallError('invalid_source')
        path=safe_path(self.library,value)
        if not (path/'index_hoka.db').is_file() or not (path/'manifest.json').is_file():
            raise RecallError('source_generation_expired')
        self.ensure_indexes(path)
        return path

    def ensure_indexes(self, directory):
        directory=Path(directory)
        if directory in self._ensured_indexes:return
        db=None
        try:
            db=sqlite3.connect((directory/'index_hoka.db').resolve().as_uri()+'?mode=rw',uri=True,timeout=.2)
            db.execute('CREATE INDEX IF NOT EXISTS locator_record ON locator(record_id)')
            db.commit()
        except (OSError,sqlite3.Error):
            pass  # Read-only generations still work with the existing scan.
        finally:
            if db:db.close()
        self._ensured_indexes.add(directory)

    def has_heat(self,directory):
        directory=Path(directory)
        if directory not in self._heat_tables:
            with connect(directory/'index_hoka.db') as db:
                found=db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='heat'").fetchone()[0]>0
            self._heat_tables[directory]=found
        return self._heat_tables[directory]

    def manifest(self, generation):
        return load_json(self.generation(generation)/'manifest.json')

    def build(self, vector_builder=None):
        with ProcessLock(self.library/'build.lock'):
            return self._build(vector_builder)

    def _new(self):
        generation=uuid.uuid4().hex
        directory=self.library/generation
        directory.mkdir(parents=True)
        db=sqlite3.connect(directory/'index_hoka.db')
        db.row_factory=sqlite3.Row
        db.executescript(SCHEMA)
        return generation,directory,db

    def _publish(self, generation, directory, db, counts, old, builder):
        db.execute('CREATE INDEX IF NOT EXISTS locator_record ON locator(record_id)')
        heat_start=time.perf_counter()
        self._build_heat(db)
        counts['heat_ms']=(time.perf_counter()-heat_start)*1000
        counts['heat_rows']=db.execute('SELECT COUNT(*) FROM heat').fetchone()[0]
        db.commit()
        if builder is None:
            from .library_vector import Vectors
            builder=Vectors(self).build
        counts.update(builder(directory,db,old))
        counts['exact_indexed']=db.execute('SELECT COUNT(*) FROM record').fetchone()[0]
        manifest=dict(generation=generation,counts=counts,built_at=time.time(),
            model=self.registry.model['id'],dim=self.registry.model['dim'],
            model_fingerprint=self.registry.model_hash,index_fingerprint=self.registry.index_hash,
            context_version='same-session-v2',schema_version=3,complete=True,
            legacy_input_hashes=bool(self._migration or old.get('legacy_input_hashes')))
        atomic_json(directory/'manifest.json',manifest)
        atomic_json(self.library/'current.json',manifest)
        return manifest

    def _build_heat(self,db,groups=None):
        """groups=None は全部。groups={(owner,session),...} はその会話の熱の印だけ消して作り直す(差分で足す時・2026-10-21)。"""
        config=self.registry.heat
        if not any(config['shelves'].values()):return
        if groups is None:
            batches=[db.execute("SELECT * FROM record WHERE kind='text' ORDER BY owner,session,ts_epoch,src,line_no,part,record_id").fetchall()]
        else:
            batches=[]
            for owner,session in sorted(groups):
                db.execute('DELETE FROM heat WHERE record_id IN (SELECT record_id FROM record WHERE owner=? AND session=?)',(owner,session))
                batches.append(db.execute("SELECT * FROM record WHERE kind='text' AND owner=? AND session=? ORDER BY ts_epoch,src,line_no,part,record_id",(owner,session)).fetchall())
        for rows in batches:
            for _,group in groupby(rows,key=lambda r:(r['owner'],r['session'])):
                records=list(group)
                for i,row in enumerate(records):
                    spec=self.source_spec(row['src'])
                    if row['actor'] not in {a for actors in spec['user_actors'].values() for a in actors}:continue
                    text=row['text'].casefold()
                    for shelf,words in config['shelves'].items():
                        if not any(word.casefold() in text for word in words):continue
                        selected=records[max(0,i-config['before']):i+config['after']+1]
                        db.executemany('INSERT OR IGNORE INTO heat VALUES (?,?,?)',
                                       [(r['record_id'],shelf,row['record_id']) for r in selected])

    @staticmethod
    def _counts():
        return dict(physical_lines=0,parsed=0,invalid=0,excluded=0,duplicate=0,
                    conflicts=0,unassigned=0,reused_records=0,verify_lines_read=0,
                    verify_encode=0)

    def _appendable(self, old_manifest):
        """今の世代に差分で足せるか。設定・モデル・形が同じで、持ち主が固定の記録だけの時。"""
        return (old_manifest.get('schema_version')==3 and old_manifest.get('complete') is True
                and not old_manifest.get('legacy_input_hashes')
                and old_manifest.get('index_fingerprint')==self.registry.index_hash
                and old_manifest.get('model_fingerprint')==self.registry.model_hash
                and all(s['ownership']['mode']=='fixed' for s in self.registry.sources.values()))

    def _append(self, directory, old_manifest, vector_builder):
        """Append healthy sources; retain and report locally unverifiable inputs."""
        db=sqlite3.connect(directory/'index_hoka.db',timeout=30);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('BEGIN IMMEDIATE')
            inventories={r['src']:dict(r) for r in db.execute('SELECT * FROM inventory')}
            sources=list(self.sources()); present={src for src,_,_ in sources}
            for src in sorted(set(inventories)-present):
                spec=self.source_spec(src)
                if inventories[src]['source_fingerprint']!=fingerprint(spec):
                    raise RecallError('migration_required','source_mapping')
                sources.append((src,spec,self.source_path(src)))
            counts=self._counts();counts['appended_sources']=0
            touched=set();isolated=[]
            for src,spec,path in sources:
                if spec['ownership']['mode']!='fixed':raise RecallError('migration_required','ownership')
                old=inventories.get(src)
                if old and old['source_fingerprint']!=fingerprint(spec):
                    raise RecallError('migration_required','source_mapping')
                local=self._counts();local_touched=set()
                db.execute('SAVEPOINT source_append')
                try:
                    stat=path.stat()
                    # Previously quarantined sources must be reverified even if metadata is unchanged.
                    prior_bad=any(item['src']==src for item in old_manifest.get('isolated_sources',[]))
                    if old and not prior_bad and stat.st_size==old['size'] and stat.st_mtime_ns==old['mtime_ns']:
                        db.execute('RELEASE source_append');counts['physical_lines']+=old['physical_lines'];continue
                    data=complete_data(path,stat.st_size)
                    if old:
                        state=db.execute('SELECT prefix_sha256 FROM source_state WHERE src=?',(src,)).fetchone()
                        if not state or len(data)<old['complete_bytes'] or sha(data[:old['complete_bytes']])!=state[0]:
                            raise RecallError('source_changed')
                        start,offset,session=old['complete_bytes'],old['physical_lines'],old['session']
                    else:start,offset,session=0,0,None
                    if len(data)==start:
                        same_prefix(path,data)
                        db.execute('RELEASE source_append');counts['physical_lines']+=offset;continue
                    session=self._parse(db,src,spec,path,data[start:],local,{},line_offset=offset,session=session,touched=local_touched)
                    same_prefix(path,data)
                    lines=offset+len(data[start:].splitlines())
                    db.execute('INSERT OR REPLACE INTO inventory VALUES (?,?,?,?,?,?,?)',
                        (src,stat.st_size,stat.st_mtime_ns,lines,len(data),fingerprint(spec),session))
                    db.execute('INSERT OR REPLACE INTO source_state VALUES (?,?)',(src,sha(data)))
                    db.execute('INSERT OR REPLACE INTO source_counts VALUES (?,?)',(src,canonical(dict(physical_lines=lines))))
                except (RecallError,OSError) as error:
                    if isinstance(error,RecallError) and error.code not in ('source_changed','source_unreadable'):raise
                    db.execute('ROLLBACK TO source_append');db.execute('RELEASE source_append')
                    code=error.code if isinstance(error,RecallError) else 'source_unreadable'
                    isolated.append(dict(source_id=spec['source_id'],src=src,owner=spec['owner'],stage='index',
                                         error_code=code,requires_repair=code=='source_changed'))
                    if old:counts['physical_lines']+=old['physical_lines']
                    continue
                db.execute('RELEASE source_append')
                touched.update(local_touched)
                for key,value in local.items():counts[key]+=value
                counts['physical_lines']+=lines;counts['appended_sources']+=1
            if counts['appended_sources']:
                heat_start=time.perf_counter()
                self._build_heat(db,touched)
                counts['heat_ms']=(time.perf_counter()-heat_start)*1000
                counts['heat_rows']=db.execute('SELECT COUNT(*) FROM heat').fetchone()[0]
                db.commit()
                appender=getattr(getattr(vector_builder,'__self__',None),'append',None)
                if appender is None:
                    from .library_vector import Vectors
                    appender=Vectors(self).append
                counts.update(appender(directory,db,touched))
                counts['exact_indexed']=db.execute('SELECT COUNT(*) FROM record').fetchone()[0]
                manifest=dict(old_manifest,counts=counts,built_at=time.time(),revision=int(old_manifest.get('revision',0) or 0)+1)
            else:
                db.rollback()
                old_counts=old_manifest.get('counts',{})
                counts.update(exact_indexed=old_counts.get('exact_indexed'),vector_indexed=old_counts.get('vector_indexed'),
                              vectors_reused=0,vectors_encoded=0,main_vectors_encoded=0,embed_failed=0,heat_rows=old_counts.get('heat_rows'))
                manifest=dict(old_manifest,counts=counts)
            manifest['isolated_sources']=isolated
            if counts['appended_sources'] or isolated!=old_manifest.get('isolated_sources',[]):
                atomic_json(directory/'manifest.json',manifest)
                atomic_json(self.library/'current.json',manifest)
            return manifest
        finally:db.close()

    def _build(self, vector_builder):
        previous=None
        old_manifest={}
        try:
            old_dir,old_manifest=self.current()
            previous=connect(old_dir/'index_hoka.db')
        except RecallError as error:
            if error.code!='index_not_ready': raise
            if self.registry.migration:
                return self._migrate(vector_builder)
        # 差分で足せるのは、意味の数字の係が append を持つ時(常駐・窓口の Vectors)か、係を渡されない時。別の係は今までどおり
        own_vectors=vector_builder is None or hasattr(getattr(vector_builder,'__self__',None),'append')
        if previous is not None and own_vectors and self._appendable(old_manifest):
            previous.close(); previous=None
            manifest=self._append(old_dir,old_manifest,vector_builder)
            if manifest is not None: return manifest
            previous=connect(old_dir/'index_hoka.db')   # 足せない形= 今までどおり新しい世代を作る
        generation,directory,db=self._new()
        counts=self._counts()
        snapshots=[]
        try:
            inventories={r['src']:dict(r) for r in previous.execute('SELECT * FROM inventory')} if previous else {}
            old_ids={tuple(r[k] for k in ('owner','session','ts','actor','kind','text')):r['record_id']
                     for r in previous.execute('SELECT * FROM record')} if previous else {}
            for src,spec,path in self.sources():
                stat=path.stat()
                data=complete_data(path,stat.st_size)
                snapshots.append((path,data))
                old=inventories.get(src)
                if old:
                    if old['source_fingerprint']!=fingerprint(spec):
                        raise RecallError('migration_required','source_mapping')
                    state=previous.execute('SELECT prefix_sha256 FROM source_state WHERE src=?',(src,)).fetchone()
                    if not state or len(data)<old['complete_bytes'] or sha(data[:old['complete_bytes']])!=state[0]:
                        raise RecallError('source_changed')
                if old and len(data)==old['complete_bytes']:
                    self._reuse(previous,db,src,spec,counts)
                    session=old['session']
                else:
                    session=self._parse(db,src,spec,path,data,counts,old_ids)
                lines=len(data.splitlines())
                counts['physical_lines']+=lines
                db.execute('INSERT INTO inventory VALUES (?,?,?,?,?,?,?)',
                    (src,stat.st_size,stat.st_mtime_ns,lines,len(data),fingerprint(spec),session))
                db.execute('INSERT INTO source_state VALUES (?,?)',(src,sha(data)))
                counter=previous.execute('SELECT value FROM source_counts WHERE src=?',(src,)).fetchone() if old and len(data)==old['complete_bytes'] else None
                db.execute('INSERT INTO source_counts VALUES (?,?)',(src,counter[0] if counter else canonical(dict(physical_lines=lines))))
            for path,data in snapshots: same_prefix(path,data)
            return self._publish(generation,directory,db,counts,old_manifest,vector_builder)
        finally:
            db.close()
            if previous: previous.close()

    def _reuse(self, previous, db, src, spec, counts):
        for loc in previous.execute('SELECT * FROM locator WHERE src=? ORDER BY line_no,part',(src,)):
            row=dict(previous.execute('SELECT * FROM record WHERE record_id=?',(loc['record_id'],)).fetchone())
            row.update(src=src,line_no=loc['line_no'],record_sha256=loc['hash'],
                       part=loc['part'],source_id=spec['source_id'])
            self._insert(db,row,spec,counts)
            counts['reused_records']+=1
        for row in previous.execute('SELECT * FROM conflict WHERE src=?',(src,)):
            db.execute('INSERT INTO conflict VALUES (?,?,?,?,?)',tuple(row))
            counts['conflicts']+=1
        for row in previous.execute('SELECT * FROM ownership WHERE src=?',(src,)):
            db.execute('INSERT INTO ownership VALUES (?,?,?,?,?)',tuple(row))

    def _parse(self, db, src, spec, path, data, counts, old_ids, line_offset=0, session=None, touched=None):
        """line_offset・session・touched は差分で足す時だけ(data は増えた分・行番号は紙の頭から数える・触った会話を touched に)。"""
        session=session or path.stem
        decoded=[]
        for i,raw in enumerate(data.splitlines(keepends=True)):
            line_no=line_offset+i
            if not raw.strip(): continue
            try:
                if line_no==0 and spec['format']=='codex':
                    meta=json.loads(raw.decode('utf-8-sig'))
                    if meta.get('type')=='session_meta': session=(meta.get('payload') or {}).get('id') or session
                rows=decode(raw,spec,session)
            except (ValueError,UnicodeError,KeyError,TypeError,RecallError):
                counts['invalid']+=1
                continue
            counts['parsed']+=1
            for part,row in rows:
                decoded.append((line_no,part,raw,row))
        owners={}
        if spec['ownership']['mode']=='paired':
            pending={}
            mapping=spec['ownership']['assistant_owners']
            for n,(line,part,raw,row) in enumerate(decoded):
                actor=row.get('actor'); sid=str(row.get('session') or '')
                kind=row.get('type','text')
                if actor in mapping:
                    owners[n]=mapping[actor]
                if kind!='text': continue
                if actor in mapping:
                    if sid in pending: owners[pending[sid]]=mapping[actor]
                    pending.pop(sid,None)
                elif actor in spec['ownership']['user_actors']:
                    pending[sid]=n
                else:
                    pending.pop(sid,None)
        for n,(line_no,part,raw,row) in enumerate(decoded):
            owner=owners.get(n) if spec['ownership']['mode']=='paired' else spec['owner']
            if owner is None:
                counts['unassigned']+=1
                continue
            at=epoch(row['ts']); kind=row.get('type','text')
            if ((spec['from'] and at<epoch(spec['from'])) or (spec['to'] and at>=epoch(spec['to']))
                    or kind not in (*spec['allowed_kinds'],'meta','event')
                    or excluded(row['text'],self.registry.exclusion)):
                counts['excluded']+=1
                continue
            actor=str(row.get('actor') or ''); sid=str(row.get('session') or '')
            identity=(owner,sid,row['ts'],actor,kind,row['text'])
            rid=old_ids.get(identity) or sha(canonical(list(identity)).encode())
            item=dict(record_id=rid,owner=owner,actor=actor,role=str(row.get('role') or ''),
                kind=kind,ts=row['ts'],ts_epoch=at,session=sid,src=src,line_no=line_no,
                record_sha256=sha(raw.rstrip(b'\r\n')),text=row['text'],part=part,source_id=spec['source_id'])
            self._insert(db,item,spec,counts)
            if touched is not None: touched.add((owner,sid))
            if spec['ownership']['mode']=='paired':
                db.execute('INSERT INTO ownership VALUES (?,?,?,?,?)',(src,line_no,part,owner,sid))
        return session

    def _insert(self, db, row, spec, counts):
        preferred=None
        if spec['fallback_for']:
            preferred=db.execute('SELECT record_id,text FROM record WHERE source_id=? AND owner=? '
                'AND session=? AND ts_epoch=? AND actor=? AND kind=? ORDER BY record_id LIMIT 1',
                (spec['fallback_for'],row['owner'],row['session'],row['ts_epoch'],row['actor'],row['kind'])).fetchone()
        rid=row['record_id']
        if preferred:
            counts['duplicate']+=1
            if preferred['text']!=row['text']:
                counts['conflicts']+=1
                db.execute('INSERT INTO conflict VALUES (?,?,?,?,?)',
                    (row['src'],row['line_no'],row['record_sha256'],preferred['record_id'],'same_frame_different_text'))
                return
            rid=preferred['record_id']
        else:
            inserted=db.execute('INSERT OR IGNORE INTO record VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                [row[k] for k in RECORD_COLUMNS])
            if inserted.rowcount and row['kind'] in ('text','action','doc'):
                db.execute('INSERT INTO fts VALUES (?,?)',(rid,bigram(row['text'])))
            elif not inserted.rowcount: counts['duplicate']+=1
        db.execute('INSERT OR IGNORE INTO locator VALUES (?,?,?,?,?)',
                   (rid,row['src'],row['line_no'],row['record_sha256'],row['part']))

    def _migrate(self, builder):
        """Old schema to a separate catalog; never normalize old JSON rows."""
        migration_path=Path(self.registry.migration)
        prior=None; db=None
        try:
            m=load_json(migration_path)
            fields(m,('schema_version','catalog','generation','sources','model'),
                     ('schema_version','catalog','generation','sources','model'))
            if type(m['schema_version']) is not int or m['schema_version']!=1:
                raise RecallError('migration_required')
            if not re.fullmatch('[a-f0-9]{32}',str(m['generation'])):
                raise RecallError('migration_required')
            old_root=checked_path(m['catalog'],migration_path.parent)
            if old_root==self.library or old_root.is_relative_to(self.library) or self.library.is_relative_to(old_root):
                raise RecallError('migration_required')
            old_dir=safe_path(old_root,m['generation'])
            old_manifest=load_json(old_dir/'manifest.json')
            if old_manifest.get('generation')!=m['generation'] or old_manifest.get('complete') is not True:
                raise RecallError('migration_required')
            prior=connect(old_dir/'index_hoka.db')
            expected={'record':12,'locator':4,'inventory':5,'source_counts':2}
            for table,count in expected.items():
                if len(prior.execute('PRAGMA table_info('+table+')').fetchall())!=count:
                    raise RecallError('migration_required','old_schema')
            mappings={}
            if not isinstance(m['sources'],list) or not m['sources']: raise RecallError('migration_required')
            for entry in m['sources']:
                fields(entry,('prefix','source_id','owner'),('prefix','source_id','owner'))
                spec=self.registry.sources.get(entry['source_id'])
                if (not spec or entry['prefix']!=spec['prefix'] or entry['owner']!=spec['owner']
                        or spec['format']!='seven_field_daily' or spec['ownership']['mode']!='fixed'
                        or spec['prefix'] in mappings):
                    raise RecallError('migration_required','source_mapping')
                mappings[spec['prefix']]=spec
            def mapped(src):
                matches=[s for p,s in mappings.items() if src.startswith(p+'/')]
                if len(matches)!=1: raise RecallError('migration_required','prefix')
                return matches[0]
            counts=self._counts(); snapshots=[]
            generation,directory,db=self._new()
            for inv in prior.execute('SELECT * FROM inventory'):
                src=inv['src']; spec=mapped(src); path=self.source_path(src)
                with path.open('rb') as stream: data=stream.read(inv['complete_bytes'])
                if len(data)!=inv['complete_bytes'] or (data and not data.endswith(b'\n')):
                    raise RecallError('migration_required','complete_bytes')
                lines=data.splitlines()
                if len(lines)!=inv['physical_lines']: raise RecallError('migration_required','physical_lines')
                wanted={r['line_no']:r['hash'] for r in prior.execute('SELECT * FROM locator WHERE src=?',(src,))}
                for line_no,hash_value in wanted.items():
                    if line_no<0 or line_no>=len(lines) or sha(lines[line_no])!=hash_value:
                        raise RecallError('migration_required','locator_hash')
                    counts['verify_lines_read']+=1
                snapshots.append((path,data))
                db.execute('INSERT INTO inventory VALUES (?,?,?,?,?,?,?)',
                    (*tuple(inv),fingerprint(spec),Path(src).name))
                db.execute('INSERT INTO source_state VALUES (?,?)',(src,sha(data)))
                counter=prior.execute('SELECT value FROM source_counts WHERE src=?',(src,)).fetchone()
                if counter: db.execute('INSERT INTO source_counts VALUES (?,?)',(src,counter[0]))
                counts['physical_lines']+=inv['physical_lines']
            for raw in prior.execute('SELECT * FROM record'):
                row=dict(raw); spec=mapped(row['src'])
                if row['owner']!=spec['owner']:
                    raise RecallError('migration_required','owner')
                if ((spec['from'] and row['ts_epoch']<epoch(spec['from'])) or
                        (spec['to'] and row['ts_epoch']>=epoch(spec['to']))):
                    raise RecallError('migration_required','source.period')
                row.update(part=0,source_id=spec['source_id'])
                db.execute('INSERT INTO record VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',[row[k] for k in RECORD_COLUMNS])
                if row['kind'] in ('text','action','doc'): db.execute('INSERT INTO fts VALUES (?,?)',(row['record_id'],bigram(row['text'])))
                counts['reused_records']+=1
            for loc in prior.execute('SELECT * FROM locator'):
                spec=mapped(loc['src'])
                record=db.execute('SELECT owner FROM record WHERE record_id=?',(loc['record_id'],)).fetchone()
                inv=db.execute('SELECT 1 FROM inventory WHERE src=?',(loc['src'],)).fetchone()
                if not record or record[0]!=spec['owner'] or not inv: raise RecallError('migration_required','locator_owner')
                db.execute('INSERT INTO locator VALUES (?,?,?,?,?)',(*tuple(loc),0))
            self._migration=dict(value=m,directory=old_dir,manifest=old_manifest,parent=migration_path.parent)
            for path,data in snapshots: same_prefix(path,data,'migration_required')
            return self._publish(generation,directory,db,counts,old_manifest,builder)
        except (OSError,sqlite3.Error,ValueError,TypeError,KeyError,RecallError) as error:
            if isinstance(error,RecallError) and error.code=='migration_required': raise
            raise RecallError('migration_required') from error
        finally:
            self._migration=None
            if prior: prior.close()
            if db: db.close()

    def prune(self, retained=()):
        return None


def registered(catalog, ref):
    required={'generation','record_id','src','line_no','record_sha256'}
    if not isinstance(ref,dict) or set(ref)!=required or type(ref['line_no']) is not int:
        raise RecallError('invalid_source')
    with connect(catalog.generation(ref['generation'])/'index_hoka.db') as db:
        row=db.execute('SELECT r.*,l.src AS actual_src,l.line_no AS actual_line,l.hash AS actual_hash,l.part AS actual_part '
            'FROM record r JOIN locator l USING(record_id) WHERE r.record_id=? AND l.src=? AND l.line_no=? AND l.hash=?',
            (ref['record_id'],ref['src'],ref['line_no'],ref['record_sha256'])).fetchone()
    if not row: raise RecallError('invalid_source')
    out=dict(row)
    for name,key in (('src','actual_src'),('line_no','actual_line'),('record_sha256','actual_hash'),('part','actual_part')):
        out[name]=out.pop(key)
    return out


def reference(row, generation):
    return dict(generation=generation,**{k:row[k] for k in ('record_id','src','line_no','record_sha256')})


def read_records(catalog, refs, deadline=None):
    rows=[registered(catalog,ref) for ref in refs]
    groups={}; output=[None]*len(rows)
    for i,row in enumerate(rows): groups.setdefault(row['src'],{}).setdefault(row['line_no'],[]).append((i,row))
    for src,wanted in groups.items():
        spec=catalog.source_spec(src); remaining=set(wanted)
        try:
            with catalog.source_path(src).open('rb') as stream:
                for line_no,raw in enumerate(stream):
                    if deadline and line_no%100==0: check_deadline(deadline)
                    if line_no not in remaining: continue
                    for i,row in wanted[line_no]:
                        if sha(raw.rstrip(b'\r\n'))!=row['record_sha256']: raise RecallError('source_changed')
                        original=dict(decode(raw,spec,row['session'])).get(row.get('part',0))
                        if original is None or original['text']!=row['text']: raise RecallError('source_changed')
                        output[i]=(row,original)
                    remaining.remove(line_no)
                    if not remaining: break
        except OSError as error: raise RecallError('source_unreadable') from error
        except (ValueError,UnicodeError) as error: raise RecallError('source_changed') from error
        if remaining: raise RecallError('source_changed')
    if deadline: check_deadline(deadline)
    return output
