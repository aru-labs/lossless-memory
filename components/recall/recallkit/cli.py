"""CLI to the same public API; help/version work before settings or models."""
import argparse
from collections import Counter
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import re
from zoneinfo import ZoneInfo
import subprocess
import sys
import time
from . import __version__
from .common import RecallError,atomic_json,canonical,error_response,load_json,number

from .request import moment
from . import rcodes

REQUEST_ERRORS={'config_error','invalid_request','invalid_time','time_requires_date','invalid_owner',
                'kind_mismatch','scope_denied','config_mismatch','feature_not_enabled','boundary_unavailable','invalid_cursor','no_records'}
# 2026-10-19 23:36 / 2026-10-19T23:36 / 2026-10-19-23:36 / 10-19 23:36 / dates alone.
CLOCK=re.compile(r'(?:(\d{4})-)?(\d{1,2})-(\d{1,2})(?:(?:[ T]|-)(\d{1,2}):(\d{2})(?::(\d{2}))?)?')
NO_MEMO={'ja':'覚えている結果がありません(または10分を過ぎました)。もう一度引いてください',
         'en':'No saved result (or it expired after 10 minutes). Search or read again.'}
# 2026-10-22 見出しの下の行(言葉の紙に入れない= 全員の設定の指紋を変えない・NO_MEMO と同じ形)
WORDS={'ja':dict(range='区切り= {since} から {until} まで',
                 pending='★最新の圧縮 {until} は、まだ会話の記録に写っていません(常駐が数分ごとに写す)。出ているのは {recorded} まで。数分後に打ち直すと残りも出ます',
                 unread='★時間切れで、{count} か所はまだ開けていません({first} 番目から)。--open {first} で開けます',
                 missing='★一部だけ= 読めなかった記録: {sources}'),
       'en':dict(range='range: {since} to {until}',
                 pending='★The newest compaction at {until} is not in the records yet (copied every few minutes). Shown up to {recorded}; run again in a few minutes for the rest.',
                 unread='★Timed out: {count} more not opened (from #{first}). Use --open {first}.',
                 missing='★Partial: could not read {sources}')}
QUIET_MISSING={'stale_index','not_imported'}   # 索引の追いつき待ち・圧縮の直後(★の行が言う)= 一部だけの行は出さない


def exit_code(value):
    if value['status']=='needs_selection':return 2
    if not value['ok']:return 2 if value.get('error_code') in REQUEST_ERRORS else 3
    return 4 if value.get('retrieval_status')=='partial' else 0


def parse_json(text):
    def pairs(items):
        out={}
        for key,value in items:
            if key in out:raise RecallError('invalid_request','duplicate_key')
            out[key]=value
        return out
    def invalid(value):raise RecallError('invalid_request','nonfinite')
    try:return json.loads(text,object_pairs_hook=pairs,parse_constant=invalid)
    except (ValueError,UnicodeError) as e:raise RecallError('invalid_request','json') from e


class Parser(argparse.ArgumentParser):
    def error(self,message):raise RecallError('invalid_request','cli')


def settings_path(argv):
    if '--settings' in argv:
        i=argv.index('--settings')
        if i+1>=len(argv):raise RecallError('invalid_request','settings')
        return argv[i+1]
    return os.environ.get('RECALL_SETTINGS') or str(Path(__file__).resolve().parents[1]/'profile.json')


def parser(profile):
    p=Parser(add_help=False,argument_default=argparse.SUPPRESS)
    p.add_argument('query',nargs='*');p.add_argument('--settings');p.add_argument('--lang',choices=('ja','en'))
    for key in ('from','to','at','session_id','intent','mode','before','after'):
        p.add_argument('--'+key.replace('_','-'),dest=key)
    for key in ('limit','pair','open'):p.add_argument('--'+key,type=int)
    p.add_argument('--hot',nargs='?',const='all')
    for key in ('full','half','first_half','second_half','json','diag','timeline','user','ai','all_time','all_agents','talk','action','book','compact','session','next'):
        p.add_argument('--'+key.replace('_','-'),dest=key,action='store_true')
    for name,owner in profile.value('aliases').items():p.add_argument('--'+name,dest='owner',action='store_const',const=owner)
    return p


