#!/usr/bin/env python3
"""Offline independent timezone/recurrence oracle: native sanitizer and static ARM."""
import argparse
import hashlib
import importlib.util
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]

def module(name,filename):
    spec=importlib.util.spec_from_file_location(name,HERE/filename)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value);return value

emit=module('calendar_oracle_emit','emit.py')

def prepare(work):
    core=work/'core';core.mkdir()
    for name,digest in json.loads((HERE/'base-source.json').read_text()).items():
        data=(ROOT/name).read_bytes()
        if hashlib.sha256(data).hexdigest()!=digest:raise RuntimeError('frozen core input changed: '+name)
        (core/Path(name).name).write_bytes(data)
    data=json.loads((HERE/'fixtures.json').read_text());manifest=json.loads((HERE/'tzif-manifest.json').read_text())
    for key,digest in manifest['sha256'].items():
        if hashlib.sha256((HERE/'tzif'/key).read_bytes()).hexdigest()!=digest:raise RuntimeError('TZif input changed '+key)
    if {x['key']:x['sha256'] for x in data['zone_tables']}!=manifest['sha256']:raise RuntimeError('fixture TZif provenance mismatch')
    counts={'manual_anchors':len(json.loads((HERE/'manual-anchors.json').read_text())),
            'zones':len(data['zone_tables']),'resolve':len(data['resolve']),'series':len(data['series']),
            'expected_occurrences':sum(len(e['rows']) for e in data['series']),
            'series_strict_refusals':sum(bool(e['error']) for e in data['series']),
            'reminders':len(data['reminders']),'reminder_strict_refusals':sum(bool(e['error']) for e in data['reminders'])}
    if data['counts']!=counts:raise RuntimeError('frozen reference count mismatch')
    (core/'data.h').write_text(emit.render(data));shutil.copy2(HERE/'test_oracle.c',core/'test_oracle.c')
    return core,data

def build(compiler,binary,core,sanitize=False):
    flags=['-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-pie','-no-pie'] if sanitize else ['-O2','-static']
    subprocess.run([compiler,'-std=gnu11','-Wall','-Wextra','-Werror',*flags,str(core/'cal_rules.c'),str(core/'test_oracle.c'),'-o',str(binary)],check=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--only',choices=['native','arm']);parser.add_argument('--keep',action='store_true');parser.add_argument('--regenerate-check',action='store_true');parser.add_argument('--output',type=Path)
    args=parser.parse_args();before=(os.environ.get('TZ'),time.tzname,hashlib.sha256(Path('/etc/localtime').read_bytes()).hexdigest())
    if args.regenerate_check:
        generator=module('calendar_oracle_generate','generate.py')
        generator.validate_anchors()
        generated={'generator':'Python zoneinfo UTC round-trip oracle; no C imports','python':generator.sys.version,
                   'tzif_parser_source_sha256':hashlib.sha256(Path(generator._common.__file__).read_bytes()).hexdigest(),
                   'zone_tables':generator.offset_tables(),'resolve':generator.resolution_cases(),'series':generator.series_cases(),'reminders':generator.reminder_cases()}
        frozen=json.loads((HERE/'fixtures.json').read_text())
        for key,value in generated.items():
            if frozen[key]!=value:raise RuntimeError('independent regeneration changed '+key)
    work=Path(tempfile.mkdtemp(prefix='calendar-oracle-'))
    try:
        core,data=prepare(work);runs={}
        hashes={name:hashlib.sha256((core/name).read_bytes()).hexdigest() for name in ('cal_rules.c','cal_rules.h','test_oracle.c','data.h')}
        for arch,compiler,runtime in [('native','cc',[]),('arm','arm-linux-gnueabihf-gcc',['qemu-arm'])]:
            if args.only and args.only!=arch:continue
            binary=work/('oracle-'+arch);build(compiler,binary,core,sanitize=arch=='native')
            result=subprocess.run([*runtime,str(binary)],capture_output=True,text=True,check=True,env={**os.environ,'ASAN_OPTIONS':'detect_leaks=1:abort_on_error=1'})
            match=re.fullmatch(r'PASS ORACLE ([1-9][0-9]*) assertions; ([0-9]+) resolve; ([0-9]+) series; ([0-9]+) occurrences; ([0-9]+) reminders\n',result.stdout)
            expected=(data['counts']['resolve'],data['counts']['series'],data['counts']['expected_occurrences'],data['counts']['reminders'])
            if not match or tuple(map(int,match.groups()[1:]))!=expected:raise RuntimeError('runtime oracle count/output mismatch')
            print(arch,result.stdout.strip());runs[arch]={'assertions':int(match.group(1)),'output':result.stdout.strip(),'binary_sha256':hashlib.sha256(binary.read_bytes()).hexdigest()}
        if len({run['assertions'] for run in runs.values()})!=1:raise RuntimeError('architecture assertion-count mismatch')
        after=(os.environ.get('TZ'),time.tzname,hashlib.sha256(Path('/etc/localtime').read_bytes()).hexdigest())
        if before!=after:raise RuntimeError('host timezone state changed during oracle run')
        report={'scope':'OFFLINE native sanitizer/static ARM QEMU only','result':'PASS','counts':data['counts'],'source_closure_sha256':hashes,
                'fixtures_sha256':hashlib.sha256((HERE/'fixtures.json').read_bytes()).hexdigest(),'TZif':json.loads((HERE/'tzif-manifest.json').read_text()),
                'runs':runs,'host_timezone_unchanged':True,'phone_run':False}
        if args.output:args.output.write_text(json.dumps(report,indent=2)+'\n')
    finally:
        if args.keep:print('Private oracle build retained:',work)
        else:shutil.rmtree(work)

if __name__=='__main__':main()
