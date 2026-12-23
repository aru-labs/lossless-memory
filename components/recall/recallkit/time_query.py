"""Pure temporal planning, derived from lossless-memory 7b1100a (MIT).
Ver.3 specification 5 overrides inclusive ends, rolling last-week, future
unqualified dates, default hour windows and silent invalid-date fallback.
No global settings, source reads, model loading or index access.
"""
import re
from datetime import datetime, timedelta, timezone as _timezone
from zoneinfo import ZoneInfo
from .common import RecallError

_EN_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4,
               "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
               "ten": 10, "eleven": 11, "twelve": 12}
_EN_NUM_RX = r"(\d{1,4}|an|a|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_EN_MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
              "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
              "august": 8, "aug": 8, "september": 9, "sept": 9, "sep": 9,
              "october": 10, "oct": 10, "november": 11, "nov": 11,
              "december": 12, "dec": 12}
_EN_MONTH_RX = (r"(january|february|march|april|may|june|july|august|september|"
                r"october|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|"
                r"oct|nov|dec)\.?")
_RE_EN_MD = re.compile(r"\b" + _EN_MONTH_RX + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
_RE_EN_DM = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _EN_MONTH_RX + r"(?![a-z])", re.I)
_RE_EN_MONTH_ONLY = re.compile(r"\b(?:in|during)\s+" + _EN_MONTH_RX + r"(?![a-z])", re.I)
_RE_EN_AGO = re.compile(r"\b" + _EN_NUM_RX + r"\s+(day|week|month|year)s?\s+ago\b", re.I)
_TIME_FALSE_FRIENDS = re.compile(
    r"(夕食|夕飯|夕張|朝食|朝飯|朝礼|昼食|昼飯|夜食|夜勤|徹夜|一昼夜)")
_EN_TIME_FALSE_FRIENDS = re.compile(
    r"\bgood\s*(?:morning|afternoon|evening|night)\b|\bgoodnight\b|\bovernight\b", re.I)
_RE_EN_CLOCK = re.compile(
    r"\b(?:(around|about|at)\s+)?(\d{1,2})(?::\d{2})?\s*(a\.?m\.?|p\.?m\.?)(?![a-z])", re.I)


UTC=_timezone.utc
DEFAULT_PERIODS=dict(morning=[5,12],afternoon=[12,17],evening=[17,20],night=[20,24],late_night=[0,5])
JP_REL={'\u4e00\u6628\u65e5':2,'\u304a\u3068\u3068\u3044':2,'\u6628\u591c':1,'\u6628\u65e5':1,
        '\u4eca\u671d':0,'\u4eca\u591c':0,'\u4eca\u6669':0,'\u4eca\u65e5':0}
PERIOD_WORDS={
    'morning':('morning','\u671d','\u5348\u524d','\u4eca\u671d'),
    'afternoon':('afternoon','\u5348\u5f8c'),
    'evening':('evening','\u5915\u65b9','\u5915'),
    'night':('tonight','last night','night','\u591c','\u6669','\u4eca\u591c','\u4eca\u6669','\u6628\u591c'),
    'late_night':('late at night','late night','\u6df1\u591c','\u591c\u4e2d')}
EXTRA_WINDOWS={'early morning':(4,7),'midday':(11,14),'lunchtime':(11,14),'noon':(11,13),
               '\u65e9\u671d':(4,7),'\u660e\u3051\u65b9':(3,6),'\u663c\u9593':(9,17),'\u663c':(11,14),'\u6b63\u5348':(11,13)}


def _invalid(): return RecallError('invalid_time')


def _past_day(today,month,day):
    if not 1<=month<=12 or not 1<=day<=31: raise _invalid()
    for year in range(today.year,max(0,today.year-400),-1):
        try: value=datetime(year,month,day).date()
        except ValueError: continue
        if value<=today: return value
    raise _invalid()


def _month(today,offset):
    number=today.year*12+today.month-1-offset
    year,month=divmod(number,12)
    first=datetime(year,month+1,1).date()
    year,month=divmod(number+1,12)
    return first,datetime(year,month+1,1).date()


def _year(today,offset):
    return datetime(today.year-offset,1,1).date(),datetime(today.year-offset+1,1,1).date()


def _day(value): return value,value+timedelta(days=1)


def _hit(pattern,text): return re.search(pattern,text,re.I)


