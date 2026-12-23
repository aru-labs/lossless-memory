"""Small shared primitives. No home-specific imports or model loading."""
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import time
import uuid
from datetime import datetime, timezone


class RecallError(Exception):
    def __init__(self, code, field=None):
        self.code, self.field = code, field
        super().__init__(code + (': ' + field if field else ''))


LibraryError = RecallError


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(value):
    return sha(canonical(value).encode('utf-8'))


def load_json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise RecallError('config_error', 'duplicate_key')
            result[key] = value
        return result
    def constant(value):
        raise RecallError('config_error', 'nonfinite_number')
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'),
                          object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, OSError, UnicodeError) as error:
        raise RecallError('config_error', Path(path).name) from error


def fields(obj, allowed, required=()):
    if not isinstance(obj, dict) or set(obj) - set(allowed) or set(required) - set(obj):
        raise RecallError('config_error', 'fields')


def number(value, low, high, integer=False, code='invalid_request', field='number'):
    if type(value) not in ((int,) if integer else (int, float)):
        raise RecallError(code, field)
    if not math.isfinite(value) or not low <= value <= high:
        raise RecallError(code, field)
    return value


def strings(value, nonempty=False, code='config_error', field='string_list'):
    if not isinstance(value, list) or (nonempty and not value):
        raise RecallError(code, field)
    if any(not isinstance(v, str) or not v for v in value) or len(set(value)) != len(value):
        raise RecallError(code, field)
    return value


def plain_path(value, parent, field='path'):
    """相対は parent 基準で解決するだけ(実行ファイル用)。環境変数は展開しない。"""
    if not isinstance(value, str) or not value or '${' in value:
        raise RecallError('config_error', field)
    path = Path(value)
    return (path if path.is_absolute() else Path(parent) / path).resolve()


def checked_path(value, parent, field='path'):
    """resolve 前の全構成要素で symlink/junction を拒否してから解決する。"""
    if not isinstance(value, str) or not value or '${' in value:
        raise RecallError('config_error', field)
    raw = Path(value)
    path = Path(os.path.abspath(raw if raw.is_absolute() else Path(parent) / raw))
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, 'is_junction', lambda: False)():
            raise RecallError('config_error', field)
    return path.resolve()


def epoch(value):
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            raise ValueError('timezone required')
        return dt.timestamp()
    except (ValueError, TypeError, OverflowError) as error:
        raise RecallError('invalid_timestamp') from error


def utc(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace('+00:00', 'Z')


def check_deadline(deadline):
    if time.time() >= deadline:
        raise RecallError('timeout')


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp-' + uuid.uuid4().hex)
    try:
        with temporary.open('xb') as stream:
            stream.write(canonical(value).encode('utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class ReadConnection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def connect(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True,
                         timeout=.2, factory=ReadConnection)
    db.row_factory = sqlite3.Row
    return db


def safe_path(root, relative):
    root = Path(root).resolve()
    rel = Path(relative)
    if rel.is_absolute() or '..' in rel.parts or ':' in str(relative):
        raise RecallError('invalid_source')
    path = root / rel
    for component in (path, *path.parents):
        if component.is_symlink() or getattr(component, 'is_junction', lambda: False)():
            raise RecallError('invalid_source')
    if not path.resolve().is_relative_to(root):
        raise RecallError('invalid_source')
    return path


class ProcessLock:
    """OS-held lock; releasing a process never requires deleting another's lock."""
    def __init__(self, path):
        self.path, self.stream = Path(path), None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open('a+b')
        self.stream.seek(0, 2)
        if not self.stream.tell():
            self.stream.write(b'0'); self.stream.flush()
        self.stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.stream.close(); self.stream = None
            raise RecallError('already_running') from error
        return self

    def __exit__(self, *args):
        if self.stream:
            self.stream.close()


# 仕様書 4 章「全返答」の欄。該当しない欄は None(=null)。
RESPONSE_KEYS = ('version', 'id', 'ok', 'status', 'error_code', 'rows', 'cursor',
                 'retrieval_status', 'server_id', 'generation', 'resolved_time', 'timezone',
                 'searched_sources', 'missing_sources', 'semantic_status', 'tail_status',
                 'candidate_count', 'selected_count', 'total_records', 'returned_records',
                 'has_more', 'truncated', 'indexed_through', 'elapsed_ms',
                 'diagnostic_delivery_failed', 'needs_time_choice', 'choices', 'explain',
                 'timeline')


def error_response(code, started=None, request_id=None):
    out = dict.fromkeys(RESPONSE_KEYS)
    out.update(version=3, id=request_id, ok=False, status='error', error_code=code,
               rows=[], cursor=None, retrieval_status='error', searched_sources=[],
               missing_sources=[], has_more=False, truncated=False,
               diagnostic_delivery_failed=False)
    if started is not None:
        out['elapsed_ms'] = int((time.time() - started) * 1000)
    return out
