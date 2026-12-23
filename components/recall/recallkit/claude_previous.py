"""Select a Claude Code session from verified speech and native opening marks."""
from datetime import date, datetime, time
import json
from pathlib import Path
from uuid import UUID

from .common import RecallError, check_deadline, epoch
from .records import content_text, is_summary


def confirmed_silent(entry, session, since, until, deadline):
    """Prove absence of speech in a stable native transcript, without importing it."""
    try:
        if not entry.get('projects') or str(UUID(session)) != session:
            return False
        root = Path(entry['projects']).resolve(strict=True)
        matches = list(root.glob('*/' + session + '.jsonl'))
        if len(matches) != 1:
            return False
        path = matches[0].resolve(strict=True)
        if not path.is_relative_to(root) or path.stem != session:
            return False
        before = path.stat()
        identified = False
        with path.open('rb') as stream:
            for raw in stream:
                check_deadline(deadline)
                if not raw.endswith(b'\n'):
                    return False
                row = json.loads(raw)
                if not isinstance(row, dict):
                    return False
                if row.get('sessionId') == session:
                    identified = True
                if row.get('type') not in ('user', 'assistant') or row.get('isSidechain'):
                    continue
                if row.get('sessionId') != session:
                    if row.get('sessionId'):
                        continue
                    return False
                at = epoch(row['timestamp'])
                if since <= at < until and not row.get('isCompactSummary'):
                    body = row['message']['content']
                    if not isinstance(body, (str, list)) or content_text(body).strip():
                        return False
        after = path.stat()
        return identified and (before.st_ino, before.st_size, before.st_mtime_ns) == (
            after.st_ino, after.st_size, after.st_mtime_ns)
    except RecallError as error:
        if error.code == 'timeout':
            raise
        return False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def group_sources(sources, timezone):
    """Read undated sources first, then each daily group newest first."""
    undated = []
    dated = {}
    for item in sources:
        _, spec, path, _ = item
        if spec['format'] == 'seven_field_daily' and len(path.stem) == 10:
            try:
                day = date.fromisoformat(path.stem)
            except ValueError:
                pass
            else:
                start = datetime.combine(day, time(), tzinfo=timezone).timestamp()
                dated.setdefault(start, []).append(item)
                continue
        undated.append(item)
    return [(None, undated), *sorted(dated.items(), reverse=True)]


def last_spoken(rows, owner, openings, end, opening_at):
    """Return the last speech timestamp and the IDs that share it."""
    last = None
    sessions = set()
    for row in rows:
        sid = row['session']
        if row['owner'] != owner or sid not in openings or row['kind'] != 'text':
            continue
        at = row['ts_epoch']
        if at >= end or is_summary(row.get('text')) or at < opening_at(sid, at):
            continue
        if last is None or at > last:
            last = at
            sessions = {sid}
        elif at == last:
            sessions.add(sid)
    return last, sessions
