#!/usr/bin/env python3
"""Independent civil-time expectations from frozen TZif via Python zoneinfo.

No core code is imported and no host/process timezone is changed. Nonexistent
local times are detected by UTC round trips, never normalized into expected data.
"""
from datetime import datetime,timedelta,timezone
from io import BytesIO
import calendar
import hashlib
import json
from pathlib import Path
import platform
import sys
from zoneinfo import ZoneInfo,_common

HERE=Path(__file__).resolve().parent
UTC=timezone.utc
EPOCH=datetime(1970,1,1,tzinfo=UTC)
NAIVE=datetime(1970,1,1)
LOW=datetime(1970,1,1)
HIGH=datetime(2037,12,31,23,59,59)
GUARD_LOW=int((datetime(1969,11,1,tzinfo=UTC)-EPOCH).total_seconds())
GUARD_HIGH=int((datetime(2038,2,2,tzinfo=UTC)-EPOCH).total_seconds())
KEYS=('UTC','America/New_York','Europe/Berlin','Australia/Lord_Howe','Asia/Kathmandu','Pacific/Apia','America/Sao_Paulo','Europe/Dublin','Africa/Casablanca')
ZONES={key:ZoneInfo.from_file(BytesIO((HERE/'tzif'/key).read_bytes()),key=key) for key in KEYS}

def seconds(value):return int((value.astimezone(UTC)-EPOCH).total_seconds())
def fields(value):return [value.year,value.month,value.day,value.hour,value.minute,value.second]
def wall(value):return int((value-NAIVE).total_seconds())
def parse(value):return datetime.fromisoformat(value)
def candidates(value,key):
    # fold is input metadata, not a normalization instruction. A candidate is
    # admissible ONLY when the UTC->local fields round-trip to the original.
    found=set()
    for fold in (0,1):
        utc=value.replace(tzinfo=ZONES[key],fold=fold).astimezone(UTC)
        if utc.astimezone(ZONES[key]).replace(tzinfo=None)==value:found.add(seconds(utc))
    return sorted(found)
def resolve(value,key):
    if not LOW<=value<=HIGH:return None,'ERANGE'
    options=candidates(value,key)
    return (options[0],None) if options else (None,'EDOM')
def cname(value):return json.dumps(value,ensure_ascii=True)
def cw(value):return '{'+','.join(map(str,value if isinstance(value,list) else fields(value)))+'}'

def validate_anchors():
    anchors=json.loads((HERE/'manual-anchors.json').read_text())
    for a in anchors:
        got=candidates(parse(a['local']),a['zone'])
        expected=[seconds(parse(x)) for x in a['utc']]
        if got!=expected:raise AssertionError(('manual anchor disagrees',a,got))
    return len(anchors)

def offset_tables():
    result=[]
    for key in KEYS:
        data=(HERE/'tzif'/key).read_bytes()
        _,transitions,*_=_common.load_data(BytesIO(data))
        def offset(t):return int((EPOCH+timedelta(seconds=t)).astimezone(ZONES[key]).utcoffset().total_seconds())
        points=[[GUARD_LOW,offset(GUARD_LOW)]]
        for t in transitions:
            if GUARD_LOW<t<GUARD_HIGH and offset(t)!=points[-1][1]:points.append([t,offset(t)])
        # Stored transitions cover this bounded guard. Verify ZoneInfo's POSIX
        # continuation too rather than assuming the final stored offset forever.
        ix=0
        for t in range(GUARD_LOW,GUARD_HIGH,6*3600):
            while ix+1<len(points) and points[ix+1][0]<=t:ix+=1
            if points[ix][1]!=offset(t):raise RuntimeError('unrepresented POSIX transition '+key)
        for ix in range(1,len(points)):
            t=points[ix][0]
            assert offset(t-1)==points[ix-1][1] and offset(t)==points[ix][1] and offset(t+1)==points[ix][1]
        result.append({'key':key,'sha256':hashlib.sha256(data).hexdigest(),'points':points,'guard':[GUARD_LOW,GUARD_HIGH]})
    return result

