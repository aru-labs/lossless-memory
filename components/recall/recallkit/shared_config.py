"""Publish one validated Recall registration document."""

import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from .api import check_local
from .common import ProcessLock, RecallError, atomic_json, checked_path, fields, fingerprint, load_json, sha, strings
from .profile import Profile, identifier
from .registry import Registry
from .shared_people import retreat_registry, retry_windows_sharing


def _target(registry_path, template):
    return checked_path(template.get('shared_people'), registry_path.parent, 'shared_people')


def _revision(path):
    try:
        return sha(retry_windows_sharing(path.read_bytes))
    except FileNotFoundError:
        return None


def _read_checkpoint(path):
    if not path.exists():
        return None
    state = retry_windows_sharing(load_json, path)
    if isinstance(state, dict) and set(state) in ({'published'}, {'previous', 'attempted'}):
        if all((key == 'previous' and value is None)
               or (isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value))
               for key, value in state.items()):
            return state
    raise RecallError('config_error', 'shared_people.revision')


def _commit_registration(target, staged, checkpoint, previous_checkpoint, revision):
    """Keep recovery unavailable while the published revision is ambiguous."""
    published = sha(staged.read_bytes())
    prior = staged.with_name('previous.json')
    if revision is not None:
        content = retry_windows_sharing(target.read_bytes)
        if sha(content) != revision:
            raise RecallError('stale_revision', 'shared_people changed during validation')
        prior.write_bytes(content)
    # 保護: 途中で止まったとき、古い版を最新の控えと誤認しないための記録。
    # Keep the rollback record tied to the registration revision.
    retry_windows_sharing(atomic_json, checkpoint, {'previous': revision, 'attempted': published})
    replaced = False
    try:
        retry_windows_sharing(os.replace, staged, target)
        replaced = True
        retry_windows_sharing(atomic_json, checkpoint, {'published': published})
    except OSError as error:
        try:
            if replaced:
                if revision is None:
                    target.unlink()
                else:
                    retry_windows_sharing(os.replace, prior, target)
            if previous_checkpoint is None:
                checkpoint.unlink()
            else:
                retry_windows_sharing(atomic_json, checkpoint, previous_checkpoint)
        except OSError as rollback_error:
            raise RecallError('publish_state_uncertain', f'{error} / rollback: {rollback_error}') from error
        raise


def _require_recoverable(target, revision, checkpoint, approved_revision):
    if checkpoint != {'published': approved_revision} or approved_revision is None:
        raise RecallError('config_error', 'backup is not the last confirmed publication')
    if revision is None:
        return
    try:
        retry_windows_sharing(load_json, target)
    except RecallError as error:
        if isinstance(error.__cause__, OSError):
            raise
    else:
        raise RecallError('config_error', 'recovery requires missing or unreadable configuration JSON')


def shared_config_revision(registry_path):
    """Return the revision before reading/editing a document, or None before initial setup."""
    path = Path(registry_path).resolve()
    return _revision(_target(path, load_json(path)))


def _identities(document):
    """Name-only identities participate in the same ownership checks as searchable people."""
    aliases, agents = {}, {}
    for person_id, person in document['people'].items():
        identifier(person_id, 'shared_people.person_id')
        owner = identifier(person['owner'], 'shared_people.owner')
        agent = identifier(person.get('agent_id', person_id), 'shared_people.agent_id').casefold()
        if agents.setdefault(agent, person_id) != person_id:
            raise RecallError('config_error', f'{person_id}: agent_id already assigned')
        for alias in [owner, *strings(person['names'], True, field=f'{person_id}: names')]:
            if aliases.setdefault(alias.casefold(), person_id) != person_id:
                raise RecallError('config_error', f'{person_id}: name already assigned')
    return aliases


