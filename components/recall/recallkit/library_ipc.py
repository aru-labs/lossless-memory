"""Protocol-3 local/file service, adapted from saved shared library IPC.
No legacy dispatch conversion, model load on import, or automatic build.
"""
import copy
import math
import os
from pathlib import Path
import re
import threading
import time
from types import MappingProxyType
import uuid
from zoneinfo import ZoneInfo
from .common import (RecallError, ProcessLock, atomic_json, canonical, check_deadline,
                     error_response, fingerprint, load_json, number, strings)
from .profile import LIMITS
from .registry import Registry
from .request import validate_request

ENVELOPE={'version','id','deadline_at','client_id','profile_id','profile_context','profile_fingerprint','registry_fingerprint','policy_fingerprint','request'}
CONTEXT={'profile_id','user_id','self_owner','timezone','search_scope','limits','policy_fingerprint'}


class RequestProfile:
    """Request-validation view built only from already-verified context."""
    def __init__(self,ctx,policy):self.ctx=ctx;self.policy=policy;self.tz=ZoneInfo(ctx['timezone'])
    def value(self,key):
        if key=='policy':return self.policy
        if key=='default_owner':return 'self'
        if key=='session_provider':return dict(mode='explicit',path=None)
        return copy.deepcopy(self.ctx[key])
    def resolve_owner(self,value):
        owner=self.ctx['self_owner'] if value=='self' else value
        if owner!='all' and owner not in self.ctx['search_scope']:raise RecallError('scope_denied')
        return owner