def resolution_cases():
    out=[]
    anchors=[('America/New_York','2026-03-08T02:30','gap'),('America/New_York','2026-11-01T01:30','fold'),
      ('Europe/Berlin','2026-03-29T02:30','gap'),('Europe/Berlin','2026-10-25T02:30','fold'),
      ('Australia/Lord_Howe','2026-10-04T02:15','gap'),('Australia/Lord_Howe','2026-04-05T01:45','fold'),
      ('Asia/Kathmandu','1986-01-01T00:05','gap'),('Asia/Kathmandu','2026-11-23T12:00','unique'),
      ('Pacific/Apia','2011-12-30T12:00','gap'),('Pacific/Apia','2011-04-02T03:30','fold'),
      ('America/Sao_Paulo','2018-11-04T00:30','gap'),('America/Sao_Paulo','2019-02-16T23:30','fold'),
      ('Europe/Dublin','2026-03-29T01:30','gap'),('Europe/Dublin','2026-10-25T01:30','fold'),
      ('Africa/Casablanca','2024-03-10T02:30','fold'),('Africa/Casablanca','2024-04-14T02:30','gap')]
    def add(key,value,name):
        opts=candidates(value,key);valid=LOW<=value<=HIGH
        out.append({'name':name,'zone':key,'local':fields(value),'valid':valid,'wall':wall(value) if valid else -1,
                    'kind':'range' if not valid else 'gap' if not opts else 'fold' if len(opts)>1 else 'unique',
                    'error':'EINVAL' if not valid else 'EDOM' if not opts else None,'utc':min(opts) if valid and opts else 0,'alternatives':opts})
    for key,value,kind in anchors:
        value=parse(value);opts=candidates(value,key)
        actual='gap' if not opts else 'fold' if len(opts)>1 else 'unique'
        assert actual==kind,(key,value,kind,actual)
        for delta in range(-7200,7201,300):add(key,value+timedelta(seconds=delta),f'{key}:{value.isoformat()}:{delta:+}')
    for key in KEYS:
        for value in (LOW,LOW+timedelta(hours=23,minutes=59,seconds=59),HIGH.replace(hour=0,minute=0,second=0),HIGH,
                      LOW-timedelta(seconds=1),HIGH+timedelta(seconds=1)):
            add(key,value,key+':bound:'+value.isoformat())
    for value in ('2011-12-29T23:59:59','2011-12-31T00:00:00','1986-01-01T00:14:59','1986-01-01T00:15:00'):
        key='Pacific/Apia' if value.startswith('2011') else 'Asia/Kathmandu';add(key,parse(value),key+':edge:'+value)
    for value in ('1972-02-29T12:00','2000-02-29T12:00','2028-02-29T12:00'):
        add('UTC',parse(value),'leap-valid:'+value)
    for value in ([2026,2,29,0,0,0],[2037,2,29,0,0,0],[2026,0,1,0,0,0],[2026,1,0,0,0,0],[2026,1,1,24,0,0],[2026,1,1,0,0,60]):
        try:datetime(*value)
        except ValueError:pass
        else:raise AssertionError('malformed negative control is actually valid')
        out.append({'name':'invalid-fields:'+repr(value),'zone':'UTC','local':value,'valid':False,'wall':-1,'kind':'invalid','error':'EINVAL','utc':0,'alternatives':[]})
    return out

def event(name,key,start,end,*,all_day=False,freq='once',count=0,interval=1,until=None,until_utc=False,exdates=(),weekdays=0,monthday=0,lead=-1,basis='auto',days=0):
    return {'name':name,'zone':key,'start':fields(parse(start)),'end':fields(parse(end)),'all_day':all_day,
      'frequency':freq,'count':count,'interval':interval,'until':fields(parse(until)) if until else [0]*6,'until_utc':until_utc,
      'exdates':[fields(parse(x)) for x in exdates],'weekdays':weekdays,'monthday':monthday,'lead':lead,'basis':basis,'days':days}

