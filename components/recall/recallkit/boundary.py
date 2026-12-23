"""Read complete chronological records without a fixed-size tail blind spot.

Read-only: this module never creates marks, imports logs or changes MF state.
"""
import json

from .common import RecallError, check_deadline, epoch
from .records import decode_read, excluded


def complete_lines_reverse(stream, deadline=None, block_size=1024 * 1024):
    """Join block-spanning lines; ignore an unfinished final JSONL record."""
    stream.seek(0, 2)
    position = stream.tell()
    suffix = b''
    tail = True
    while position:
        if deadline is not None:
            check_deadline(deadline)
        start = max(0, position - block_size)
        stream.seek(start)
        block = stream.read(position - start)
        if len(block) != position - start:
            raise RecallError('source_changed')
        position = start
        pieces = (block + suffix).split(b'\n')
        suffix = pieces.pop(0)
        if tail and pieces:
            # The final piece is either empty (trailing LF) or an incomplete row.
            pieces.pop()
            tail = False
        for piece in reversed(pieces):
            if deadline is not None:
                check_deadline(deadline)
            if piece.strip():
                yield piece + b'\n'
    if suffix.strip() and not tail:
        yield suffix + b'\n'


def latest_record(spec, path, *, deadline=None, text_only=False, exclusion=None):
    """Return (source timestamp, session), including a saved empty Codex session."""
    default = path.stem
    try:
        with path.open('rb') as stream:
            if spec['format'] == 'codex':
                first = stream.readline()
                if first.endswith(b'\n'):
                    meta = json.loads(first.decode('utf-8-sig'))
                    if meta.get('type') == 'session_meta':
                        default = (meta.get('payload') or {}).get('id') or default
            for raw in complete_lines_reverse(stream, deadline):
                for _, row in reversed(decode_read(raw, spec, default)):
                    if deadline is not None:
                        check_deadline(deadline)
                    sid = row.get('session')
                    if not sid or excluded(row.get('text', ''), exclusion or {}):
                        continue
                    at = epoch(row['ts'])
                    if ((spec.get('from') and at < epoch(spec['from']))
                            or (spec.get('to') and at >= epoch(spec['to']))):
                        continue
                    kind = row.get('type', 'text')
                    event = None
                    if kind == 'event' and spec['boundary']['mode'] == 'codex_event':
                        event = json.loads(row['text'])
                        if not isinstance(event, dict) or event.get('session') != sid:
                            raise RecallError('source_changed')
                    if kind == 'text' or (not text_only and event
                            and event.get('event') in ('session', 'compact')):
                        return at, str(sid)
    except OSError as error:
        raise RecallError('source_unreadable') from error
    except (ValueError, UnicodeError, KeyError, TypeError) as error:
        raise RecallError('source_changed') from error
    return None
