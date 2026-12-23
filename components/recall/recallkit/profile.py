"""Validated per-instance configuration. Never changes process environment."""
import copy
import math
import re
from pathlib import Path
from zoneinfo import ZoneInfo
from .common import (RecallError, checked_path, fields, fingerprint, load_json, number,
                     plain_path, strings)

POLICY_LISTS = ('fillers', 'tail_fillers', 'stopwords', 'protected_names',
                'negative_markers', 'triggers', 'exclude_triggers', 'temporal_modifiers', 'doc_triggers')
POLICY_KEYS = (*POLICY_LISTS, 'schema_version', 'asr_corrections', 'synonyms',
               'keyword_limit', 'token_mode', 'join_drive_space', 'semantic_mode',
               'exact_slots', 'ranking', 'time', 'tail', 'language_file', 'bridge_minutes')
DEFAULT_RANK = dict(method='rrf', weights=dict(coverage=50, lexical=20, semantic=20,
                    phrase=5, recency=5, heat=3), idf_enabled=False, idf_cap=4, half_life_days=30,
                    summary_penalty=8, negative_penalty=4, phrase_window=80,
                    max_variants=3, choice_margin=3, choice_relative_margin=0.05, check_distance=0.51)
DEFAULT_PERIODS = dict(morning=[5, 12], afternoon=[12, 17], evening=[17, 20],
                       night=[20, 24], late_night=[0, 5])
DEFAULT_TAIL = dict(enabled=True, max_bytes_per_source=524288, max_total_bytes=1048576,
                    max_files=2)
RESERVED = frozenset((
    'help', 'version', 'settings', 'owner', 'aru', 'me', 'actor', 'kind', 'at', 'since',
    'until', 'source', 'cursor', 'compact', 'boundary', 'session', 'full', 'limit',
    'chars', 'around', 'before', 'after', 'json', 'explain', 'timeline', 'must',
    'intent', 'mode', 'build', 'serve', 'cc', 'lang', 'registry', 'self', 'all', 'minutes', 'before-minutes', 'before_minutes',
    'after-minutes', 'after_minutes', 'all-time', 'all_time', 'heat',
    'user', 'ai', 'talk', 'action', 'book', 'all-agents', 'from', 'to', 'pair', 'session-id',
    'open', 'next', 'half', 'first-half', 'first_half', 'second-half', 'second_half', 'hot', 'diag'))
PROFILE_KEYS = ('schema_version', 'profile_id', 'user_id', 'self_owner', 'user_name',
                'ai_name', 'timezone', 'record_sources', 'endpoints', 'query_policy',
                'client_id', 'default_owner', 'search_scope', 'limits', 'legacy_cc',
                'diagnostic', 'session_provider', 'display_language')
PROFILE_REQUIRED = PROFILE_KEYS[:11]
LIMITS = dict(manual_ms=(8000, 1, 8000), auto_ms=(2000, 1, 2000), limit=(6, 1, 6),
              chars=(12000, 1000, 12000), before=(0, 0, 20), after=(0, 0, 20))
HEX64 = re.compile(r'[0-9a-f]{64}')


def bad(field):
    return RecallError('config_error', field)


def identifier(value, field='identifier'):
    if not isinstance(value, str) or not value or any(c.isspace() or c in '/\\:' for c in value):
        raise bad(field)
    return value


def text_value(value, field):
    if not isinstance(value, str) or not value:
        raise bad(field)
    return value


def diagnostic_value(value):
    value = {} if value is None else value
    fields(value, ('adapter', 'target'))
    adapter, target = value.get('adapter', 'none'), value.get('target')
    if adapter != 'none' or target is not None:
        raise bad('diagnostic')
    return dict(adapter=adapter, target=target)