def expected_rows(e):
    start=datetime(*e['start']);end=datetime(*e['end']);key=e['zone']
    if not LOW<=start<=HIGH or not LOW<=end<=HIGH:return [],'EINVAL'
    starts=candidates(start,key);ends=candidates(end,key)
    if not e['all_day'] and starts and not ends:return [],'EDOM'
    span=end-start;exact=(min(ends)-min(starts)) if starts and ends else None
    rows=[];seen=0
    # Independent Python civil iterator, not a port of C's recurrence loops.
    for n in range(1000):
        freq=e['frequency'];interval=e['interval']
        if freq=='once':
            if n:break
            value=start
        elif freq=='daily':value=start+timedelta(days=n*interval)
        elif freq=='weekly':
            value=start+timedelta(days=n)
            # ISO Monday anchor, then explicit Sunday bit-mask from the fixture.
            anchor=(start-timedelta(days=start.weekday())).date()
            if ((value.date()-anchor).days//7)%interval:continue
            mask=e['weekdays'] or 1<<((start.weekday()+1)%7)
            if not mask&(1<<((value.weekday()+1)%7)):continue
        else:
            months=(n*interval if freq=='monthly' else n*interval*12)
            index=start.year*12+start.month-1+months;year,month=divmod(index,12);month+=1
            if year>2037:break
            day=e['monthday'] if e['monthday']>0 else calendar.monthrange(year,month)[1]+e['monthday']+1 if e['monthday'] else start.day
            try:value=start.replace(year=year,month=month,day=day)
            except ValueError:continue # invalid dates are absent, never clamped
        if value>HIGH:break
        opts=candidates(value,key)
        if not opts:continue # invalid local RRULE values do not consume COUNT
        utc=min(opts)
        until=e['until']
        if until[0] and ((utc>wall(datetime(*until))) if e['until_utc'] else value>datetime(*until)):break
        if e['count'] and seen>=e['count']:break
        seen+=1
        if fields(value) in e['exdates']:continue
        if e['all_day']:
            finish=value+span
            if not LOW<=finish<=HIGH:return [],'ERANGE'
            ends=candidates(finish,key)
            if not ends:return [],'EDOM'
            stop=min(ends)
        else:
            if exact is None:return [],'EDOM'
            stop=utc+exact
        rows.append({'original':fields(value),'start':utc,'end':stop})
    else:raise RuntimeError('independent recurrence bound reached '+e['name'])
    return sorted(rows,key=lambda row:row['start']),None

def series_cases():
    out=[]
    seeds=[('NYspring','America/New_York','2026-03-06T02:30','2026-03-06T03:30'),('NYfall','America/New_York','2026-10-30T01:30','2026-10-30T02:30'),
      ('Berlinspring','Europe/Berlin','2026-03-27T02:30','2026-03-27T03:30'),('Berlinfall','Europe/Berlin','2026-10-23T02:30','2026-10-23T03:30'),
      ('LHspring','Australia/Lord_Howe','2026-10-02T02:15','2026-10-02T03:15'),('LHfall','Australia/Lord_Howe','2026-04-03T01:45','2026-04-03T02:45'),
      ('KTMquarter','Asia/Kathmandu','1985-12-30T00:05','1985-12-30T01:05'),('Apia24h','Pacific/Apia','2011-12-28T12:00','2011-12-28T13:00'),
      ('SPmidnight','America/Sao_Paulo','2018-11-02T00:30','2018-11-02T01:30'),('SPfold','America/Sao_Paulo','2019-02-14T23:30','2019-02-15T00:30'),
      ('Dublinspring','Europe/Dublin','2026-03-27T01:30','2026-03-27T02:30'),('Dublinfall','Europe/Dublin','2026-10-23T01:30','2026-10-23T02:30'),
      ('Casafold','Africa/Casablanca','2024-03-08T02:30','2024-03-08T03:30'),('Casagap','Africa/Casablanca','2024-04-12T02:30','2024-04-12T03:30')]
    for name,key,start,end in seeds:
        out.append(event(name,key,start,end,freq='daily',count=5))
        out.append(event(name+'-excluded',key,start,end,freq='daily',count=5,exdates=[start]))
    for name,key,start,end in [('NYexactfall','America/New_York','2026-11-01T00:30','2026-11-01T02:30'),('NYexactspring','America/New_York','2026-03-08T01:30','2026-03-08T03:30'),
                               ('LHexactfall','Australia/Lord_Howe','2026-04-05T01:00','2026-04-05T02:30'),('LHexactspring','Australia/Lord_Howe','2026-10-04T01:30','2026-10-04T03:30')]:
        out.append(event(name,key,start,end,freq='weekly',count=3))
    for key in KEYS:
        out.append(event(key+'-biweekly',key,'2026-03-02T09:00','2026-03-02T10:00',freq='weekly',count=5,interval=2,weekdays=10))
        out.append(event(key+'-month31',key,'2026-01-31T09:00','2026-01-31T10:00',freq='monthly',count=4))
        out.append(event(key+'-leap',key,'2024-02-29T09:00','2024-02-29T10:00',freq='yearly',count=4))
    for name,key,start in [('NYfallDay','America/New_York','2026-10-31'),('NYspringDay','America/New_York','2026-03-07'),('LHfallDay','Australia/Lord_Howe','2026-04-04'),('LHspringDay','Australia/Lord_Howe','2026-10-03'),
                           ('ApiaMissingEnd','Pacific/Apia','2011-12-29'),('ApiaMissingStart','Pacific/Apia','2011-12-30'),('SPMissingEnd','America/Sao_Paulo','2018-11-03'),('SPMissingStart','America/Sao_Paulo','2018-11-04'),('KTMMissingEnd','Asia/Kathmandu','1985-12-31')]:
        day=parse(start);out.append(event(name,key,day.isoformat(),(day+timedelta(days=1)).isoformat(),all_day=True,freq='daily',count=3))
    out += [event('lower-zone','Asia/Kathmandu','1970-01-01T00:00','1970-01-01T01:00',freq='daily',count=2),
      event('upper-zone','America/New_York','2037-12-30T22:00','2037-12-30T23:00',freq='daily',count=3),
      event('upper-day-end','UTC','2037-12-30','2037-12-31',all_day=True,freq='daily',count=2),
      event('invalid-upper-end','UTC','2037-12-31','2038-01-01',all_day=True),
      event('timed-master-end-gap','America/New_York','2026-03-08T01:30','2026-03-08T02:30',freq='weekly',count=2)]
    out += [event('NYlocalUntil','America/New_York','2026-03-06T02:30','2026-03-06T03:30',freq='daily',until='2026-03-10T02:30'),
      event('NYutcUntil','America/New_York','2026-03-06T02:30','2026-03-06T03:30',freq='daily',until='2026-03-10T06:30',until_utc=True),
      event('NYdateUntil','America/New_York','2026-03-07','2026-03-08',all_day=True,freq='daily',until='2026-03-09'),
      event('last-month-day','UTC','2026-01-31T09:00','2026-01-31T10:00',freq='monthly',count=4,monthday=-1),
      event('UTCmaxCOUNT730','UTC','2025-01-01T09:00','2025-01-01T10:00',freq='daily',count=730),
      event('NYmaxCOUNT730','America/New_York','2025-01-01T02:30','2025-01-01T03:30',freq='daily',count=730)]
    for e in out:
        rows,error=expected_rows(e);e.update(rows=rows,error=error,gaps=[])
        if not error and rows and e['frequency']=='daily':
            value=datetime(*e['start']);last=max(datetime(*r['original']) for r in rows)
            while value<=last:
                if not candidates(value,e['zone']):e['gaps'].append(fields(value))
                value+=timedelta(days=e['interval'])
            assert len(e['gaps'])<=4
        e['from']=max(-2764800,wall(datetime(*e['start']))-3*86400)
        e['to']=2151446400
    return out

def reminder_cases():
    out=[]
    dates=[('America/New_York','2026-11-02'),('America/New_York','2026-03-09'),('Europe/Berlin','2026-10-26'),('Europe/Berlin','2026-03-30'),
      ('Australia/Lord_Howe','2026-04-06'),('Australia/Lord_Howe','2026-10-05'),('Asia/Kathmandu','1986-01-02'),('Asia/Kathmandu','2026-11-23'),
      ('Pacific/Apia','2011-12-31'),('America/Sao_Paulo','2018-11-05'),('Europe/Dublin','2026-10-26'),('Europe/Dublin','2026-03-30'),
      ('Africa/Casablanca','2024-03-11'),('Africa/Casablanca','2024-04-15'),('UTC','1970-01-01'),('Asia/Kathmandu','1970-01-01'),('America/New_York','2037-12-30')]
    for key,date in dates:
        value=parse(date)
        for lead,basis,days in [(1440,'auto',0),(1440,'elapsed',0),(1440,'nominal',1),(0,'auto',0),(-1,'auto',0)]:
            out.append(event(key+':'+date+':'+basis+':'+str(lead),key,value.isoformat(),(value+timedelta(days=1)).isoformat(),all_day=True,lead=lead,basis=basis,days=days))
    for key,date in [('America/New_York','2026-11-03'),('Australia/Lord_Howe','2026-04-07')]:
        value=parse(date)
        for basis,days in [('nominal',1),('nominal',2),('elapsed',0)]:
            out.append(event(key+':P1DT25H-vs-P2DT1H:'+str(days),key,value.isoformat(),(value+timedelta(days=1)).isoformat(),all_day=True,lead=2940,basis=basis,days=days))
    for key,date in [('America/New_York','2026-03-08T03:30'),('America/New_York','2026-11-02T01:30'),('Australia/Lord_Howe','2026-10-04T03:00'),('Asia/Kathmandu','2026-11-23T12:00')]:
        value=parse(date)
        for lead in (5,15,120):out.append(event(key+':timed:'+date+':'+str(lead),key,date,(value+timedelta(hours=1)).isoformat(),lead=lead,basis='elapsed'))
    for e in out:
        value=datetime(*e['start']);utc,error=resolve(value,e['zone']);assert error is None,e
        e['start_utc']=utc;e['deadline']=0;e['error']=None;e['reminder_result']=0 if e['lead']<0 else 1
        if e['lead']<0:continue
        days=e['days'] if e['basis']=='nominal' else e['lead']//1440 if e['basis']=='auto' and e['all_day'] and e['lead']>0 and e['lead']%1440==0 else 0
        prior=value-timedelta(days=days)
        at,error=resolve(prior,e['zone']) if days else (utc,None)
        if error:e['error']=error;e['reminder_result']=-1
        else:e['deadline']=at-(e['lead']-days*1440)*60
    return out

def main():
    anchors=validate_anchors()
    data={'generator':'Python zoneinfo UTC round-trip oracle; no C imports','python':sys.version,
          'tzif_parser_source_sha256':hashlib.sha256(Path(_common.__file__).read_bytes()).hexdigest(),
          'zone_tables':offset_tables(),'resolve':resolution_cases(),'series':series_cases(),'reminders':reminder_cases()}
    data['counts']={'manual_anchors':anchors,'zones':len(data['zone_tables']),'resolve':len(data['resolve']),'series':len(data['series']),'expected_occurrences':sum(len(x['rows']) for x in data['series']),
                    'series_strict_refusals':sum(bool(x['error']) for x in data['series']),'reminders':len(data['reminders']),'reminder_strict_refusals':sum(bool(x['error']) for x in data['reminders'])}
    (HERE/'fixtures.json').write_text(json.dumps(data,indent=2)+'\n')
    print(json.dumps(data['counts'],sort_keys=True))

if __name__=='__main__':main()
