"""Shared person registrations and explicit per-client search scope."""
import errno
import os
import time
from .common import RecallError, checked_path, load_json


def retry_windows_sharing(operation, *args):
    """Retry only transient Windows contention between a reader and an atomic replace."""
    for attempt in range(8):
        try:
            return operation(*args)
        except (OSError, RecallError) as error:
            cause = error.__cause__ if isinstance(error, RecallError) else error
            contended = os.name == 'nt' and (
                getattr(cause, 'winerror', None) in (5, 32, 33)
                or getattr(cause, 'errno', None) == errno.EACCES)
            if attempt == 7 or not contended:
                raise
            time.sleep(.01 * (attempt + 1))


def _people(document, path, snapshot):
    target = checked_path(document.pop('shared_people'), path.parent, 'shared_people')
    # The snapshot must belong to the configured registration file.
    if snapshot is not None and target != snapshot[0]:
        raise RecallError('config_error', 'shared_people.target')
    shared = retry_windows_sharing(load_json, target if snapshot is None else snapshot[1])
    if (not isinstance(shared, dict) or type(shared.get('version')) is not int
            or shared['version'] != 1 or not isinstance(shared.get('people'), dict)):
        raise RecallError('config_error', 'shared_people')
    people = shared['people']
    for person, row in people.items():
        if not isinstance(row, dict) or not row.get('owner') or not row.get('names'):
            raise RecallError('config_error', 'shared_people.' + person)
        sources = row.get('sources', [])
        if not isinstance(sources, list) or any(
                not isinstance(source, dict) or source.get('owner') != row['owner'] for source in sources):
            raise RecallError('config_error', 'shared_people.sources.' + person)
        if 'read_ids' in row:
            ids = row['read_ids']
            if (not isinstance(ids, list) or person not in ids
                    or any(not isinstance(item, str) or item not in people for item in ids)):
                raise RecallError('config_error', 'shared_people.read_ids.' + person)
    return shared, target


def registry_options(document, path, snapshot=None):
    if 'shared_people' not in document:
        if snapshot is not None:
            raise RecallError('config_error', 'shared_people.target')
        return document
    shared, _ = _people(document, path, snapshot)
    people = shared['people']
    document['source_registry'] = [source for row in people.values() for source in row.get('sources', [])]
    document['clients'] = {
        person: dict(shared['client_defaults'], profile_id=person, self_owner=row['owner'],
                     search_scope=[people[item]['owner'] for item in row['read_ids'] if people[item].get('sources')],
                     query_policy=str(path.with_name('policy.json')))
        for person, row in people.items() if 'read_ids' in row and row.get('sources')
    }
    return document


def _record_sources(shared, row, endpoint_id):
    people = shared['people']
    listed = [people[item] for item in row['read_ids'] if people[item].get('sources')]
    silent = [other for other in people.values() if not other.get('sources')]
    entries = [dict(owner=other['owner'], names=list(other['names']), endpoint=endpoint_id)
               for other in listed + silent]
    return entries, [other['owner'] for other in silent]


def profile_options(document, path, snapshot=None):
    if 'shared_people' not in document:
        if snapshot is not None:
            raise RecallError('config_error', 'shared_people.target')
        return document
    shared, _ = _people(document, path, snapshot)
    people = shared['people']
    row = people.get(document.get('client_id'))
    if row is None or row['owner'] != document.get('self_owner') or 'read_ids' not in row:
        raise RecallError('config_error', 'shared_people.self_owner')
    if not row.get('sources'):
        raise RecallError('no_records', 'shared_people.sources')
    endpoint_id, endpoint = next(iter(document['endpoints'].items()))
    document['search_scope'] = [people[item]['owner'] for item in row['read_ids'] if people[item].get('sources')]
    document['record_sources'], document['no_record_owners'] = _record_sources(shared, row, endpoint_id)
    from .registry import Registry
    connection = checked_path(document.pop('connection_registry'), path.parent, 'connection_registry')
    registry = Registry(connection, shared_snapshot=snapshot)
    if endpoint['server_id'] != registry.server_id:
        raise RecallError('config_error', 'shared_people.server_id')
    retreat = shared.get('retreat_second_to_first', False)
    if type(retreat) is not bool:
        raise RecallError('config_error', 'shared_people.retreat_second_to_first')
    if retreat and row.get('usual_library') == 2 and connection.parents[1].name == 'recall_v3_second':
        registry = retreat_registry(connection, snapshot)
        endpoint['directory'] = str(registry.ipc_dir)
        endpoint['server_id'] = registry.server_id
    endpoint['registry_fingerprint'] = registry.digest
    return document


def retreat_registry(connection, snapshot):
    from .registry import Registry
    first = connection.parents[2] / 'recall_v3' / 'library' / 'registry.json'
    reference = load_json(first).get('shared_people')
    if (snapshot is not None and reference is not None
            and checked_path(reference, first.parent, 'shared_people') == snapshot[0]):
        return Registry(first, shared_snapshot=snapshot)
    return Registry(first)