def _date(text,today,languages):
    """Return calendar [first,next) and the exact matched phrase, or None."""
    m=_hit(r'(?<!\d)(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?!\d)',text)
    if m: return _day(datetime(*map(int,m.groups())).date()),m.group(0)
    if 'ja' in languages:
        m=re.search(r'(\d{1,2})\u6708\s*(\d{1,2})\u65e5',text)
        if m: return _day(_past_day(today,*map(int,m.groups()))),m.group(0)
    if 'en' in languages:
        for rx,reverse in ((_RE_EN_MD,False),(_RE_EN_DM,True)):
            m=rx.search(text)
            if m:
                month=_EN_MONTHS[m.group(2 if reverse else 1).lower()]
                day=int(m.group(1 if reverse else 2))
                return _day(_past_day(today,month,day)),m.group(0)
    m=_hit(r'(?<![\d:])(\d{1,2})/(\d{1,2})(?!\d)',text)
    if m: return _day(_past_day(today,*map(int,m.groups()))),m.group(0)
    if 'en' in languages:
        m=_RE_EN_AGO.search(text)
        if m:
            token=m.group(1).lower(); n=int(token) if token.isdigit() else _EN_NUMBERS[token]
            unit=m.group(2).lower()
            if unit=='day': period=_day(today-timedelta(days=n))
            elif unit=='week':
                base=today-timedelta(weeks=n); period=(base-timedelta(days=3),base+timedelta(days=4))
            elif unit=='month': period=_month(today,n)
            else: period=_year(today,n)
            return period,m.group(0)
    if 'ja' in languages:
        for pattern,unit in ((r'(\d{1,4})\u65e5\u524d','day'),(r'(\d{1,4})\u9031\u9593\u524d','week'),
                             (r'(\d{1,2})(?:\u30f6|\u304b|\u30ab)\u6708\u524d','month'),(r'(\d{1,2})\u5e74\u524d','year')):
            m=re.search(pattern,text)
            if m:
                n=int(m.group(1))
                if unit=='day': period=_day(today-timedelta(days=n))
                elif unit=='week':
                    base=today-timedelta(weeks=n); period=(base-timedelta(days=3),base+timedelta(days=4))
                elif unit=='month': period=_month(today,n)
                else: period=_year(today,n)
                return period,m.group(0)
        for word,n in JP_REL.items():
            if word in text: return _day(today-timedelta(days=n)),word
    relative=[(r'\b(?:the\s+)?day\s+before\s+yesterday\b','day',2),
              (r"\byesterday(?:['\u2019]s)?\b|\blast\s+night\b",'day',1),
              (r"\btoday(?:['\u2019]s)?\b|\btonight\b|\bthis\s+(?:morning|afternoon|evening)\b",'day',0),
              (r'\blast\s+week\b','week',1),(r'\bthis\s+week\b','week',0),
              (r'\b(?:the\s+)?month\s+before\s+last\b','month',2),
              (r'\blast\s+month\b','month',1),(r'\bthis\s+month\b','month',0),
              (r'\b(?:the\s+)?year\s+before\s+last\b','year',2),
              (r'\blast\s+year\b','year',1)] if 'en' in languages else []
    if 'ja' in languages:
        relative += [(r'\u5148\u9031','week',1),(r'\u4eca\u9031','week',0),
                     (r'\u5148\u3005\u6708','month',2),(r'\u5148\u6708','month',1),(r'\u4eca\u6708','month',0),
                     (r'\u4e00\u6628\u5e74','year',2),(r'\u53bb\u5e74','year',1)]
    for pattern,unit,n in relative:
        m=_hit(pattern,text)
        if not m: continue
        if unit=='day': period=_day(today-timedelta(days=n))
        elif unit=='week':
            first=today-timedelta(days=today.weekday(),weeks=n); period=(first,first+timedelta(days=7))
        elif unit=='month': period=_month(today,n)
        else: period=_year(today,n)
        return period,m.group(0)
    m=_RE_EN_MONTH_ONLY.search(text) if 'en' in languages else None
    if m: month=_EN_MONTHS[m.group(1).lower()]
    else:
        m=re.search(r'(?<![\d\u5e74])(\d{1,2})\u6708(?![\d\s]*\u65e5)',text) if 'ja' in languages else None
        if not m: return None,None
        month=int(m.group(1))
    if not 1<=month<=12: raise _invalid()
    year=today.year if month<=today.month else today.year-1
    return _month(datetime(year,month,1).date(),0),m.group(0)


def _window(text,periods,languages):
    """Pure hour parser; bare hours are rejected by resolve, not here."""
    s=_TIME_FALSE_FRIENDS.sub(' ',text)
    s=_EN_TIME_FALSE_FRIENDS.sub(' ',s)
    if 'en' in languages:
        m=_RE_EN_CLOCK.search(s)
        if m:
            h=int(m.group(2))
            if not 1<=h<=12: raise _invalid()
            h=h%12+(12 if m.group(3).lower().startswith('p') else 0)
            return (max(0,h-1),min(24,h+2)) if m.group(1) and m.group(1).lower() in ('around','about') else (h,min(24,h+1)),m.group(0)
    if 'ja' in languages:
        m=re.search(r'(\d{1,2})\u6642(\u9803|\u3054\u308d)?(?!\u9593)',s)
        if m:
            h=int(m.group(1))
            if h>23: raise _invalid()
            return (max(0,h-1),min(24,h+2)) if m.group(2) else (h,h+1),m.group(0)
    words=[]
    for label,variants in PERIOD_WORDS.items():
        words.extend((word,tuple(periods[label])) for word in variants)
    words.extend(EXTRA_WINDOWS.items())
    for word,hours in sorted(words,key=lambda x:-len(x[0])):
        english=word.isascii()
        if english and 'en' not in languages or not english and 'ja' not in languages: continue
        match=_hit(r'\b'+word.replace(' ',r'\s+')+r'\b',s) if english else re.search(re.escape(word),s)
        if match: return hours,match.group(0)
    return None,None