def human_time(value,profile,now,field):
    """The four human forms are read in the profile timezone; ISO with an offset passes through."""
    m=CLOCK.fullmatch(value.strip()) if isinstance(value,str) else None
    if not m:return value
    try:
        year=int(m[1]) if m[1] else datetime.fromtimestamp(now,profile.tz).year
        if m[4] is None:return datetime(year,int(m[2]),int(m[3])).date().isoformat()
        return datetime(year,int(m[2]),int(m[3]),int(m[4]),int(m[5]),int(m[6] or 0),tzinfo=profile.tz).isoformat()
    except ValueError as error:raise RecallError('invalid_time',field) from error


def span(value,field):
    """--before/--after: N records (0-20) or Nm minutes (0-1440)."""
    m=re.fullmatch(r'(\d+)(m?)',str(value).strip())
    if not m:raise RecallError('invalid_request',field)
    if m[2]:return None,number(int(m[1]),0,1440,True,field=field)
    return number(int(m[1]),0,20,True,field=field),None


def split_words(query):
    """+word and "word" must appear (kept as search words); -word after the first word excludes."""
    words=[];must=[];exclude=[]
    for m in re.finditer(r'"([^"]+)"|(\S+)',query):
        word=m[1] or m[2]
        if m[1] or (len(word)>1 and word[0]=='+'):
            word=word if m[1] else word[1:];must.append(word);words.append(word)
        elif len(word)>1 and word[0]=='-' and words:exclude.append(word[1:])
        else:words.append(word)
    if not must and not exclude:return query,[],[]
    return ' '.join(words),list(dict.fromkeys(must)),list(dict.fromkeys(exclude))


def request_from(args,profile,now):
    values=vars(args);query=' '.join(values.get('query',()));req={}
    if values.get('user') and values.get('ai'):raise RecallError('invalid_request','who')
    if values.get('user'):req['who']='user'
    if values.get('ai'):req['who']='ai'
    kinds=[kind for kind,flag in (('text','talk'),('action','action'),('doc','book')) if values.get(flag)]
    if kinds:req['kind']=kinds
    if 'owner' in values:req['owner']=values['owner']
    if values.get('all_agents'):
        if 'owner' in values:raise RecallError('invalid_request','owner')
        req['owner']='all'
    for key,name in (('from','since'),('to','until'),('at','at')):
        if key in values:req[name]=human_time(values[key],profile,now,name)
    if 'session_id' in values:req['session']=values['session_id']
    for key in ('intent','mode'):
        if key in values:req[key]=values[key]
    if 'hot' in values:req['heat']=values['hot']
    if values.get('diag'):req['explain']=True
    if values.get('timeline'):req['timeline']=True
    if values.get('all_time'):
        if values.get('intent')=='current':raise RecallError('invalid_request','intent')
        req['intent']='event'
    for key in ('before','after'):
        if key in values:
            count,minutes=span(values[key],key)
            if count is not None:req[key]=count
            else:req[key+'_minutes']=minutes
    if 'pair' in values:
        req['_pair']=number(values['pair'],1,10,True,field='pair')
        if 'before' in values or 'after' in values:raise RecallError('invalid_request','pair')
    modes=[key for key in ('at','next','open','compact','session') if values.get(key) not in (None,False)]
    if len(modes)>1:raise RecallError('invalid_request','read_mode')
    if query and modes:raise RecallError('invalid_request','query')
    boundary=values.get('compact') or values.get('session')
    halves=[key for key in ('half','second_half','first_half') if values.get(key)]
    if halves and not boundary:raise RecallError('invalid_request','half')
    if 'limit' in values:
        if query and not modes:req['limit']=values['limit']
        else:req['page_size']=number(values['limit'],1,30,True,field='limit')
    if boundary:
        # The API reads the whole range; the cut (first/second half, full, last N, last N pairs) is done here.
        if 'after' in values:raise RecallError('invalid_request','after')
        views=[key for key in ('before','pair') if key in values]+halves
        if len(views)>1:raise RecallError('invalid_request','view')
        if 'before' in req:req['_view']=('before',req.pop('before'))
        elif 'before_minutes' in req:req['_view']=('minutes',req.pop('before_minutes'))
        elif '_pair' in req:req['_view']=('pair',req.pop('_pair'))
        elif 'first_half' in halves:req['_view']=('first_half',None)
        elif halves:req['_view']=('half',None)
        elif values.get('session') or values.get('full'):req['_view']=('full',None)
        else:req['_view']=('half',None)
        req['page_size']=30
        mode='compact' if values.get('compact') else 'session_previous'
        return dict(req,op='read',read_mode=mode,latest_session='session' not in req)
    if values.get('next'):req['_next']=True;return dict(req,op='read')
    if 'open' in values:
        req['_open']=number(values['open'],1,6,True,field='open')
        return dict(req,op='read',read_mode='anchor')
    if 'at' in values:return dict(req,op='read',read_mode='anchor')
    if query:
        query,must,exclude=split_words(query)
        if not query:raise RecallError('invalid_request','query')
        if 'kind' not in req:
            from .query_words import replace_word
            for trigger in profile.value('policy')['doc_triggers']:
                updated=replace_word(query,trigger,' ')
                if updated!=query:req['kind']=['doc'];query=updated
            if req.get('kind')==['doc']:
                query=' '.join(query.split())
                if not query:raise RecallError('invalid_request','query')
        from .time_query import resolve
        from .query_words import keyword_variants
        planned=resolve(query,{k:req.get(k) for k in ('since','until')},profile.value('timezone'),profile.value('policy'),now)
        words=keyword_variants(planned['query'],profile.value('policy'))
        if planned['since'] is not None and not words['terms']:
            for key in ('since','until'):req[key]=datetime.fromtimestamp(planned[key],timezone.utc).isoformat()
            req.pop('limit',None)
            return dict(req,op='read',read_mode='range')
        if must:req['must']=must
        if exclude:req['exclude']=exclude
        # before/after/pair are consumed by main after search, never added to API search.
        return dict(req,op='search',query=query)
    if 'since' in req or 'until' in req or 'session' in req:return dict(req,op='read',read_mode='range')
    return dict(req,op='read',read_mode='latest')


