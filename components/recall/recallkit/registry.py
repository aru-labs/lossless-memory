"""One independent registry per memory service; all ownership is data."""
import copy
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from .common import RecallError, checked_path, epoch, fields, fingerprint, load_json, number, strings
from .profile import bad, diagnostic_value, identifier, load_policy, text_value

REGISTRY_KEYS = ('schema_version', 'server_id', 'timezone', 'catalog_dir', 'source_registry',
                 'clients', 'ipc_directory', 'model', 'legacy_v2', 'query_defaults',
                 'diagnostic', 'exclusion', 'build_interval', 'migration', 'heat', 'session_marks')
SOURCE_KEYS = ('source_id', 'owner', 'prefix', 'root', 'format', 'user_actors', 'self_actors',
               'aliases', 'allowed_kinds', 'vector_group', 'legacy_vector_db', 'context',
               'enabled', 'from', 'to', 'fallback_for', 'overlap_key', 'duplicate_policy',
               'model_name', 'boundary', 'ownership', 'raw_source')
FORMATS = ('seven_field_daily', 'plain', 'claude_code', 'codex')
OVERLAP_KEY = ['owner', 'session', 'ts', 'actor', 'kind']
MODEL_DEFAULT = dict(enabled=False, id='intfloat/multilingual-e5-small', dim=384,
                     query_prefix='query: ', passage_prefix='passage: ', revision=None,
                     device='cpu', cache_dir=None, offline=True, batch_size=8,
                     encoder_adapter='standalone')
QUERY_DEFAULTS = dict(candidate_limit=68, rrf_k=60, semantic_reserve_ms=300, cache_seconds=60)
CLIENT_KEYS = ('profile_id', 'user_id', 'self_owner', 'search_scope', 'allowed_kinds',
               'auto_enabled', 'query_policy')
BOUNDARY_MODES = ('none', 'codex_event', 'claude_meta', 'external_marks')
DATE = re.compile(r'\d{4}-\d{2}-\d{2}')


def overlaps(a, b):
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def period(value, tz, field):
    if value is None:
        return None
    if not isinstance(value, str):
        raise bad(field)
    try:
        if DATE.fullmatch(value):
            value = datetime.fromisoformat(value).replace(tzinfo=tz).isoformat()
        epoch(value)
    except (ValueError, RecallError) as error:
        raise bad(field) from error
    return value


def kind_list(value, field):
    kinds = list(strings(value, True, field=field))
    if set(kinds) - {'text', 'action', 'doc'}:
        raise bad(field)
    return kinds


