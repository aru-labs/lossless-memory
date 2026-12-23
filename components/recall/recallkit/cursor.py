"""Persistent, authenticated read series. No source text or model is stored here."""
import base64
from contextlib import closing, contextmanager
import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
import uuid
from .common import RecallError, ProcessLock, canonical, fingerprint, check_deadline

SCHEMA="""
CREATE TABLE IF NOT EXISTS runtime(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS series(id TEXT PRIMARY KEY,secret BLOB NOT NULL,state_json TEXT NOT NULL,last_used REAL NOT NULL);
CREATE TABLE IF NOT EXISTS snapshot(id TEXT PRIMARY KEY,owner TEXT NOT NULL,session TEXT,files_json TEXT NOT NULL,complete INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS snapshot_record(snapshot_id TEXT,record_id TEXT,ts_epoch REAL,src TEXT,line_no INTEGER,part INTEGER,locator_json TEXT NOT NULL,attrs_json TEXT NOT NULL,PRIMARY KEY(snapshot_id,record_id));
CREATE INDEX IF NOT EXISTS snapshot_order ON snapshot_record(snapshot_id,ts_epoch,src,line_no,part,record_id);
"""


class CursorStore:
    def __init__(self,catalog,boot_id=None):
        self.catalog=catalog
        self.path=catalog.library/'read_state.db'
        self.lock_path=catalog.library/'read_state.lock'
        self.registry_fingerprint=catalog.registry.digest
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(self.connection()) as db:
            db.executescript(SCHEMA)
            db.execute('BEGIN IMMEDIATE')
            runtime=dict(db.execute('SELECT key,value FROM runtime'))
            if runtime.get('registry_fingerprint')!=self.registry_fingerprint or not runtime.get('instance_id'):
                runtime=dict(instance_id=uuid.uuid4().hex,registry_fingerprint=self.registry_fingerprint)
                db.executemany('INSERT OR REPLACE INTO runtime VALUES (?,?)',runtime.items())
            db.commit()
        self.instance_id=runtime['instance_id']
        self.boot_id=boot_id or self.instance_id

    def connection(self):
        db=sqlite3.connect(self.path,timeout=.2)
        db.row_factory=sqlite3.Row
        return db

    @contextmanager
    def guard(self,deadline=None):
        """Snapshot registration and pruning share this OS lock, not a long SQL transaction."""
        end=deadline if deadline is not None else time.time()+8
        while True:
            check_deadline(end)
            lock=ProcessLock(self.lock_path)
            try:
                lock.__enter__()
                break
            except RecallError as error:
                if error.code!='already_running': raise
                time.sleep(.01)
        try: yield
        finally: lock.__exit__(None,None,None)

    def _context(self,state,context):
        if (state['profile_fingerprint']!=context['profile_fingerprint']
                or state['context_fingerprint']!=fingerprint(context)
                or state['policy_fingerprint']!=context['policy_fingerprint']
                or state['registry_fingerprint']!=self.registry_fingerprint):
            raise RecallError('invalid_cursor')
        if state['boot_id']!=self.boot_id:
            raise RecallError('daemon_restarted')

    def _create(self,state,now):
        series=uuid.uuid4().hex
        saved=dict(state,boot_id=self.boot_id,registry_fingerprint=self.registry_fingerprint)
        with closing(self.connection()) as db:
            db.execute('BEGIN IMMEDIATE')
            count=db.execute('SELECT COUNT(*) FROM series WHERE last_used>=?',(now-600,)).fetchone()[0]
            if count>=128: raise RecallError('cursor_capacity')
            db.execute('INSERT INTO series VALUES (?,?,?,?)',
                       (series,os.urandom(32),canonical(saved),now))
            db.commit()
        return dict(saved,series_id=series)

    def create_series(self,state,now=None,*,guarded=False,deadline=None):
        now=time.time() if now is None else now
        if guarded: return self._create(state,now)
        with self.guard(deadline): return self._create(state,now)

    def _load(self,series):
        with closing(self.connection()) as db:
            row=db.execute('SELECT * FROM series WHERE id=?',(series,)).fetchone()
        if row is None: raise RecallError('invalid_cursor')
        return row,json.loads(row['state_json'])

    def load_series(self,series,context):
        row,state=self._load(series)
        self._context(state,context)
        if time.time()-row['last_used']>600: raise RecallError('cursor_expired')
        return dict(state,series_id=series)

    def encode_position(self,series,record_id,offset):
        row,state=self._load(series)
        data=dict(series_id=series,record_id=record_id,offset=offset)
        body=base64.urlsafe_b64encode(canonical(data).encode()).decode().rstrip('=')
        return body+'.'+hmac.new(row['secret'],body.encode('ascii'),hashlib.sha256).hexdigest()

    def verify(self,token,context):
        try:
            if not isinstance(token,str) or len(token)>4096: raise ValueError()
            body,mac=token.split('.')
            if not re.fullmatch('[A-Za-z0-9_-]+',body) or not re.fullmatch('[a-f0-9]{64}',mac): raise ValueError()
            decoded=base64.b64decode(body+'='*((-len(body))%4),altchars=b'-_',validate=True)
            data=json.loads(decoded)
            if set(data)!={'series_id','record_id','offset'}: raise ValueError()
            if not re.fullmatch('[a-f0-9]{32}',data['series_id']): raise ValueError()
            if not re.fullmatch('[a-f0-9]{64}',data['record_id']): raise ValueError()
            if type(data['offset']) is not int or data['offset']<0: raise ValueError()
            row,state=self._load(data['series_id'])
            expected=hmac.new(row['secret'],body.encode('ascii'),hashlib.sha256).hexdigest()
            if not hmac.compare_digest(mac,expected): raise ValueError()
            self._context(state,context)
            if time.time()-row['last_used']>600: raise RecallError('cursor_expired')
            if data['record_id'] not in state['record_ids']: raise ValueError()
            return dict(state,series_id=data['series_id']),data['record_id'],data['offset']
        except (ValueError,TypeError,KeyError,UnicodeError) as error:
            raise RecallError('invalid_cursor') from error

    def touch(self,series):
        with closing(self.connection()) as db:
            with db: db.execute('UPDATE series SET last_used=? WHERE id=?',(time.time(),series))

    def sweep(self,now=None):
        now=time.time() if now is None else now
        with self.guard():
            with closing(self.connection()) as db:
                db.execute('BEGIN IMMEDIATE')
                db.execute('DELETE FROM series WHERE last_used<?',(now-600,))
                states=[json.loads(r[0]) for r in db.execute('SELECT state_json FROM series')]
                snapshots={s['snapshot'] for s in states if s.get('snapshot')}
                for row in db.execute('SELECT id FROM snapshot').fetchall():
                    if row[0] not in snapshots:
                        db.execute('DELETE FROM snapshot_record WHERE snapshot_id=?',(row[0],))
                        db.execute('DELETE FROM snapshot WHERE id=?',(row[0],))
                db.commit()
        return {s['generation'] for s in states if s.get('generation')}

    def close(self):
        # All DB handles are request-scoped and already closed.
        return None