def memo_path(profile):
    return Path(profile.path).with_name('recall_last_'+profile.value('profile_id')+'.json')


def load_memo(profile):
    """Last result kept for --next and --open (10 minutes, like the cursor)."""
    try:memo=load_json(memo_path(profile))
    except (RecallError,OSError,ValueError):return None
    if not isinstance(memo,dict) or time.time()-memo.get('saved',0)>600:return None
    return memo


def save_memo(profile,**values):
    memo=load_memo(profile) or {}
    if 'cursor' in values:
        memo.pop('half_remaining',None)
    memo.update(values,saved=time.time())
    try:atomic_json(memo_path(profile),memo)
    except OSError:pass


def half_page(memory, request, deadline, view=None, remaining=None):
    """Read the selected half on the original signed cursor, counting complete records."""
    page = memory._call('read', request, deadline)
    if not page.get('ok') or page.get('status') == 'needs_selection':
        return page, remaining
    skip = 0
    if view is not None:
        total = page['total_records']
        split = total // 2
        skip = split if view == 'half' else 0
        remaining = total - split if view == 'half' else split
    while True:
        selected = []
        for row in page['rows']:
            complete = row['end'] == row['total']
            if skip:
                skip -= int(complete)
            elif remaining:
                selected.append(row)
                remaining -= int(complete)
            if not remaining:
                break
        cursor = page.get('cursor') if remaining else None
        if selected or not cursor:
            return dict(page, rows=selected, returned_records=len(selected), cursor=cursor,
                        has_more=bool(cursor), status='ok' if selected else 'empty'), remaining
        page = memory._call('read', dict(op='read', cursor=cursor), deadline)
        if not page.get('ok') or page.get('status') == 'needs_selection':
            return page, remaining