class Registry:
    def __init__(self, path, *, shared_snapshot=None):
        self.path = Path(path).resolve()
        from .shared_people import registry_options
        obj = registry_options(load_json(self.path), self.path, shared_snapshot)
        fields(obj, REGISTRY_KEYS, REGISTRY_KEYS[:6])
        if type(obj['schema_version']) is not int or obj['schema_version'] != 3:
            raise bad('registry.schema_version')
        parent = self.path.parent
        self.server_id = identifier(obj['server_id'], 'server_id')
        try:
            self.tz = ZoneInfo(obj['timezone'])
        except (ValueError, KeyError, TypeError) as error:
            raise bad('timezone') from error
        self.catalog_dir = checked_path(obj['catalog_dir'], parent, 'catalog_dir')
        ipc = obj.get('ipc_directory')
        self.ipc_dir = checked_path(ipc, parent, 'ipc_directory') if ipc is not None else None
        model_in = obj.get('model', {})
        fields(model_in, MODEL_DEFAULT)
        model = dict(MODEL_DEFAULT, **copy.deepcopy(model_in))
        for key in ('enabled', 'offline'):
            if type(model[key]) is not bool:
                raise bad('model.' + key)
        for key in ('id', 'device'):
            text_value(model[key], 'model.' + key)
        for key in ('query_prefix', 'passage_prefix'):
            if not isinstance(model[key], str):
                raise bad('model.' + key)
        if model['revision'] is not None:
            text_value(model['revision'], 'model.revision')
        if model['enabled'] and model['revision'] is None:
            raise bad('model.revision')
        number(model['dim'], 1, 65536, True, 'config_error', 'model.dim')
        number(model['batch_size'], 1, 64, True, 'config_error', 'model.batch_size')
        if model['encoder_adapter'] not in ('standalone', 'shared'):
            raise bad('model.encoder_adapter')
        if model['cache_dir'] is not None:
            model['cache_dir'] = str(checked_path(model['cache_dir'], parent, 'model.cache_dir'))
        self.model = model
        derived = [p for p in (self.catalog_dir, self.ipc_dir,
                               Path(model['cache_dir']) if model['cache_dir'] else None) if p]
        if not isinstance(obj['source_registry'], list) or not obj['source_registry']:
            raise bad('source_registry')
        self.sources, self.source_owners, self.owners, self.aliases = {}, {}, set(), {}
        roots, prefixes = [], set()
        for raw in obj['source_registry']:
            fields(raw, SOURCE_KEYS, SOURCE_KEYS[:7])
            entry = copy.deepcopy(raw)
            sid = identifier(entry['source_id'], 'source_id')
            prefix = entry['prefix']
            if not isinstance(prefix, str) or not prefix or any(p in ('', '.', '..') for p in prefix.split('/')) or '\\' in prefix or ':' in prefix:
                raise bad('prefix')
            if sid in self.sources or prefix in prefixes:
                raise bad('source_id')
            fmt = entry['format']
            if fmt not in FORMATS:
                raise RecallError('feature_not_enabled', 'source.format')
            root = checked_path(entry['root'], parent, 'source.root')
            if not root.is_dir():
                if shared_snapshot is not None:
                    raise bad(f'source.root ({sid}): 記録の保存先が見つかりません')
                raise bad('source.root')
            if any(overlaps(root, r) for r in roots):
                raise bad('overlapping_sources')
            if any(overlaps(root, d) for d in derived):
                raise bad('source_overlaps_derived')
            entry['root'] = str(root)
            self_actors = list(strings(entry['self_actors'], True, field='self_actors'))
            if not isinstance(entry['user_actors'], dict) or not entry['user_actors']:
                raise bad('user_actors')
            for uid, actors in entry['user_actors'].items():
                identifier(uid, 'user_actors')
                strings(actors, True, field='user_actors')
            if fmt != 'seven_field_daily' and (len(self_actors) != 1 or len(entry['user_actors']) != 1 or len(next(iter(entry['user_actors'].values()))) != 1):
                raise bad('raw_source_actor_mapping')
            ownership = entry.get('ownership', {'mode': 'fixed'})
            if isinstance(ownership, dict) and ownership.get('mode') == 'paired':
                keys = ('mode', 'assistant_owners', 'user_actors')
                fields(ownership, keys, keys)
                assistant = ownership['assistant_owners']
                if fmt != 'seven_field_daily' or entry['owner'] is not None or not isinstance(assistant, dict) or not assistant:
                    raise bad('ownership')
                owners_here = {identifier(o, 'ownership.assistant_owners') for o in assistant.values()}
                if set(assistant) != set(self_actors):
                    raise bad('ownership.assistant_owners')
                user_union = {a for actors in entry['user_actors'].values() for a in actors}
                if set(strings(ownership['user_actors'], True, field='ownership.user_actors')) - user_union:
                    raise bad('ownership.user_actors')
                if entry.get('aliases'):
                    raise bad('aliases')
                entry['ownership'] = dict(mode='paired', assistant_owners=dict(assistant),
                                          user_actors=list(ownership['user_actors']))
            else:
                fields(ownership, ('mode',), ('mode',))
                if ownership['mode'] != 'fixed':
                    raise bad('ownership')
                owners_here = {identifier(entry['owner'], 'owner')}
                entry['ownership'] = dict(mode='fixed')
            entry['allowed_kinds'] = kind_list(entry.get('allowed_kinds', ['text', 'action']), 'allowed_kinds')
            entry.setdefault('vector_group', 'hoka')
            if entry['vector_group'] not in ('main', 'hoka', 'none'):
                raise bad('vector_group')
            if entry.get('legacy_vector_db') is not None:
                entry['legacy_vector_db'] = str(checked_path(entry['legacy_vector_db'], parent, 'legacy_vector_db'))
                if not Path(entry['legacy_vector_db']).is_file():
                    raise bad('legacy_vector_db')
            else:
                entry['legacy_vector_db'] = None
            if entry['vector_group'] == 'main' and not entry['legacy_vector_db']:
                raise bad('legacy_vector_db')
            entry.setdefault('context', 'same-session-v2')
            if entry['context'] not in ('same-session-v2', 'legacy'):
                raise bad('context')
            entry.setdefault('enabled', True)
            if type(entry['enabled']) is not bool:
                raise bad('enabled')
            entry['from'] = period(entry.get('from'), self.tz, 'source.from')
            entry['to'] = period(entry.get('to'), self.tz, 'source.to')
            if entry['from'] and entry['to'] and epoch(entry['from']) >= epoch(entry['to']):
                raise bad('source.period')
            if entry.setdefault('overlap_key', list(OVERLAP_KEY)) != OVERLAP_KEY:
                raise bad('overlap_key')
            if entry.setdefault('duplicate_policy', 'skip_equal_or_report_conflict') != 'skip_equal_or_report_conflict':
                raise bad('duplicate_policy')
            if entry.setdefault('model_name', None) is not None:
                text_value(entry['model_name'], 'model_name')
            boundary = entry.get('boundary', {'mode': 'none'})
            fields(boundary, ('mode', 'path'), ('mode',))
            if boundary['mode'] not in BOUNDARY_MODES:
                raise bad('boundary.mode')
            if boundary['mode'] == 'external_marks':
                marks = checked_path(boundary.get('path'), parent, 'boundary.path')
                if not marks.is_file():
                    raise bad('boundary.path')
                entry['boundary'] = dict(mode='external_marks', path=str(marks))
            elif boundary.get('path') is not None:
                raise bad('boundary.path')
            else:
                entry['boundary'] = dict(mode=boundary['mode'], path=None)
            entry.setdefault('fallback_for', None)
            entry.setdefault('raw_source', None)
            entry['aliases'] = list(strings(entry.get('aliases', []), field='aliases'))
            for alias in entry['aliases']:
                owner = next(iter(owners_here))
                if alias in self.aliases and self.aliases[alias] != owner:
                    raise bad('owner_alias')
                self.aliases[alias] = owner
            self.sources[sid] = entry
            self.source_owners[sid] = owners_here
            self.owners |= owners_here
            roots.append(root)
            prefixes.add(prefix)
        for sid, entry in self.sources.items():
            parent_id = entry['fallback_for']
            if parent_id is not None:
                target = self.sources.get(parent_id)
                if not target or entry['ownership']['mode'] != 'fixed' or target['ownership']['mode'] != 'fixed' or target['owner'] != entry['owner']:
                    raise bad('fallback_for')
            seen, current = set(), sid
            while current:
                if current in seen:
                    raise bad('source_cycle')
                seen.add(current)
                current = self.sources[current]['fallback_for']
            raw_id = entry['raw_source']
            if raw_id is not None:
                target = self.sources.get(raw_id)
                if (entry['format'] != 'seven_field_daily' or entry['ownership']['mode'] != 'fixed'
                        or not target or target['format'] not in ('claude_code', 'codex')
                        or target['ownership']['mode'] != 'fixed' or target['owner'] != entry['owner']
                        or target['raw_source'] is not None):
                    raise bad('raw_source')
        user_ids = {uid for entry in self.sources.values() for uid in entry['user_actors']}
        if not isinstance(obj['clients'], dict) or not obj['clients']:
            raise bad('clients')
        self.clients, self.policies = {}, {}
        for cid, raw in obj['clients'].items():
            identifier(cid, 'client_id')
            fields(raw, CLIENT_KEYS, tuple(k for k in CLIENT_KEYS if k != 'auto_enabled'))
            client = copy.deepcopy(raw)
            identifier(client['profile_id'], 'client.profile_id')
            if identifier(client['user_id'], 'client.user_id') not in user_ids:
                raise bad('client.user_id')
            if client['self_owner'] not in self.owners:
                raise bad('client.self_owner')
            if set(strings(client['search_scope'], True, field='client.search_scope')) - self.owners:
                raise bad('client.search_scope')
            client['allowed_kinds'] = kind_list(client['allowed_kinds'], 'client.allowed_kinds')
            client.setdefault('auto_enabled', False)
            if type(client['auto_enabled']) is not bool:
                raise bad('client.auto_enabled')
            policy_path = checked_path(client['query_policy'], parent, 'client.query_policy')
            client['query_policy'] = str(policy_path)
            self.policies[cid] = load_policy(policy_path)
            self.clients[cid] = client
        defaults = obj.get('query_defaults', {})
        fields(defaults, QUERY_DEFAULTS)
        if any(type(v) is not int or v != QUERY_DEFAULTS[k] for k, v in defaults.items()):
            raise bad('query_defaults')
        self.query_defaults = dict(QUERY_DEFAULTS)
        self.diagnostic = diagnostic_value(obj.get('diagnostic'))
        self.exclusion = copy.deepcopy(obj.get('exclusion', {}))
        fields(self.exclusion, ('patterns',))
        self.exclusion['patterns'] = list(strings(self.exclusion.get('patterns', []), field='exclusion.patterns'))
        for pattern in self.exclusion['patterns']:
            try:
                re.compile(pattern)
            except re.error as error:
                raise bad('exclusion.patterns') from error
        self.build_interval = number(obj.get('build_interval', 0), 0, 86400, True,
                                     'config_error', 'build_interval')
        legacy = copy.deepcopy(obj.get('legacy_v2', {'enabled': False}))
        legacy_keys = ('enabled', 'client_id', 'default_owner', 'auto_owner', 'scope')
        fields(legacy, legacy_keys, ('enabled',))
        if type(legacy['enabled']) is not bool:
            raise bad('legacy_v2.enabled')
        if legacy['enabled']:
            fields(legacy, legacy_keys, legacy_keys)
            if legacy['client_id'] not in self.clients:
                raise bad('legacy_v2.client_id')
            for key in ('default_owner', 'auto_owner'):
                if legacy[key] != 'all' and legacy[key] not in self.owners:
                    raise bad('legacy_v2.' + key)
            if set(strings(legacy['scope'], True, field='legacy_v2.scope')) - self.owners:
                raise bad('legacy_v2.scope')
        self.legacy = legacy
        migration = obj.get('migration')
        if migration is not None:
            migration = checked_path(migration, parent, 'migration')
            if not migration.is_file():
                raise bad('migration')
            migration = str(migration)
        self.migration = migration
        heat=copy.deepcopy(obj.get('heat',{}))
        fields(heat,('shelves','before','after'))
        shelves=heat.get('shelves',{})
        if not isinstance(shelves,dict):raise bad('heat.shelves')
        for shelf,words in shelves.items():
            if not isinstance(shelf,str) or not 1<=len(shelf)<=64:raise bad('heat.shelves')
            strings(words,field='heat.shelves')
        self.heat=dict(shelves=shelves,before=number(heat.get('before',4),0,10,True,'config_error','heat.before'),
                       after=number(heat.get('after',2),0,10,True,'config_error','heat.after'))
        # 2026-10-21 区切りの印の紙(--session 用)= 持ち主ごとに「区切りの記録(log)」と「Ver.3 の形に写した印(path)」。
        #   索引の指紋(index_hash)には入れない= 足しても索引は作り直さない。path は在る事(空でよい)。
        marks = copy.deepcopy(obj.get('session_marks', {}))
        fields(marks, ('skip_cwd_suffix', 'owners'))
        suffixes = list(strings(marks.get('skip_cwd_suffix', []), field='session_marks.skip_cwd_suffix'))
        owners_marks = {}
        raw_owners = marks.get('owners', {})
        if not isinstance(raw_owners, dict):
            raise bad('session_marks.owners')
        for owner, entry in raw_owners.items():
            if owner not in self.owners:
                raise bad('session_marks.owner')
            fields(entry, ('log', 'path', 'projects'), ('log', 'path'))
            marks_path = checked_path(entry['path'], parent, 'session_marks.path')
            if not marks_path.is_file():
                raise bad('session_marks.path')
            owners_marks[owner] = dict(log=str(checked_path(entry['log'], parent, 'session_marks.log')), path=str(marks_path))
            if 'projects' in entry:
                projects = checked_path(entry['projects'], parent, 'session_marks.projects')
                if not projects.is_dir(): raise bad('session_marks.projects')
                owners_marks[owner]['projects'] = str(projects)
        self.session_marks = dict(skip_cwd_suffix=suffixes, owners=owners_marks)
        self.effective = dict(
            schema_version=3, server_id=self.server_id, timezone=obj['timezone'], session_marks=self.session_marks,
            catalog_dir=str(self.catalog_dir), ipc_directory=str(self.ipc_dir) if self.ipc_dir else None,
            source_registry=[self.sources[s] for s in self.sources], clients=self.clients,
            model=self.model, legacy_v2=self.legacy, query_defaults=self.query_defaults,
            diagnostic=self.diagnostic, exclusion=self.exclusion,
            build_interval=self.build_interval, migration=self.migration, heat=self.heat)
        self.digest = fingerprint(dict(registry=self.effective, policies=self.policies))
        self._source_entries = sorted(self.sources.values(), key=lambda e: -len(e['prefix']))
        self._source_cache = {}
        self.registry_fingerprint = self.digest
        self.index_hash = fingerprint(dict(sources=self.effective['source_registry'], exclusion=self.exclusion, heat=self.heat))
        self.model_hash = fingerprint({k: self.model[k] for k in ('id', 'dim', 'query_prefix', 'passage_prefix', 'revision')})

    def owner(self, value):
        value = self.aliases.get(value, value)
        if value not in self.owners and value != 'all':
            raise RecallError('invalid_owner')
        return value

    def source_for(self, src):
        if src in self._source_cache:
            return self._source_cache[src]
        for entry in self._source_entries:
            if src.startswith(entry['prefix'] + '/'):
                self._source_cache[src] = entry
                return entry
        raise RecallError('invalid_source')
