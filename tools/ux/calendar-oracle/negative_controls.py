#!/usr/bin/env python3
"""Compiled negative controls: algorithm defects and independent-data corruption."""
import argparse
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('calendar_oracle_check',HERE/'check.py')
check=importlib.util.module_from_spec(spec);spec.loader.exec_module(check)
MUTATIONS=[
 ('latest-fold-instead-of-first', [('wall=cal_wall_seconds(w),best=INT64_MAX','wall=cal_wall_seconds(w),best=INT64_MIN'),('candidate<best','candidate>best'),('if(best==INT64_MAX)','if(best==INT64_MIN)')]),
 ('normalize-nonexistent-local', [('if(best==INT64_MAX)return bad(EDOM);','if(best==INT64_MAX)best=wall-off;')]),
 ('count-gap-as-instance', [('if(errno==EDOM)continue;','if(errno==EDOM){seen++;continue;}')]),
 ('wall-duration-instead-of-exact', [('end=begin+(last-first);','end=begin+cal_wall_seconds(e->end)-cal_wall_seconds(e->start);')]),
 ('all-day-AUTO-is-elapsed', [('event->reminder_basis==CAL_REMINDER_AUTO&&event->all_day','event->reminder_basis==CAL_REMINDER_AUTO&&!event->all_day')]),
 ('explicit-PT24H-is-nominal', [('event->reminder_basis==CAL_REMINDER_AUTO&&event->all_day','event->reminder_basis!=CAL_REMINDER_NOMINAL&&event->all_day')]),
 ('mixed-nominal-duration-flattened', [('if(event->reminder_basis==CAL_REMINDER_NOMINAL)return event->reminder_days;','if(event->reminder_basis==CAL_REMINDER_NOMINAL)return (unsigned)event->reminder_minutes/1440;')]),
 ('clamp-invalid-month-date', [('if(!cal_when_valid(w))continue; /* a 31st/29Feb absent in a period is skipped, never clamped */','if(!cal_when_valid(w))w.day=month_days(w.year,w.month);')]),
]

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--only',choices=['native','arm']);args=parser.parse_args()
    baseline=['python3','-I',str(HERE/'check.py')]+(['--only',args.only] if args.only else [])
    subprocess.run(baseline,check=True,stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(prefix='calendar-oracle-negatives-') as tmp:
        work=Path(tmp);core,data=check.prepare(work)
        original=(core/'cal_rules.c').read_text();driver=(core/'test_oracle.c').read_text()
        cases=[]
        for name,replacements in MUTATIONS:
            text=original
            for old,new in replacements:
                if text.count(old)!=1:raise RuntimeError(name+': ambiguous mutation site')
                text=text.replace(old,new,1)
            cases.append((name,text,driver,data))
        cases.append(('round-offset-to-whole-hour',original,driver.replace('*out=z->points[a].offset;','*out=(z->points[a].offset/3600)*3600;'),data))
        for category in ('resolve','series','reminders'):
            altered=copy.deepcopy(data)
            if category=='resolve':next(c for c in altered['resolve'] if not c['error'])['utc']+=60
            elif category=='series':next(c for c in altered['series'] if c['rows'])['rows'][0]['end']+=60
            else:next(c for c in altered['reminders'] if c['reminder_result']==1)['deadline']+=60
            cases.append(('wrong-independent-'+category,original,driver,altered))
        caught=0
        for arch,compiler,runtime in [('native','cc',[]),('arm','arm-linux-gnueabihf-gcc',['qemu-arm'])]:
            if args.only and args.only!=arch:continue
            for name,rules,test,data_case in cases:
                (core/'cal_rules.c').write_text(rules);(core/'test_oracle.c').write_text(test);(core/'data.h').write_text(check.emit.render(data_case))
                binary=work/('negative-'+arch)
                check.build(compiler,binary,core,sanitize=arch=='native') # setup errors never count
                run=subprocess.run([*runtime,str(binary)],capture_output=True,text=True)
                if run.returncode==0:raise RuntimeError('SURVIVED '+name)
                if not run.stderr.startswith('FAIL ORACLE '):raise RuntimeError('unexpected failure '+name+': '+run.stderr[:1000])
                caught+=1;print('CAUGHT',arch,name,':',run.stderr.splitlines()[0],flush=True)
        print(f'PASS {caught}/{len(cases)*(1 if args.only else 2)} compiled independent negative controls')

if __name__=='__main__':main()
