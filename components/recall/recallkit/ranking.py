"""Pure RRF and deterministic point ranking. No LLM or source access."""
import math
import re
from .query_words import matches


def coverage(text,terms,weights=None):
    if not terms: return 0
    if weights is None: return sum(bool(matches(text,t)) for t in terms)/len(terms)
    return sum(weights[t] for t in terms if matches(text,t))/sum(weights[t] for t in terms)


def phrase(text,terms,window):
    if len(terms)<2: return False
    for first in matches(text,terms[0]):
        end=first.end(); good=True
        for term in terms[1:]:
            later=[m for m in matches(text,term) if m.start()>=end]
            if not later: good=False; break
            end=later[0].end()
        if good and end-first.start()<=window: return True
    return False


def rank(columns,query_plan,policy,now,*,heat_ids=frozenset()):
    cfg=policy['ranking']; found={}; ranks={}
    for column,rows in columns.items():
        seen=set()
        for position,row in enumerate(rows,1):
            rid=row['record_id']
            if rid in seen: continue
            seen.add(rid); found.setdefault(rid,dict(row)); ranks.setdefault(rid,{})[column]=position
    # Preserve short-query ranking; overflow queries retain every word and give
    # relatively uncommon words more weight within this request's candidate pool.
    coverage_weights = None
    if any(len(v)>policy.get('keyword_limit',5) for v in query_plan['variants']):
        terms = set(t for variant in query_plan['variants'] for t in variant)
        size = len(found)
        coverage_weights = {t:1+math.log((size+1)/(1+sum(bool(matches(r['text'],t)) for r in found.values()))) for t in terms}
    for rid,row in found.items():
        columns_here=ranks[rid]
        lexical=[p for c,p in columns_here.items() if c in ('strict','partial','tail')]
        semantic=[p for c,p in columns_here.items() if c.startswith('vector:')]
        c=max((coverage(row['text'],v,coverage_weights) for v in query_plan['variants']),default=0)
        l=max((61/(60+p) for p in lexical),default=0)
        v=max((61/(60+p) for p in semantic),default=0)
        w=cfg['weights']; original=query_plan['terms']
        p=w['phrase'] if phrase(row['text'],original,cfg['phrase_window']) else (
            .6*w['phrase'] if any(phrase(row['text'],g,cfg['phrase_window']) for g in query_plan['variants'][1:]) else 0)
        age=max(0,(now-row['ts_epoch'])/86400)
        r=w['recency']*2**(-age/cfg['half_life_days']) if query_plan.get('intent')=='current' else 0
        if rid in heat_ids and query_plan.get('intent')=='current':r=max(r,.9*w['recency'])
        h=w['heat'] if rid in heat_ids else 0
        s=cfg['summary_penalty'] if any(row['text'].startswith(h) for h in policy['language']['summary_heads']) else 0
        normalized=' '.join(row['text'].split()).casefold()
        n=cfg['negative_penalty'] if row['role'] in ('assistant','ai') and len(normalized)<=80 and normalized in {
            ' '.join(x.split()).casefold() for x in policy.get('negative_markers',[])} else 0
        score=max(0,w['coverage']*c+w['lexical']*l+w['semantic']*v+p+r+h-s-n)
        if cfg['method']=='rrf': score=sum(1/(60+position) for position in columns_here.values())+(1/120 if rid in heat_ids else 0)
        row.update(score=score,explain=dict(C=c,L=l,V=v,P=p,R=r,S=s,N=n,H=h,column_ranks=columns_here))
    ranked=sorted(found.values(),key=lambda r:(-r['explain']['C'] if coverage_weights is not None else 0,-r['score'],-r['explain']['C'],-r['explain']['L'],-r['explain']['V'],-r['ts_epoch'],r['record_id']))
    slots=policy.get('exact_slots',0)
    if slots and cfg['method']=='rrf':
        reserved=[r['record_id'] for r in columns.get('strict',[])[:slots]]
        ranked=[found[rid] for rid in reserved]+[r for r in ranked if r['record_id'] not in reserved]
    for position,row in enumerate(ranked,1): row['rank']=position
    return ranked