def _validate_people(current, candidate, registration, previous, approved_sources, approved_retreat):
    aliases = _identities(registration)
    prior_people = previous['people'] if previous is not None else {}
    if previous is not None:
        for key in ('agent_directory', 'client_defaults'):
            if previous.get(key) != registration.get(key):
                raise RecallError('config_error', f'shared_people.{key} changed')
        for alias, person_id in _identities(previous).items():
            if aliases.get(alias) != person_id:
                raise RecallError('config_error', f'{person_id}: existing name removed or reassigned')
        for person_id, old in prior_people.items():
            row = registration['people'].get(person_id, {})
            for key in ('owner', 'agent_id', 'usual_library'):
                if row.get(key) != old.get(key):
                    raise RecallError('config_error', f'{person_id}: {key} changed')
            if not set(old['names']).issubset(row['names']):
                raise RecallError('config_error', f'{person_id}: existing name removed or reassigned')

    # 保護: 既存の索引は記録元の定義にひも付く。差し替えると誤った原文や索引停止につながる。
    old_sources = current.sources if current is not None else {}
    for source_id, old in old_sources.items():
        if candidate.sources.get(source_id) != old:
            raise RecallError('migration_required', f'{source_id}: existing source changed')
    added = {source['source_id']: fingerprint(source) for row in registration['people'].values()
             for source in row.get('sources', ()) if source['source_id'] not in old_sources}
    if not isinstance(approved_sources, dict) or added != approved_sources:
        raise RecallError('config_error', 'new record sources differ from approval')

    old_retreat = previous.get('retreat_second_to_first', False) if previous is not None else False
    retreat = registration.get('retreat_second_to_first', False)
    if type(retreat) is not bool or (retreat != old_retreat and approved_retreat is not retreat):
        raise RecallError('config_error', 'retreat differs from approval')


def _validate_scopes(current, candidate, approved_scopes):
    # 保護: 形式上正しい設定でも、承認との照合を外すと閲覧範囲が広がる。
    old_clients = current.clients if current is not None else {}
    removed = old_clients.keys() - candidate.clients.keys()
    if removed:
        raise RecallError('config_error', f'client removed: {min(removed)}')
    if not isinstance(approved_scopes, dict) or approved_scopes.keys() - candidate.clients.keys():
        raise RecallError('config_error', 'approved_scopes')
    for client_id, client in candidate.clients.items():
        scope = set(client['search_scope'])
        old_client = old_clients.get(client_id)
        baseline = set(old_client['search_scope']) if old_client else {client['self_owner']}
        if old_client and old_client['self_owner'] != client['self_owner']:
            raise RecallError('config_error', f'{client_id}: self_owner changed')
        if client_id in approved_scopes:
            baseline = set(strings(approved_scopes[client_id], True, field=f'{client_id}: approved scope'))
        if scope != baseline:
            raise RecallError('config_error', f'{client_id}: search scope differs from approval')


def _scope_sources(registry, scope):
    return {source_id: source for source_id, source in registry.sources.items()
            if registry.source_owners[source_id] & scope}


def _validate_profiles(registry, snapshot, current=None):
    if registry.ipc_dir is None or not registry.ipc_dir.is_dir():
        raise RecallError('config_error', 'ipc_directory')
    profiles = registry.path.with_name('profiles')
    first = None
    for client_id, client in registry.clients.items():
        try:
            profile_path = profiles / (client['profile_id'] + '.json')
            profile = Profile(profile_path, shared_snapshot=snapshot)
            if profile.value('client_id') != client_id:
                raise RecallError('config_mismatch', 'client_id')
            endpoint = profile.value('endpoint')
            destination = registry
            if endpoint.get('server_id') != registry.server_id:
                if first is None:
                    first = retreat_registry(registry.path, snapshot)
                destination = first
            check_local(profile, destination)
            if (destination.ipc_dir is None or not destination.ipc_dir.is_dir()
                    or endpoint.get('server_id') != destination.server_id
                    or endpoint.get('directory') != str(destination.ipc_dir)
                    or endpoint.get('registry_fingerprint') != destination.digest):
                raise RecallError('config_error', 'library endpoint')
            scope = set(profile.value('scope'))
            if scope != set(destination.clients[client_id]['search_scope']):
                raise RecallError('config_error', 'search scope')
            if registry.clients[client_id]['allowed_kinds'] != destination.clients[client_id]['allowed_kinds']:
                raise RecallError('config_error', 'allowed_kinds')
            if destination is not registry and _scope_sources(registry, scope) != _scope_sources(destination, scope):
                raise RecallError('config_error', 'retreat record sources differ')
            if current is not None and client_id in current.clients:
                before = Profile(profile_path).value('aliases')
                after = profile.value('aliases')
                if any(after[name] != before[name] for name in before.keys() & after.keys()):
                    raise RecallError('config_error', 'existing name reassigned')
        except RecallError as error:
            raise RecallError(error.code, f'{client_id}: {error.field or "profile"}') from error


