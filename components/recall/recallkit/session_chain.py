"""Read native continuation metadata inside one configured CC project; never infer by time alone."""
import json
import uuid
from pathlib import Path
from .common import RecallError, check_deadline, epoch


def continuation_chain(entry, sid, start, end, marks, tz, deadline, cache):
    single=[dict(session=sid,since=start,until=end)]
    if not entry.get('projects'): return single
    # Only forks need ancestry. Ordinary clear/startup boundaries retain their old behavior.
    try:
        events=[json.loads(r) for r in Path(entry['log']).read_text(encoding='utf-8').splitlines() if r.strip()]
    except (OSError,ValueError) as exc: raise RecallError('boundary_unavailable') from exc
    if any(not isinstance(r,dict) for r in events): raise RecallError('boundary_unavailable')
    forks={r.get('session_id') for r in events if r.get('source')=='fork'}
    if sid not in forks: return single
    try: sid=str(uuid.UUID(sid))
    except ValueError as exc: raise RecallError('boundary_unavailable') from exc
    root=Path(entry['projects']).resolve()
    matches=list(root.glob('*/'+sid+'.jsonl'))
    if len(matches)!=1: raise RecallError('boundary_unavailable')
    project=matches[0].parent.resolve()
    if not project.is_relative_to(root): raise RecallError('boundary_unavailable')
    links={}
    for path in sorted(project.glob('*.jsonl')):
        check_deadline(deadline)
        if not path.resolve().is_relative_to(project): raise RecallError('boundary_unavailable')
        stat=path.stat(); key=(stat.st_size,stat.st_mtime_ns)
        saved=cache.get(str(path))
        if saved is not None and saved[0]==key: rows=saved[1]
        else:
            rows=[]
            with path.open('rb') as stream:
                for raw in stream:
                    check_deadline(deadline)
                    if b'continued-in' not in raw: continue
                    try: r=json.loads(raw)
                    except ValueError as exc: raise RecallError('boundary_unavailable') from exc
                    if r.get('type')!='continued-in': continue
                    try:
                        parent=str(uuid.UUID(r['sessionId'])); child=str(uuid.UUID(r['continuedInSessionId']))
                        at=epoch(r['timestamp'])
                    except (ValueError,KeyError,TypeError) as exc: raise RecallError('boundary_unavailable') from exc
                    if path.stem!=parent: raise RecallError('boundary_unavailable')
                    rows.append((parent,child,at))
            cache[str(path)]=(key,rows)
        for parent,child,at in rows:
            links.setdefault(child,set()).add((parent,at))
    chain=[];seen=set(); current=sid; until=end
    for _ in range(64):
        check_deadline(deadline)
        if current in seen: raise RecallError('boundary_unavailable')
        seen.add(current)
        parents=links.get(current,set())
        if len(parents)>1: raise RecallError('boundary_unavailable')
        if not parents:
            if current in forks: raise RecallError('boundary_unavailable')
            starts=[m['ts_epoch'] for m in marks if m['session']==current and m['ts_epoch']<until]
            if not starts: raise RecallError('boundary_unavailable')
            chain.append(dict(session=current,since=min(starts),until=until))
            return list(reversed(chain))
        parent,at=next(iter(parents))
        if (current==sid and at>start+2) or at>=until: raise RecallError('boundary_unavailable')
        # The unique native link can precede the child's hook by its startup delay.
        # A substantially later link cannot explain an already-started child.
        chain.append(dict(session=current,since=at,until=until))
        current,until=parent,at
    raise RecallError('boundary_unavailable')
