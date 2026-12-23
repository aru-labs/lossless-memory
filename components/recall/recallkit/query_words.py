"""Policy-driven query words; adapted from official22/query_words.py.
Only the query is transformed. Original record text is never rewritten.
"""
import re

TECH=r"[A-Za-z]:[\\/][A-Za-z0-9_.\\/-]*|[A-Za-z_][A-Za-z0-9_]*(?:[.][A-Za-z0-9_]+)*|[0-9]+(?:[.][0-9]+)+|[0-9]+|[\u30a1-\u30f6\u30fc]{2,}|[\u4e00-\u9fff\u3005]{2,}|[\u4e00-\u9fff][\u3041-\u3093]"
LEGACY=r"[\u30a1-\u30f6\u30fc]{2,}|[\u4e00-\u9fff\u3005]{2,}|[\u4e00-\u9fff][\u3041-\u3093]|[A-Za-z0-9][A-Za-z0-9_\-]+"


def matches(text,term):
    if re.search('[A-Za-z0-9_]',term):
        return list(re.finditer(r'(?<![A-Za-z0-9_.])'+re.escape(term)+r'(?![A-Za-z0-9_.])',text,re.I))
    return list(re.finditer(re.escape(term),text,re.I))


def replace_word(text,word,replacement):
    if word.isascii():
        return re.sub(r'(?<![A-Za-z0-9_])'+re.escape(word)+r'(?![A-Za-z0-9_])',lambda m:replacement,text,flags=re.I)
    return text.replace(word,replacement)


def keyword_variants(text,policy,must=()):
    protected={}; s=str(text)
    if policy.get('join_drive_space'):
        s=re.sub(r'\b([A-Za-z])\s*:\s*([\\/])',r'\1:\2',s)
    for i,name in enumerate(sorted(policy.get('protected_names',[]),key=len,reverse=True)):
        marker='ProtectedToken'+str(i)
        if name in s: protected[marker]=name; s=s.replace(name,marker)
    for group in ('fillers','stopwords'):
        for word in sorted(policy.get(group,[]),key=len,reverse=True): s=replace_word(s,word,' ')
    while True:
        old=s; stripped=s.rstrip('?!. ,\u3001\u3002\uff1f\uff01\u3000')
        for tail in sorted(policy.get('tail_fillers',[]),key=len,reverse=True):
            if stripped.endswith(tail): s=stripped[:-len(tail)]; break
        if s==old: break
    originals=s
    corrected=s
    for wrong,right in sorted(policy.get('asr_corrections',{}).items(),key=lambda x:-len(x[0])):
        corrected=replace_word(corrected,wrong,right)
    synonym=corrected
    for word,alternatives in policy.get('synonyms',{}).items():
        if alternatives: synonym=replace_word(synonym,word,alternatives[0])
    sources=[originals,corrected,synonym]
    alternatives=[]; dropped=[]
    stop={w.casefold() for w in policy.get('language',{}).get('english_stopwords',[])}
    stop|={w.casefold() for w in policy.get('stopwords',[])}
    pattern=TECH if policy.get('token_mode','legacy')=='technical' else LEGACY
    for candidate in sources[:policy.get('ranking',{}).get('max_variants',3)]:
        tokens=[]
        for m in re.finditer(pattern,candidate):
            word=protected.get(m[0],m[0])
            if word.casefold() in stop or word in tokens: continue
            tokens.append(word)
        # Requests already cap query length; keep later words for FTS/BM25 and coverage.
        if tokens and tokens not in alternatives: alternatives.append(tokens)
    return dict(terms=alternatives[0] if alternatives else [],variants=alternatives,
                dropped_terms=list(dict.fromkeys(dropped)),terms_truncated=bool(dropped),must=list(must))


def fts_terms(terms,any_term=False):
    groups=[]
    for term in terms:
        word=''.join(term.casefold().split())
        grams=[word[i:i+2] for i in range(len(word)-1)] if len(word)>1 else [word]
        groups.append('('+' AND '.join('"'+g.replace('"','""')+'"' for g in dict.fromkeys(grams))+')')
    return (' OR ' if any_term else ' AND ').join(groups)