def load_policy(path):
    path = Path(path)
    obj = load_json(path)
    fields(obj, POLICY_KEYS)
    version = obj.get('schema_version', 1)
    if type(version) is not int or version != 1:
        raise bad('query_policy.schema_version')
    result = dict(schema_version=1)
    for key in POLICY_LISTS:
        result[key] = list(strings(obj.get(key, []), field=key))
    for key in ('asr_corrections', 'synonyms'):
        values = obj.get(key, {})
        if not isinstance(values, dict):
            raise bad(key)
        for word, replacement in values.items():
            if not word:
                raise bad(key)
            if key == 'synonyms':
                strings(replacement, field=key)
                if len(replacement) > 2:
                    raise bad(key)
            else:
                text_value(replacement, key)
        result[key] = copy.deepcopy(values)
    result['keyword_limit'] = number(obj.get('keyword_limit', 5), 1, 16, True,
                                     'config_error', 'keyword_limit')
    for key, default, choices in (('token_mode', 'legacy', ('legacy', 'technical')),
                                  ('semantic_mode', 'always', ('fallback', 'always'))):
        result[key] = obj.get(key, default)
        if result[key] not in choices:
            raise bad(key)
    result['join_drive_space'] = obj.get('join_drive_space', False)
    if type(result['join_drive_space']) is not bool:
        raise bad('join_drive_space')
    result['exact_slots'] = number(obj.get('exact_slots', 0), 0, 2, True,
                                   'config_error', 'exact_slots')
    custom = obj.get('ranking', {})
    fields(custom, DEFAULT_RANK)
    ranking = copy.deepcopy(DEFAULT_RANK)
    ranking.update(copy.deepcopy(custom))
    if ranking['method'] not in ('rrf', 'points'):
        raise bad('ranking.method')
    custom_weights=custom.get('weights',{})
    fields(custom_weights,DEFAULT_RANK['weights'])
    ranking['weights']=dict(DEFAULT_RANK['weights'],**custom_weights)
    for value in ranking['weights'].values():
        number(value, 0, math.inf, False, 'config_error', 'ranking.weights')
    if type(ranking['idf_enabled']) is not bool:
        raise bad('ranking.idf_enabled')
    for key, low in (('idf_cap', 1), ('summary_penalty', 0), ('negative_penalty', 0),
                     ('choice_margin', 0), ('check_distance', 0)):
        number(ranking[key], low, math.inf, False, 'config_error', 'ranking.' + key)
    number(ranking['half_life_days'], 0, math.inf, False, 'config_error', 'ranking.half_life_days')
    if ranking['half_life_days'] <= 0:
        raise bad('ranking.half_life_days')
    number(ranking['phrase_window'], 1, 10 ** 9, True, 'config_error', 'ranking.phrase_window')
    number(ranking['max_variants'], 1, 3, True, 'config_error', 'ranking.max_variants')
    number(ranking['choice_relative_margin'], 0, 1, False, 'config_error',
           'ranking.choice_relative_margin')
    if ranking['method'] == 'points' and result['exact_slots'] > 0:
        raise bad('exact_slots')
    result['bridge_minutes'] = number(obj.get('bridge_minutes', 30), 0, 120, True, 'config_error', 'bridge_minutes')
    result['ranking'] = ranking
    time_cfg = obj.get('time', {})
    fields(time_cfg, ('languages', 'yearless_date', 'periods'))
    languages = strings(time_cfg.get('languages', ['ja', 'en']), True, field='time.languages')
    if set(languages) - {'ja', 'en'}:
        raise bad('time.languages')
    if time_cfg.get('yearless_date', 'latest_past') != 'latest_past':
        raise bad('time.yearless_date')
    periods = copy.deepcopy(DEFAULT_PERIODS)
    custom_periods = time_cfg.get('periods', {})
    fields(custom_periods, DEFAULT_PERIODS)
    for label, hours in custom_periods.items():
        if not isinstance(hours, list) or len(hours) != 2:
            raise bad('time.periods')
        number(hours[0], 0, 24, True, 'config_error', 'time.periods')
        number(hours[1], 0, 24, True, 'config_error', 'time.periods')
        if hours[0] >= hours[1]:
            raise bad('time.periods')
        periods[label] = list(hours)
    result['time'] = dict(languages=list(languages), yearless_date='latest_past', periods=periods)
    tail = obj.get('tail', {})
    fields(tail, DEFAULT_TAIL)
    result['tail'] = dict(DEFAULT_TAIL, **tail)
    if type(result['tail']['enabled']) is not bool:
        raise bad('tail.enabled')
    for key in ('max_bytes_per_source', 'max_total_bytes', 'max_files'):
        number(result['tail'][key], 1, DEFAULT_TAIL[key], True, 'config_error', 'tail.' + key)
    language_path = Path(__file__).with_name('language.json')
    if 'language_file' in obj:
        language_path = checked_path(obj['language_file'], path.resolve().parent, 'language_file')
    language = load_json(language_path)
    keys = ('english_stopwords', 'summary_heads', 'help', 'headers')
    fields(language, keys, keys)
    strings(language['english_stopwords'], field='language.english_stopwords')
    strings(language['summary_heads'], field='language.summary_heads')
    fields(language['help'], ('ja', 'en'), ('ja', 'en'))
    for value in language['help'].values():
        text_value(value, 'language.help')
    fields(language['headers'], ('ja', 'en'), ('ja', 'en'))
    header_keys = ('search', 'read', 'needs_selection', 'empty', 'time_requires_date', 'check', 'names')
    for headers in language['headers'].values():
        fields(headers, header_keys, header_keys)
        for value in headers.values():
            text_value(value, 'language.headers')
    result['language'] = language
    result['language_file'] = str(language_path)
    return result