def _minutes(text,languages):
    """Return a minute window and its matched phrase; ignore embedded ISO times."""
    s=re.sub(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?',' ',text)
    def window(h,m,width,word,ampm=None):
        h,m,width=int(h),int(m or 0),int(width)
        if ampm:
            if not 1<=h<=12:raise _invalid()
            h=h%12+(12 if ampm.lower().startswith('p') else 0)
        if not 0<=h<=23 or not 0<=m<=59 or width<1:raise _invalid()
        start=h*60+m
        return (start,start+width),word
    if 'ja' in languages:
        match=re.search(r'(\d{1,2})\u6642(?:(\d{1,2})\u5206)?\u304b\u3089(\d{1,3})\u5206',s)
        if match:return window(*match.groups(),match[0])
    if 'en' in languages:
        match=re.search(r'\bfrom (\d{1,2})(?::(\d{2}))?\s*(am|pm) for (\d{1,3}) minutes\b',s,re.I)
        if match:return window(match[1],match[2],match[4],match[0],match[3])
    if 'ja' in languages:
        match=re.search(r'(\d{1,2})\u6642(\d{1,2})\u5206',s)
        if match:return window(match[1],match[2],1,match[0])
    match=re.search(r'(?<![\d:])(\d{1,2}):(\d{2})(?:\s*(a\.?m\.?|p\.?m\.?))?(?![\d:])',s,re.I)
    if match and ('en' in languages or match[3] is None):
        return window(match[1],match[2],1,match[0],match[3])
    return None,None


def _explicit(value,tz):
    if type(value) in (int,float): return float(value)
    if not isinstance(value,str): raise _invalid()
    dt=datetime.fromisoformat(value.replace('Z','+00:00'))
    if dt.tzinfo is None:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}',value): dt=dt.replace(tzinfo=tz)
        else: raise _invalid()
    return dt.timestamp()


def resolve(query,explicit,timezone,policy,now):
    """Return query, since/until epoch bounds and local recurring hour window.

    now is supplied by the request entrance and never read from the clock.
    """
    try:
        tz=ZoneInfo(timezone)
        point=now.astimezone(tz) if isinstance(now,datetime) else datetime.fromtimestamp(now,tz)
        if point.tzinfo is None: raise _invalid()
        cfg=policy.get('time',{}); languages=cfg.get('languages',['ja','en'])
        periods=dict(DEFAULT_PERIODS,**cfg.get('periods',{}))
        text=str(query or '')
        dates,word=_date(text,point.date(),languages)
        minutes,minutes_word=_minutes(text,languages)
        hours,time_word=(None,None) if minutes else _window(text,periods,languages)
        if minutes and not dates:raise RecallError('time_requires_date')
        if minutes and dates[1]-dates[0]!=timedelta(days=1):raise _invalid()
        if hours and not dates and not (explicit.get('since') is not None and explicit.get('until') is not None):
            raise RecallError('time_requires_date')
        start=end=None
        if dates:
            start=datetime.combine(dates[0],datetime.min.time(),tz)
            end=datetime.combine(dates[1],datetime.min.time(),tz)
            if hours and dates[1]-dates[0]==timedelta(days=1):
                start=start+timedelta(hours=hours[0]); end=datetime.combine(dates[0],datetime.min.time(),tz)+timedelta(hours=hours[1])
            if minutes:
                base=datetime.combine(dates[0],datetime.min.time(),tz)
                start=base+timedelta(minutes=minutes[0]);end=base+timedelta(minutes=minutes[1])
            start,end=start.timestamp(),end.timestamp()
        left,right=explicit.get('since'),explicit.get('until')
        if (left is None)!=(right is None): raise _invalid()
        if left is not None:
            left,right=_explicit(left,tz),_explicit(right,tz)
            if left>=right: raise _invalid()
            if start is not None:
                if max(start,left)>=min(end,right): raise _invalid()
                start,end=max(start,left),min(end,right)
            else: start,end=left,right
        if explicit.get('at') is not None and start is not None and not start<=_explicit(explicit['at'],tz)<end:
            raise _invalid()
        # Mask longest actual phrases first; do not strip substrings inside words.
        masked=text
        for value in sorted({w for w in (word,time_word,minutes_word) if w},key=len,reverse=True):
            masked=re.sub(r'(?<![A-Za-z0-9_])'+re.escape(value)+r'(?![A-Za-z0-9_])',' ',masked,flags=re.I) if value.isascii() else masked.replace(value,' ',1)
        return dict(query=' '.join(masked.split()),since=start,until=end,time_window=hours,time_minutes=minutes,
                    resolved_time=dict(since=start,until=end,timezone=timezone,time_window=hours,time_minutes=minutes),
                    temporal_modifiers=[w for w in policy.get('temporal_modifiers',[]) if w.casefold() in text.casefold()])
    except RecallError: raise
    except (ValueError,TypeError,OverflowError,KeyError) as error: raise _invalid() from error