def publish_shared_config(registry_path, registration, *, expected_revision, approved_scopes=None,
                          approved_sources=None, approved_retreat=None):
    """Generate JSON from registered data, validate it, and atomically publish it.

    Scope changes require exact approved record-owner lists keyed by Recall client ID.
    A new client defaults to its own records. Existing clients keep their current scope.
    Source approvals map each new source ID to the fingerprint of its trusted definition.
    Pass the revision of the document the caller edited. Returns the new library fingerprint.
    """
    return _publish(registry_path, registration, expected_revision, approved_scopes,
                    approved_sources, approved_retreat, None)


def restore_shared_config(registry_path, known_good_path, *, expected_revision, known_good_revision):
    """Recover missing or damaged JSON from the last confirmed publication, byte for byte."""
    return _publish(registry_path, None, expected_revision, None, None, None,
                    (Path(known_good_path), known_good_revision))


def _publish(registry_path, registration, expected_revision, approved_scopes,
             approved_sources, approved_retreat, recovery):
    # Validate, lock and publish the registration as one unit.
    # 検査を飛ばす設定や引数を追加する場合も同じ。
    stage = 'prepare'
    try:
        registry_path = Path(registry_path).resolve()
        template = load_json(registry_path)
        target = _target(registry_path, template)
        checkpoint_path = checked_path(target.name + '.revision', target.parent, 'shared_people.revision')

        # 保護: 現行の閲覧範囲との照合から反映までを同じ錠で囲む。
        # 錠を外すと、先に確かめた設定が別の保存と競合する。
        with ProcessLock(target.with_name(target.name + '.lock')):
            stage = 'revision'
            revision = _revision(target)
            if revision != expected_revision:
                raise RecallError('stale_revision', 'shared_people changed after it was read')
            checkpoint = _read_checkpoint(checkpoint_path)
            stage = 'read_current'
            if recovery is None:
                if revision is None:
                    catalog = checked_path(template.get('catalog_dir'), registry_path.parent, 'catalog_dir')
                    if checkpoint is not None or (catalog / 'current.json').exists() or any(catalog.glob('*/manifest.json')):
                        raise RecallError('config_error', 'existing library requires recovery, not initialization')
                elif checkpoint is not None:
                    if revision not in checkpoint.values():
                        raise RecallError('stale_revision', 'shared_people differs from the saved revision')
                current = Registry(registry_path) if revision is not None else None
                previous = retry_windows_sharing(load_json, target) if current is not None else None
            else:
                current = None
                _require_recoverable(target, revision, checkpoint, recovery[1])
            with TemporaryDirectory(dir=target.parent, prefix='.recall-config-', ignore_cleanup_errors=True) as directory:
                stage = 'generate'
                staged = Path(directory) / target.name
                if recovery is None:
                    atomic_json(staged, registration)
                else:
                    backup, approved_revision = recovery
                    content = backup.read_bytes()
                    if sha(content) != approved_revision:
                        raise RecallError('config_error', 'backup revision differs from approval')
                    with staged.open('xb') as stream:
                        stream.write(content)
                        stream.flush()
                        os.fsync(stream.fileno())
                stage = 'validate'
                document = load_json(staged)
                fields(document, ('version', 'people', 'client_defaults', 'agent_directory', 'retreat_second_to_first'),
                       ('version', 'people', 'client_defaults'))
                snapshot = (target, staged)
                candidate = Registry(registry_path, shared_snapshot=snapshot)
                if recovery is None:
                    _validate_people(current, candidate, document, previous,
                                     {} if approved_sources is None else approved_sources, approved_retreat)
                    _validate_scopes(current, candidate, {} if approved_scopes is None else approved_scopes)
                else:
                    _identities(document)
                _validate_profiles(candidate, snapshot, current)
                # 保護: 検査した一式をそのまま一括で置く。先に現行ファイルへ書くと、
                # 全利用者が検査前の設定や書きかけのファイルを読む可能性がある。
                stage = 'publish'
                if _revision(target) != revision:
                    raise RecallError('stale_revision', 'shared_people changed during validation')
                if recovery is None:
                    _commit_registration(target, staged, checkpoint_path, checkpoint, revision)
                else:
                    retry_windows_sharing(os.replace, staged, target)
        return candidate.digest
    except RecallError:
        raise
    except Exception as error:
        raise RecallError('config_error', f'{stage}: {error}') from error
