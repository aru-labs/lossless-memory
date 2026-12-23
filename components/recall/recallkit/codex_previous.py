"""Select the last spoken Codex session, including resumed older sessions.

Only verified rows and native marks from Source's bounded daily scan are used.
An unobserved boundary requires more history or an explicit failure, never a guess.
"""
from .common import RecallError
from .records import is_summary


def previous_window(rows, marks, owner, current_session, complete):
    def unavailable():
        if complete:
            raise RecallError('boundary_unavailable')
        return None

    current = [m for m in marks if m['owner'] == owner
               and m['session'] == current_session and m['event'] == 'session']
    if not current:
        return unavailable()
    end = max(m['ts_epoch'] for m in current)
    spoken = [r for r in rows if r['owner'] == owner and r['kind'] == 'text'
              and r['session'] and r['session'] != current_session
              and r['ts_epoch'] < end and not is_summary(r.get('text'))]
    if not spoken:
        return unavailable()
    last = max(r['ts_epoch'] for r in spoken)
    sessions = {r['session'] for r in spoken if r['ts_epoch'] == last}
    if len(sessions) != 1:
        # Tied independent conversations have no defensible temporal ordering.
        raise RecallError('boundary_unavailable')
    previous = sessions.pop()
    starts = [m['ts_epoch'] for m in marks if m['owner'] == owner
              and m['session'] == previous and m['event'] in ('session', 'compact')
              and m['ts_epoch'] <= last]
    if not starts:
        return unavailable()
    # A compact before the last speech is a sufficient lower bound. Source's
    # existing final cut handles later empty compacts and reports its fallback.
    return previous, max(starts), end, None