class Service:
    def __init__(self,registry,encoder=None,reporter=None,legacy_dispatch=None,*,local=False):
        self.registry=registry if isinstance(registry,Registry) else Registry(registry)
        self.encoder=encoder;self.reporter=reporter;self.legacy_dispatch=legacy_dispatch
        if self.registry.legacy['enabled'] and legacy_dispatch is None:raise RecallError('config_error','legacy_dispatch')
        self.local=local;self.boot_id=None if local else uuid.uuid4().hex
        self.directory=self.registry.ipc_dir;self.lock=threading.RLock()
        self.catalog=None;self.source=None;self.search=None;self.vectors=None;self.closed=False

    def _parts(self):
        if self.source is None:
            from .library_index import Catalog
            from .library_source import Source
            from .library_vector import Vectors
            from .library_search import Search
            self.catalog=Catalog(self.registry)
            self.source=Source(self.catalog,self.boot_id)
            self.vectors=Vectors(self.catalog,self.encoder)
            self.search=Search(self.catalog,self.vectors,self.source)
            self.search.snapshot.refresh()

    def _context(self,e):
        if not isinstance(e,dict) or set(e)!=ENVELOPE:raise RecallError('invalid_request')
        if type(e['version']) is not int or e['version']!=3 or not re.fullmatch('[a-f0-9]{32}',str(e['id'])):raise RecallError('invalid_request')
        if len(canonical(e).encode())>16384:raise RecallError('invalid_request','request_size')
        if type(e['deadline_at']) not in (int,float) or not math.isfinite(e['deadline_at']):raise RecallError('invalid_request')
        check_deadline(e['deadline_at'])
        c=e['profile_context']
        if not isinstance(c,dict) or set(c)!=CONTEXT:raise RecallError('config_mismatch')
        if e['profile_fingerprint']!=fingerprint(c) or e['registry_fingerprint']!=self.registry.digest:raise RecallError('config_mismatch')
        client=self.registry.clients.get(e['client_id'])
        if client is None:raise RecallError('config_mismatch')
        for k in ('profile_id','user_id','self_owner'):
            if c[k]!=client[k]:raise RecallError('config_mismatch',k)
        if e['profile_id']!=c['profile_id']:raise RecallError('config_mismatch')
        scope=strings(c['search_scope'],True,code='scope_denied')
        if set(scope)-set(client['search_scope']):raise RecallError('scope_denied')
        try:ZoneInfo(c['timezone'])
        except (KeyError,TypeError,ValueError):raise RecallError('config_mismatch','timezone')
        limits=c['limits']
        if not isinstance(limits,dict) or set(limits)!=set(LIMITS):raise RecallError('config_mismatch','limits')
        for key,(_,low,high) in LIMITS.items():number(limits[key],low,high,True,'scope_denied',key)
        policy=self.registry.policies[e['client_id']]
        if c['policy_fingerprint']!=fingerprint(policy) or e['policy_fingerprint']!=c['policy_fingerprint']:raise RecallError('config_mismatch')
        return dict(copy.deepcopy(c),client_id=e['client_id'],profile_fingerprint=e['profile_fingerprint'],
                    allowed_kinds=list(client['allowed_kinds']),auto_enabled=client['auto_enabled']),policy

    def dispatch(self,envelope):
        started=time.time();rid=envelope.get('id') if isinstance(envelope,dict) else None;deadline=None
        if isinstance(envelope,dict) and type(envelope.get('version')) is int and envelope['version']==2:
            if self.registry.legacy['enabled'] and self.legacy_dispatch is not None:
                return self.legacy_dispatch(envelope)
            return self._finish(error_response('feature_not_enabled',started,rid),rid,started)
        try:
            if self.closed:raise RecallError('invalid_request','closed')
            ctx,policy=self._context(envelope)
            req=validate_request(envelope['request'],RequestProfile(ctx,policy),started)
            mode=req.get('mode',req.get('explicit',{}).get('mode','manual'))
            maximum=ctx['limits']['auto_ms' if mode=='auto' else 'manual_ms']/1000
            deadline=min(envelope['deadline_at'],started+maximum)
            with self.lock:
                check_deadline(deadline);self._parts()
                internal=MappingProxyType(ctx)
                value=self.search.query(req,internal,deadline) if req['op']=='search' else self.source.read(req,internal,deadline)
                check_deadline(deadline)
        except RecallError as error:value=error_response(error.code,started,rid)
        except (OSError,ValueError,KeyError,TypeError):value=error_response('index_failed',started,rid)
        return self._finish(value,rid,started,deadline)

    def _finish(self,value,rid,started,deadline=None):
        value=dict(value,id=rid,server_id=self.registry.server_id,elapsed_ms=int((time.time()-started)*1000))
        meta=dict(stage='dispatch',id=rid,ok=value['ok'],error_code=value.get('error_code'),elapsed_ms=value['elapsed_ms'])
        if not value['ok']:
            import sys
            print(canonical(meta),file=sys.stderr)
        if self.reporter:
            try:self.reporter(meta)
            except Exception:value['diagnostic_delivery_failed']=True
        if deadline is not None and time.time()>=deadline:
            failed=value.get('diagnostic_delivery_failed',False)
            value=error_response('timeout',started,rid)
            value.update(server_id=self.registry.server_id,diagnostic_delivery_failed=failed)
        if len(canonical(value).encode())>131072:
            value=error_response('response_too_large',started,rid);value['server_id']=self.registry.server_id
        return value

    def build(self):
        with self.lock:
            self._parts()
            result=self.catalog.build(self.vectors.build)
            self.search.snapshot.refresh()
            return result

    def step(self):
        if self.local or self.directory is None:raise RecallError('config_error','ipc_directory')
        self.directory.mkdir(parents=True,exist_ok=True)
        paths=sorted(self.directory.glob('req_*.json'),key=lambda p:p.stat().st_mtime)
        for path in paths[:128]:
            rid=path.stem[4:]
            if not re.fullmatch('[a-f0-9]{32}',rid) or path.is_symlink():continue
            claim=path.with_name('processing_'+rid+'.json')
            try:os.replace(path,claim)
            except FileNotFoundError:continue
            try:
                if claim.stat().st_size>16384:raise RecallError('invalid_request')
                req=load_json(claim)
                if not isinstance(req,dict) or req.get('id')!=rid:raise RecallError('invalid_request')
                result=self.dispatch(req)
            except RecallError:result=self._finish(error_response('invalid_request',request_id=rid),rid,time.time())
            finally:claim.unlink(missing_ok=True)
            atomic_json(self.directory/('res_'+rid+'.json'),result)

    def sweep(self):
        if self.directory:
            for pattern in ('req_*.json','res_*.json','processing_*.json','req_*.tmp','*.tmp-*'):
                for path in self.directory.glob(pattern):
                    if not path.is_symlink() and time.time()-path.stat().st_mtime>600:path.unlink(missing_ok=True)
        if self.source:self.source.cursors.sweep()

    def run(self,stop=None):
        if self.local or self.directory is None:raise RecallError('config_error','ipc_directory')
        self.directory.mkdir(parents=True,exist_ok=True)
        with ProcessLock(self.directory/'serve.lock'):
            last=0
            while not self.closed and (stop is None or not stop.is_set()):
                self.step()
                if time.time()-last>60:self.sweep();last=time.time()
                if stop is not None:stop.wait(.05)
                else:time.sleep(.05)

    def close(self):
        self.closed=True
        if self.source:self.source.close()
