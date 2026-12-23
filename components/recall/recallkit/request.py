"""Request checks shared by API, CLI and server. Date words in queries are P4 (time_query)."""
import re
from datetime import datetime
from .common import RecallError, epoch, load_json, number

COMMON = ('version', 'op', 'owner', 'actors', 'who', 'kind', 'session', 'since', 'until',
          'mode', 'cursor', 'chars', 'page_size', 'explain')
SEARCH = COMMON + ('query', 'limit', 'must', 'exclude', 'intent', 'timeline', 'semantic_mode', 'heat')
READ = COMMON + ('read_mode', 'ref', 'at', 'before', 'after', 'compact_n', 'before_minutes', 'after_minutes', 'latest_session')
TOKEN = re.compile(r'[A-Za-z0-9_-]+\.[0-9a-f]{64}')
DATE = re.compile(r'\d{4}-\d{2}-\d{2}')


def bad(field):
    return RecallError('invalid_request', field)


def choice(value, field, choices):
    if value not in choices:
        raise bad(field)
    return value


def flag(value, field):
    if type(value) is not bool:
        raise bad(field)
    return value


def text(value, field, high):
    if not isinstance(value, str) or not 1 <= len(value) <= high:
        raise bad(field)
    return value


def word_list(value, field):
    if not isinstance(value, list) or any(not isinstance(v, str) or not v for v in value) or len(set(value)) != len(value):
        raise bad(field)
    return list(value)


def kinds(value):
    value = word_list([value] if isinstance(value, str) else value, 'kind')
    if not value or set(value) - {'text', 'action', 'doc'}:
        raise bad('kind')
    return sorted(value)


def moment(value, tz, field, date_allowed=True):
    if not isinstance(value, str):
        raise bad(field)
    try:
        if DATE.fullmatch(value):
            if not date_allowed:
                raise bad(field)
            return datetime.fromisoformat(value).replace(tzinfo=tz).timestamp()
        return epoch(value)
    except (ValueError, RecallError) as error:
        if isinstance(error, RecallError) and error.code == 'invalid_request':
            raise
        raise RecallError('invalid_time', field) from error


def ref_value(value):
    if not isinstance(value, dict):
        raise bad('ref')
    return value


def check(name, value, profile, limits):
    tz = profile.tz
    table = {
        'owner': lambda v: profile.resolve_owner(v),
        'actors': lambda v: word_list(v, 'actors'),
        'who': lambda v: choice(v, 'who', ('both', 'user', 'self', 'ai')),
        'kind': kinds,
        'session': lambda v: text(v, 'session', 16384),
        'since': lambda v: moment(v, tz, 'since'),
        'until': lambda v: moment(v, tz, 'until'),
        'mode': lambda v: choice(v, 'mode', ('manual', 'auto')),
        'chars': lambda v: number(v, 1000, limits['chars'], True, field='chars'),
        'page_size': lambda v: number(v, 1, 30, True, field='page_size'),
        'explain': lambda v: flag(v, 'explain'),
        'query': lambda v: text(v, 'query', 2000),
        'limit': lambda v: number(v, 1, limits['limit'], True, field='limit'),
        'must': lambda v: word_list(v, 'must'),
        'exclude': lambda v: word_list(v, 'exclude'),
        'intent': lambda v: choice(v, 'intent', ('event', 'current')),
        'timeline': lambda v: flag(v, 'timeline'),
        'heat': lambda v: None if v is None else text(v, 'heat', 64),
        'semantic_mode': lambda v: choice(v, 'semantic_mode', ('fallback', 'always')),
        'read_mode': lambda v: choice(v, 'read_mode', ('range', 'anchor', 'latest', 'compact', 'session_previous')),
        'ref': ref_value,
        'at': lambda v: moment(v, tz, 'at', date_allowed=False),
        'before': lambda v: number(v, 0, 20, True, field='before'),
        'after': lambda v: number(v, 0, 20, True, field='after'),
        'before_minutes': lambda v: number(v, 0, 1440, True, field='minutes'),
        'after_minutes': lambda v: number(v, 0, 1440, True, field='minutes'),
        'latest_session': lambda v: flag(v, 'latest_session'),
        'compact_n': lambda v: number(v, 1, 1000000, True, field='compact_n'),
    }
    return table[name](value)