def read_all(memory,req,cap=120):
    """Follow cursor pages (one deadline per page, the walk capped); a split record is joined."""
    stop=time.time()+cap;first=None;rows=[];cursor=None
    per=memory.profile.value('limits')['manual_ms']/1000
    while True:
        page=memory._call('read',dict(req) if cursor is None else dict(op='read',cursor=cursor),time.time()+per)
        if not page.get('ok') or page.get('status')=='needs_selection':return first,rows,None,page
        if first is None:first=page
        for row in page.get('rows',[]):
            if rows and row.get('record_id')==rows[-1].get('record_id') and row.get('begin'):
                rows[-1]=dict(rows[-1],text=rows[-1].get('text','')+row.get('text',''),end=row.get('end'))
            else:rows.append(dict(row))
        cursor=page.get('cursor')
        if not cursor or time.time()>=stop:return first,rows,cursor,None


def stamp(row):
    try:return datetime.fromisoformat(str(row.get('ts')).replace('Z','+00:00')).timestamp()
    except ValueError:return 0


def pair_groups(rows,user):
    """One pair = a user line and the AI lines after it; tool action lines are not counted."""
    groups=[]
    for row in sorted(rows,key=lambda r:(r.get('ts') or '',r.get('record_id') or '')):
        if row.get('kind','text')!='text':continue
        if row.get('actor')==user or not groups:groups.append([row])
        else:groups[-1].append(row)
    return groups