class Profile:
    def __init__(self, path, *, shared_snapshot=None):
        self.path = Path(path).resolve()
        from .shared_people import profile_options
        obj = profile_options(load_json(self.path), self.path, shared_snapshot)
        fields(obj, (*PROFILE_KEYS, 'no_record_owners'), PROFILE_REQUIRED)
        if type(obj['schema_version']) is not int or obj['schema_version'] != 3:
            raise bad('schema_version')
        parent = self.path.parent
        for key in ('profile_id', 'user_id', 'self_owner', 'client_id'):
            identifier(obj[key], key)
        for key in ('user_name', 'ai_name'):
            text_value(obj[key], key)
        if obj['ai_name'] == obj['user_name']:
            raise bad('names')
        try:
            self.tz = ZoneInfo(obj['timezone'])
        except (ValueError, KeyError, TypeError) as error:
            raise bad('timezone') from error
        owners, aliases = {}, {}
        if not isinstance(obj['record_sources'], list) or not obj['record_sources']:
            raise bad('record_sources')
        for entry in obj['record_sources']:
            fields(entry, ('owner', 'names', 'endpoint'), ('owner', 'names', 'endpoint'))
            owner = identifier(entry['owner'], 'record_sources.owner')
            if owner in owners or owner in ('self', 'all'):
                raise bad('record_sources.owner')
            for name in strings(entry['names'], True, field='record_sources.names'):
                if name in RESERVED or name in aliases:
                    raise bad('alias')
                aliases[name] = owner
            owners[owner] = dict(owner=owner, names=list(entry['names']),
                                 endpoint=identifier(entry['endpoint'], 'record_sources.endpoint'))
        if any(name in owners and name != owner for name, owner in aliases.items()):
            raise bad('alias')
        if aliases.get(obj['ai_name']) != obj['self_owner']:
            raise bad('self_owner')
        endpoints = obj['endpoints']
        if not isinstance(endpoints, dict) or len(endpoints) != 1:
            raise bad('endpoints')
        (endpoint_id, raw), = endpoints.items()
        identifier(endpoint_id, 'endpoints')
        if not isinstance(raw, dict):
            raise bad('endpoint')
        if raw.get('kind') == 'local':
            fields(raw, ('kind', 'registry'), ('kind', 'registry'))
            endpoint = dict(kind='local', registry=str(checked_path(raw['registry'], parent,
                                                                    'endpoint.registry')))
        elif raw.get('kind') == 'file_ipc':
            keys = ('kind', 'directory', 'server_id', 'protocol', 'registry_fingerprint')
            fields(raw, keys, keys)
            if type(raw['protocol']) is not int or raw['protocol'] != 3:
                raise bad('endpoint.protocol')
            if not isinstance(raw['registry_fingerprint'], str) or not HEX64.fullmatch(raw['registry_fingerprint']):
                raise bad('endpoint.registry_fingerprint')
            endpoint = dict(kind='file_ipc',
                            directory=str(checked_path(raw['directory'], parent, 'endpoint.directory')),
                            server_id=identifier(raw['server_id'], 'endpoint.server_id'),
                            protocol=3, registry_fingerprint=raw['registry_fingerprint'])
        else:
            raise bad('endpoint.kind')
        if any(o['endpoint'] != endpoint_id for o in owners.values()):
            raise bad('record_sources.endpoint')
        scope = list(strings(obj.get('search_scope', [obj['self_owner']]), True, field='search_scope'))
        if set(scope) - owners.keys():
            raise bad('search_scope')
        policy = load_policy(checked_path(obj['query_policy'], parent, 'query_policy'))
        limits_in = obj.get('limits', {})
        fields(limits_in, LIMITS)
        limits = {key: number(limits_in.get(key, default), low, high, True,
                              'config_error', 'limits.' + key)
                  for key, (default, low, high) in LIMITS.items()}
        provider = obj.get('session_provider', {'mode': 'explicit'})
        fields(provider, ('mode', 'path'), ('mode',))
        if provider['mode'] == 'explicit' and 'path' not in provider:
            session_provider = dict(mode='explicit', path=None)
        elif provider['mode'] == 'json':
            session_provider = dict(mode='json', path=str(checked_path(
                provider.get('path'), parent, 'session_provider.path')))
        else:
            raise bad('session_provider')
        display_language = obj.get('display_language', 'en')
        if display_language not in ('ja', 'en'):
            raise bad('display_language')
        legacy_cc = obj.get('legacy_cc')
        if legacy_cc is not None:
            fields(legacy_cc, ('python', 'script'), ('python', 'script'))
            legacy_cc = {key: str(plain_path(legacy_cc[key], parent, 'legacy_cc.' + key))
                         for key in ('python', 'script')}
            if not all(Path(value).is_file() for value in legacy_cc.values()):
                raise bad('legacy_cc')
        self._no_records = set(strings(obj.get('no_record_owners', []), field='no_record_owners'))
        self._data = dict(
            profile_id=obj['profile_id'], user_id=obj['user_id'], self_owner=obj['self_owner'],
            client_id=obj['client_id'], user_name=obj['user_name'], ai_name=obj['ai_name'],
            timezone=obj['timezone'], owners=owners, aliases=aliases, scope=scope,
            endpoint_id=endpoint_id, endpoint=endpoint, policy=policy, limits=limits,
            session_provider=session_provider, display_language=display_language,
            legacy_cc=legacy_cc, diagnostic=diagnostic_value(obj.get('diagnostic')),
            default_owner=obj.get('default_owner', 'self'))
        try:
            self.resolve_owner(self._data['default_owner'])
        except RecallError as error:
            raise bad('default_owner') from error
        self.policy_fingerprint = fingerprint(policy)
        self._context = dict(profile_id=obj['profile_id'], user_id=obj['user_id'],
                             self_owner=obj['self_owner'], timezone=obj['timezone'],
                             search_scope=list(scope), limits=dict(limits),
                             policy_fingerprint=self.policy_fingerprint)
        self.profile_fingerprint = fingerprint(self._context)

    def value(self, name):
        return copy.deepcopy(self._data[name])

    def context(self):
        return copy.deepcopy(self._context)

    def resolve_owner(self, owner):
        if not isinstance(owner, str) or not owner:
            raise RecallError('invalid_owner')
        data = self._data
        resolved = data['self_owner'] if owner == 'self' else data['aliases'].get(owner, owner)
        if resolved in self._no_records:
            raise RecallError('no_records')
        if resolved != 'all' and resolved not in data['scope']:
            raise RecallError('invalid_owner')
        return resolved