def provided_session(profile):
    provider = profile.value('session_provider')
    if provider['mode'] != 'json':
        raise RecallError('boundary_unavailable', 'session')
    obj = load_json(provider['path'])
    if not isinstance(obj, dict) or set(obj) != {'owner', 'session'} or obj['owner'] != profile.value('self_owner'):
        raise bad('session_provider')
    return text(obj['session'], 'session', 16384)


def validate_request(value, profile, now):
    if not isinstance(value, dict):
        raise bad('request')
    op = value.get('op')
    if op not in ('search', 'read'):
        raise bad('op')
    if set(value) - set(SEARCH if op == 'search' else READ):
        raise bad('unknown_field')
    version = value.get('version', 3)
    if type(version) is not int or version != 3:
        raise bad('version')
    limits = profile.value('limits')
    given = {k: check(k, v, profile, limits) for k, v in value.items()
             if k not in ('version', 'op', 'cursor')}
    if 'cursor' in value:
        if 'before_minutes' in given or 'after_minutes' in given:raise bad('minutes')
        if op != 'read':
            raise bad('cursor')
        token = value['cursor']
        if not isinstance(token, str) or len(token) > 4096 or not TOKEN.fullmatch(token):
            raise RecallError('invalid_cursor')
        return dict(version=3, op='read', cursor=token, explicit=given, now=now)
    r = dict(given)
    r.setdefault('owner', profile.resolve_owner(profile.value('default_owner')))
    r.setdefault('actors', [])
    r.setdefault('who', 'both')
    if r['actors'] and r['who'] != 'both':
        raise bad('actors')
    for key, default in (('session', None), ('since', None), ('until', None), ('mode', 'manual'),
                         ('chars', limits['chars']), ('page_size', 30), ('explain', False)):
        r.setdefault(key, default)
    if (r['since'] is None) != (r['until'] is None):
        raise bad('period')
    if r['since'] is not None and r['since'] >= r['until']:
        raise RecallError('invalid_time', 'period')
    r['deadline_ms'] = limits['manual_ms' if r['mode'] == 'manual' else 'auto_ms']
    if op == 'search':
        if 'query' not in r:
            raise bad('query')
        for key, default in (('limit', limits['limit']), ('must', []), ('exclude', []), ('intent', 'event'),
                             ('timeline', False),
                             ('semantic_mode', profile.value('policy')['semantic_mode'])):
            r.setdefault(key, default)
        r.setdefault('kind', ['text', 'action'])
    else:
        if 'read_mode' not in r:
            raise bad('read_mode')
        mode = r['read_mode']
        r.setdefault('ref', None)
        r.setdefault('at', None)
        if mode == 'anchor' and (r['ref'] is None) == (r['at'] is None):
            raise bad('anchor')
        if mode != 'anchor' and (r['ref'] is not None or r['at'] is not None):
            raise bad(mode)
        if mode == 'range' and r['since'] is None and r['session'] is None:
            raise bad('range')
        if mode in ('latest', 'compact', 'session_previous') and r['owner'] == 'all':
            raise bad('owner')
        r.setdefault('latest_session', False)
        if mode not in ('compact', 'session_previous') and r['latest_session']:raise bad('latest_session')
        if mode in ('compact', 'session_previous') and r['session'] is None and not r['latest_session']:
            if r['owner'] != profile.value('self_owner'):
                raise bad('session')
            r['session'] = provided_session(profile)
        if mode in ('range', 'compact', 'session_previous') and ('before' in given or 'after' in given):
            raise bad('before')
        if mode != 'compact' and 'compact_n' in given:
            raise bad('compact_n')
        if mode!='anchor' and ('before_minutes' in given or 'after_minutes' in given):raise bad('minutes')
        r.setdefault('before_minutes', 0)
        r.setdefault('after_minutes', 0)
        r.setdefault('before', limits['before'])
        r.setdefault('after', limits['after'])
        r.setdefault('compact_n', 1)
        if 'kind' not in r:
            r['kind'] = None if (mode == 'anchor' and r['ref'] is not None) else ['text']
    r.update(version=3, op=op, cursor=None, now=now)
    return r