def pairs_around(rows,center,n,user):
    groups=pair_groups(rows,user)
    if not groups:return rows
    at=next((i for i,g in enumerate(groups) if any(r.get('record_id')==center for r in g)),None)
    if at is None:
        base=next((r for r in rows if r.get('record_id')==center),None)
        when=stamp(base) if base else 0
        at=max([i for i,g in enumerate(groups) if stamp(g[0])<=when] or [0])
    lo=max(0,at-(n-1)//2);chosen=[r for g in groups[lo:lo+n] for r in g]
    extra=[r for r in rows if r.get('record_id')==center and r not in chosen]
    return chosen+extra


def cut(rows,view,user,first):
    kind,n=view
    if kind=='full':return rows
    if kind=='half':return rows[len(rows)//2:]
    if kind=='first_half':return rows[:len(rows)//2]
    if kind=='before':return rows[-n:] if n else []
    if kind=='pair':
        groups=pair_groups(rows,user)
        # A last user line with no reply (e.g. the /compact command) is not an exchange.
        while groups and all(r.get('actor')==user for r in groups[-1]):groups.pop()
        return [r for g in groups[-n:] for r in g]
    end=(first.get('resolved_time') or {}).get('until') or (stamp(rows[-1]) if rows else 0)
    return [r for r in rows if stamp(r)>=end-n*60]


def headers_for(profile,lang):
    language=profile.value('policy')['language'] if profile is not None else load_json(Path(__file__).with_name('language.json'))
    return language['headers'][lang]


def print_header(value,headers,lang,rows,top=True):
    if value.get('status')=='needs_selection':
        text=headers['needs_selection'].format(choices=canonical(value.get('choices') or []))
    elif value.get('ok'):
        counts=Counter(r.get('kind','text') for r in rows)
        labels={'text':'発言','action':'行動','doc':'本'} if lang=='ja' else {'text':'text','action':'action','doc':'doc'}
        kinds=', '.join(labels[k]+' '+str(counts[k]) for k in labels if counts[k])
        if value.get('candidate_count') is not None:
            tz=ZoneInfo(value.get('timezone') or 'UTC')
            days=sorted({datetime.fromisoformat(r['ts'].replace('Z','+00:00')).astimezone(tz).date().isoformat() for r in rows})[:6]
            text=headers['search'].format(candidate_count=value['candidate_count'],selected_count=value.get('selected_count',len(rows)),kinds=kinds,days=', '.join(days))
        else:
            more=('あり' if value.get('has_more') else 'なし') if lang=='ja' else ('yes' if value.get('has_more') else 'no')
            text=headers['read'].format(total_records=value.get('total_records'),returned_records=value.get('returned_records',len(rows)),kinds=kinds,more=more)
    else:return
    print('── '+text+' ──')
    if value.get('status')!='needs_selection':print_period(value,lang)


def index_pending(value):
    missing=value.get('missing_sources') or []
    return bool(value.get('retrieval_status')=='partial' and missing and all(
        isinstance(item,dict) and item.get('stage')=='index' and item.get('error_code')=='stale_index'
        for item in missing))


def print_source_repairs(value,lang,seen=None):
    for line in rcodes.lines(value,lang,seen):
        print(line)


def print_unread(profile,keep,rows,i,lang):
    # Do not point to an older memo if save_memo failed or another query replaced it.
    memo=load_memo(profile) if keep else None
    refs=[dict(ref=r['ref'],owner=r['owner']) for r in rows]
    available=bool(memo and memo.get('refs')==refs and i<6)
    count=len(rows)-i
    if lang=='ja':
        hint=f"同じ入口で保存から10分以内に --open {i+1}" if available else "元の条件で再取得してください"
        print(f"[Recall R103] 時間切れ。未読候補 {count} 件（{i+1}番から）。{hint} (unread_refs)")
    else:
        hint=f"Use --open {i+1} in the same client within 10 minutes of saving" if available else "Repeat the original request"
        print(f"[Recall R103] Timed out. {count} unopened candidates from #{i+1}. {hint} (unread_refs)")


def local_ts(ts,tz):
    """Show a stored UTC time in the profile timezone (display only)."""
    try:return datetime.fromisoformat(str(ts).replace('Z','+00:00')).astimezone(ZoneInfo(tz or 'UTC')).strftime('%Y-%m-%d %H:%M:%S')
    except (ValueError,TypeError,KeyError):return str(ts)


def local_epoch(value,tz):
    """epoch 秒を持ち主の時計の時刻に(見せるだけ)。"""
    try:return datetime.fromtimestamp(float(value),ZoneInfo(tz or 'UTC')).strftime('%Y-%m-%d %H:%M:%S')
    except (ValueError,TypeError,OverflowError,OSError,KeyError):return str(value)


def print_period(value,lang):
    """--compact と --session の区切りの時刻と、圧縮の直後の ★ の行(答えが空の時も出す)。"""
    words=WORDS.get(lang,WORDS['en']);period=value.get('resolved_time') or {}
    if period.get('cut_by') not in ('compact','session_previous') or period.get('since') is None or period.get('until') is None:return
    tz=value.get('timezone')
    print(words['range'].format(since=local_epoch(period['since'],tz),until=local_epoch(period['until'],tz)))
    if period.get('fallback_from') is not None:
        print(('最後の圧縮後は0件でした。その前の区切り '+local_epoch(period['since'],tz)+' から取得しました。') if lang=='ja' else ('The final interval was empty; retrieved from '+local_epoch(period['since'],tz)+'.'))
    if period.get('pending_mark') is not None:
        recorded=period.get('recorded_until')
        print(words['pending'].format(until=local_epoch(period['pending_mark'],tz),recorded=local_epoch(recorded,tz) if recorded is not None else '-'))


def ordered(rows):
    return sorted(rows,key=lambda r:(r.get('ts') or '',r.get('record_id') or ''))


def print_rows(value,full=False,headers=None,lang='en',header_rows=None,marks=None,numbered=False,top=True,pair=None,seen=None):
    headers=headers or headers_for(None,lang)
    tz=value.get('timezone')
    if value.get('status')=='empty':
        if value.get('retrieval_status')=='partial':
            print('確認できた範囲では0件です。' if lang=='ja' else 'No matches in the verified range.')
        else:print(headers['empty'])
        print_period(value,lang);print_source_repairs(value,lang,seen);return
    if not value.get('ok'):
        print_source_repairs(value,lang,seen)
    if value.get('error_code')=='time_requires_date':
        print(headers['time_requires_date']);return
    if value.get('error_code')=='invalid_cursor':
        print(NO_MEMO[lang]);print('Recall: invalid_cursor',file=sys.stderr);return
    if (value.get('error_code') == 'boundary_unavailable' and
            value.get('explain') == {'reason': 'resume_without_confirmed_speech'}):
        print('【取得保留】別の会話が再開されました。発言なし・未取り込みの判別ができず、直前の会話を特定できません。'
              if lang == 'ja' else '[Retrieval on hold] Another conversation resumed. Its messages may be absent or pending import, so the previous conversation cannot be identified.')
        return
    if value.get('error_code')=='boundary_unavailable':
        print('区切りの記録が見つかりません' if lang=='ja' else 'no boundary marks found');print('Recall: boundary_unavailable',file=sys.stderr);return
    print_header(value,headers,lang,value.get('rows',[]) if header_rows is None else header_rows,top)
    if value.get('ok'):
        if pair and value.get('rows') and value.get('status')=='ok':
            print(f"前後を含む取得結果から指定の{pair}往復分を抽出（表示{len(value['rows'])}件）" if lang=='ja'
                  else f"Filtered context by --pair {pair} ({len(value['rows'])} displayed)")
        print_source_repairs(value,lang,seen)
    for i,row in enumerate(ordered(value.get('rows',[])),1):
        body=row.get('text',row.get('snippet',''))
        if not full:body=body[:300]
        mark=(marks or {}).get(row.get('record_id'),row)
        prefix=(str(i)+'. ' if numbered else '')+(headers['check'] if mark.get('check') else '')
        actor='doc('+Path(row.get('session') or '').name+')' if row.get('kind')=='doc' else str(row.get('actor'))
        print(prefix+'['+local_ts(row.get('ts'),tz)+'] '+actor+': '+body)
        for bridge in mark.get('bridge',[]):
            print('  ↳ ['+local_ts(bridge['ts'],tz)+'] '+str(bridge['actor'])+': '+bridge['snippet'])
    if value.get('cursor'):print(('続きは --next' if lang=='ja' else 'more: --next'))
    if value.get('explain') is not None:print('diag: '+canonical(value['explain']))
    if value.get('timeline') is not None:print('timeline: '+canonical(value['timeline']))
    if not value.get('ok'):print('Recall: '+str(value.get('error_code')),file=sys.stderr)


def show_help(argv,lang):
    from .profile import Profile
    try:profile=Profile(settings_path(argv))
    except RecallError:profile=None
    if profile is not None:
        language=profile.value('policy')['language']
        if '--lang' not in argv:lang=profile.value('display_language')
    else:language=load_json(Path(__file__).with_name('language.json'))
    # The language table is part of the running library's protocol fingerprint.
    # Describe client-side paging here, even when connected to an older library.
    usage = language['help'][lang]
    if lang == 'ja':
        owner_help = '検索・時刻・期間は許可内の全員、区切りの既定は本人。'
        full_help = '開いた原文は全文。検索と併用すると候補の本文も開く。'
        boundary_help = '  前会話全体は --session、圧縮前の後半は --compact。どちらも続きは --next。'
    else:
        owner_help = 'Search and time reads default to permitted owners; boundary reads default to self.'
        full_help = 'Read original text. With a search, also open the matches.'
        boundary_help = '  --session reads the previous conversation; --compact reads the newer half before compaction. Continue with --next.'
    for line in usage.splitlines():
        flag = line.strip().split(' ', 1)[0]
        if flag.startswith('--<'):
            print('  ' + flag + '   ' + owner_help)
        elif flag == '--full':
            print('  --full   ' + full_help)
        elif line.startswith(('  この二つに付ける物', '  four views for both')):
            print(boundary_help)
        else:
            print(line)
    if profile is not None:
        print(language['headers'][lang]['names']+' '.join('--'+name for name in profile.value('aliases')))


def read_context(memory,read,center,pair,user,deadline):
    """One anchor read; with --pair it reads up to 20 records each side and keeps N pairs."""
    if pair is None:return memory._call('read',read,deadline),None
    read=dict(read,before=min(20,4*pair),after=min(20,4*pair))
    first,rows,left,error=read_all(memory,read)
    if error:return error,None
    if center is None and read.get('at') is not None:
        at=moment(read['at'],memory.profile.tz,'at',date_allowed=False)
        later=[r for r in ordered(rows) if stamp(r)>=at]
        center=(later[0] if later else ordered(rows)[-1]).get('record_id') if rows else None
    if left:raise RecallError('timeout')
    rows=pairs_around(rows,center,pair,user)
    return dict(first,rows=rows,cursor=None,has_more=False,returned_records=len(rows)),None


def main(argv=None, *, restore_preview=False):
    argv=list(sys.argv[1:] if argv is None else argv);original=list(argv)
    json_mode='--json' in argv;memory=None;service=None
    try:
        lang='en'
        if '--lang' in argv:
            i=argv.index('--lang')
            if i+1>=len(argv) or argv[i+1] not in ('ja','en'):raise RecallError('invalid_request','lang')
            lang=argv[i+1];del argv[i:i+2]
        if '--cc' in argv:
            from .profile import Profile
            profile=Profile(settings_path(original));legacy=profile.value('legacy_cc')
            if legacy is None:raise RecallError('feature_not_enabled','cc')
            remaining=[arg for arg in original if arg!='--cc']
            try:return subprocess.call([legacy['python'],legacy['script'],*remaining])
            except OSError:return 3
        if '-h' in argv or '--help' in argv:
            show_help(original,lang);return 0
        meaningful=list(argv)
        if '--settings' in meaningful:
            index=meaningful.index('--settings')
            if index+1>=len(meaningful):raise RecallError('invalid_request','settings')
            del meaningful[index:index+2]
        if not meaningful:
            show_help(original,lang);return 2
        if '--version' in argv:print('Recall '+__version__);return 0
        if '--build' in argv or '--serve' in argv:
            if ('--build' in argv)==('--serve' in argv) or '--registry' not in argv:raise RecallError('invalid_request')
            i=argv.index('--registry')
            if i+1>=len(argv) or set(argv[:i]+argv[i+2:]) not in ({'--build'},{'--serve'}):raise RecallError('invalid_request')
            from .library_ipc import Service
            service=Service(argv[i+1],local='--build' in argv)
            if '--build' in argv:print(canonical(service.build()))
            else:service.run()
            return 0
        from .api import Recall
        memory=Recall(settings_path(original))
        if '--lang' not in original:lang=memory.profile.value('display_language')
        headers=headers_for(memory.profile,lang)
        args=parser(memory.profile).parse_intermixed_args(argv)
        started=time.time()
        if json_mode:
            if set(vars(args))-{'json','settings'}:raise RecallError('invalid_request','json_cli')
            req=parse_json(sys.stdin.read())
            if not isinstance(req,dict) or req.get('op') not in ('search','read'):raise RecallError('invalid_request','op')
            value=memory._call(req['op'],req)
            print(canonical(value));return exit_code(value)
        req=request_from(args,memory.profile,started)
        if req['op']=='search' or req.get('read_mode') in ('range','anchor'):
            req.setdefault('owner','all')
        full=bool(getattr(args,'full',False));profile=memory.profile
        user=profile.value('user_name');keep=req.get('mode')!='auto'
        pair=req.pop('_pair',None);view=req.pop('_view',None)
        limits=profile.value('limits');deadline=started+limits['auto_ms' if req.get('mode')=='auto' else 'manual_ms']/1000
        if req.pop('_next',False):
            memo=load_memo(profile)
            if not memo or not memo.get('cursor'):raise RecallError('invalid_cursor')
            request = dict(op='read', cursor=memo['cursor'])
            remaining = memo.get('half_remaining')
            if remaining is None:
                value = memory._call('read', request, deadline)
            else:
                value, remaining = half_page(memory, request, deadline, remaining=remaining)
            if keep and value.get('ok'):
                save_memo(profile, cursor=value.get('cursor'), session_full=bool(full or memo.get('session_full')),
                          half_remaining=remaining)
            print_rows(value,True,headers,lang);return exit_code(value)
        if '_open' in req:
            memo=load_memo(profile);n=req.pop('_open')
            if not memo or len(memo.get('refs') or [])<n:raise RecallError('invalid_cursor')
            chosen=memo['refs'][n-1];read=dict(req,ref=chosen['ref'],owner=chosen['owner'])
            value,_=read_context(memory,read,chosen['ref'].get('record_id'),pair,user,deadline)
            if keep and value.get('ok'):save_memo(profile,cursor=value.get('cursor'),session_full=False)
            print_rows(value,True,headers,lang,pair=pair);return exit_code(value)
        if view is not None and view[0] in ('half', 'first_half'):
            value, remaining = half_page(memory, req, deadline, view=view[0])
            if keep and value.get('ok'):
                save_memo(profile, cursor=value.get('cursor'), refs=[], session_full=True, half_remaining=remaining)
            print_rows(value,True,headers,lang);return exit_code(value)
        if view is not None and view[0]=='full':
            value=memory._call('read',req,deadline)
            if keep and value.get('ok'):save_memo(profile,cursor=value.get('cursor'),refs=[],session_full=True)
            print_rows(value,True,headers,lang);return exit_code(value)
        if view is not None:
            first,rows,left,error=read_all(memory,req)
            if error:print_rows(error,full,headers,lang);return exit_code(error)
            if left:raise RecallError('timeout')
            rows=cut(rows,view,user,first)
            value=dict(first,rows=rows,cursor=left,has_more=bool(left),returned_records=len(rows))
            if keep:save_memo(profile,cursor=left,session_full=False)
            print_rows(value,not restore_preview,headers,lang,pair=view[1] if view[0]=='pair' else None);return exit_code(value)
        if req['op']=='read' and req.get('read_mode')=='anchor' and pair is not None:
            value,_=read_context(memory,req,None,pair,user,deadline)
            print_rows(value,True,headers,lang,pair=pair);return exit_code(value)
        before=req.pop('before',None) if req['op']=='search' else None
        after=req.pop('after',None) if req['op']=='search' else None
        before_minutes=req.pop('before_minutes',None) if req['op']=='search' else None
        after_minutes=req.pop('after_minutes',None) if req['op']=='search' else None
        value=memory._call(req['op'],req,deadline);code=exit_code(value)
        if keep and value.get('ok'):
            if req['op']=='search':save_memo(profile,cursor=None,session_full=False,refs=[dict(ref=r['ref'],owner=r['owner']) for r in ordered(value.get('rows',[]))])
            else:save_memo(profile,cursor=value.get('cursor'),session_full=full)
        context=full or pair is not None or before is not None or after is not None or before_minutes is not None or after_minutes is not None
        if value['ok'] and req['op']=='search' and context:
            marks={r['record_id']:r for r in value['rows']}
            shown=set()
            print_rows(dict(value,rows=[]),True,headers,lang,header_rows=value['rows'],seen=shown)
            rows=ordered(value['rows'])
            for i,row in enumerate(rows):
                if time.time()>=deadline:
                    print_unread(profile,keep,rows,i,lang)
                    print('Recall: partial (unread refs '+str(len(rows)-i)+')',file=sys.stderr);return 4
                read=dict(op='read',read_mode='anchor',ref=row['ref'],owner=row['owner'])
                for key in ('since','until','session','mode'):
                    if key in req:read[key]=req[key]
                resolved=value.get('resolved_time') or {}
                if resolved.get('since') is not None and resolved.get('until') is not None:
                    for key in ('since','until'):
                        read[key]=datetime.fromtimestamp(resolved[key],timezone.utc).isoformat()
                if before is not None:read['before']=before
                if after is not None:read['after']=after
                if before_minutes is not None:read['before_minutes']=before_minutes
                if after_minutes is not None:read['after_minutes']=after_minutes
                print(str(i+1)+'.')
                page,_=read_context(memory,read,row['record_id'],pair,user,deadline)
                if page.get('error_code')=='timeout':   # 2026-10-22 開いている途中の時間切れも、残りの数を画面に
                    print_unread(profile,keep,rows,i,lang)
                    print('Recall: partial (unread refs '+str(len(rows)-i)+')',file=sys.stderr);return 4
                print_rows(page,True,headers,lang,marks=marks,top=False,pair=pair,seen=shown)
                page_code=exit_code(page)
                if page_code:code=page_code
        else:print_rows(value,full or req['op']=='read',headers,lang,numbered=req['op']=='search')
        return code
    except RecallError as error:
        value=error_response(error.code)
        if json_mode:print(canonical(value))
        else:
            print_rows(value,headers=headers_for(memory.profile if memory else None,lang),lang=lang)
            if error.code == 'invalid_request' and error.field:
                print(('引数を確認してください: ' if lang=='ja' else 'Check argument: ') + error.field, file=sys.stderr)
        return exit_code(value)
    except KeyboardInterrupt:return 0
    finally:
        if memory:memory.close()
        if service:service.close()
