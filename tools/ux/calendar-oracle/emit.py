"""Render frozen independently generated JSON to C fixture data, no core decisions."""
import json
from pathlib import Path

def cstr(value):return json.dumps(value,ensure_ascii=True)
def when(value):return '{'+','.join(map(str,value))+'}'
def event(e):
    freq={'once':'CAL_ONCE','daily':'CAL_DAILY','weekly':'CAL_WEEKLY','monthly':'CAL_MONTHLY','yearly':'CAL_YEARLY'}[e['frequency']]
    rule='{.frequency='+freq+f',.interval={e["interval"]},.count={e["count"]},.until='+when(e['until'])+f',.until_utc={int(e["until_utc"])},.weekdays={e["weekdays"]},.monthday={e["monthday"]}'+'}'
    return '{'+cstr(e['name'])+','+cstr(e['zone'])+','+when(e['start'])+','+when(e['end'])+','+str(int(e['all_day']))+','+rule+f', {e["lead"]}, CAL_REMINDER_{e["basis"].upper()}, {e["days"]}'+'}'

def render(data):
    lines=['/* Generated from fixtures.json; numeric expectations come from Python zoneinfo. */']
    for i,zone in enumerate(data['zone_tables']):
        lines.append(f'static const struct zone_point points_{i}[]={{'+','.join('{'+str(t)+'LL,'+str(o)+'}' for t,o in zone['points'])+'};')
    lines.append('static const struct oracle_zone zones[]={'+','.join('{'+cstr(z['key'])+f',points_{i},sizeof points_{i}/sizeof points_{i}[0],{z["guard"][1]}LL'+'}' for i,z in enumerate(data['zone_tables']))+'};')
    lines.append('static const struct resolution resolve_cases[]={')
    for c in data['resolve']:
        lines.append('{'+cstr(c['name'])+','+cstr(c['zone'])+','+when(c['local'])+f',{int(c["valid"])},{c["wall"]}LL,{c["error"] or 0},{c["utc"]}LL'+'},')
    lines.append('};')
    for i,e in enumerate(data['series']):
        if e['rows']:lines.append(f'static const struct expected rows_{i}[]={{'+','.join('{'+when(r['original'])+f',{r["start"]}LL,{r["end"]}LL'+'}' for r in e['rows'])+'};')
    lines.append('static const struct series_case series_cases[]={')
    for i,e in enumerate(data['series']):
        ex='{'+','.join(when(x) for x in e['exdates'])+'}' if e['exdates'] else '{{0}}'
        gaps='{'+','.join(when(x) for x in e['gaps'])+'}' if e['gaps'] else '{{0}}'
        lines.append('{'+event(e)+f',{e["from"]}LL,{e["to"]}LL,{len(e["exdates"])},'+ex+f',{len(e["gaps"])},'+gaps+','+str(e['error'] or 0)+f',{"rows_"+str(i) if e["rows"] else "NULL"},{len(e["rows"])}'+'},')
    lines.append('};\nstatic const struct reminder_case reminder_cases[]={')
    for e in data['reminders']:
        lines.append('{'+event(e)+f',{e["start_utc"]}LL,{e["deadline"]}LL,{e["reminder_result"]},{e["error"] or 0}'+'},')
    lines.append('};\n')
    return '\n'.join(lines)
