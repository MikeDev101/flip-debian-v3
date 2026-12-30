#!/usr/bin/env python3
"""One actual ARM/LVGL fixture for durable-store outcome checks and canonical synthetic captures."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
SCREENS=[
 ('history-delete',980),('history-batch',982),('message-delete',984),
 ('conversation-delete',986),('conversation-batch',988),('mark-all-read',990),
 ('mark-read',992),('notification-dismiss',994),
 ('history-delete-timeout',1002),('notification-dismiss-abnormal',1004),
]
SUITES={
 'outcomes':('tests/ui_store_outcome_device.c',SCREENS),
 'unread':('tests/ui_authoritative_unread_device.c',[
  ('before-reconcile',996),('after-reconcile',998),('dismissed-still-unread',1000),
 ]),
}
def capture_name(scene,number,theme,suite='outcomes'):
 suffix='-dark' if theme=='dark' else ''
 return f'{number+(theme=="dark")}-store-{scene}-unconfirmed{suffix}.png' if suite=='outcomes' else f'{number+(theme=="dark")}-unread-{scene}{suffix}.png'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--tree',type=Path,default=ROOT)
 p.add_argument('--theme',choices=('light','dark','both'),default='both')
 p.add_argument('--suite',choices=tuple(SUITES),default='outcomes')
 output=p.add_mutually_exclusive_group();output.add_argument('--out',type=Path);output.add_argument('--docs',type=Path)
 p.add_argument('--receipt',type=Path);p.add_argument('--names',action='store_true',help='print the canonical output inventory without building or rendering');args=p.parse_args();tree=args.tree.resolve();gui=tree/'build/gui'
 themes=('light','dark') if args.theme=='both' else (args.theme,)
 fixture,scenes=SUITES[args.suite]
 if args.names:
  for theme in themes:
   for scene,number in scenes:print(capture_name(scene,number,theme,args.suite))
  return 0
 source_paths=[tree/fixture,gui/'apps.c',gui/'message_notifications.c',gui/'store_outcome.h',gui/'flipui.h',gui/'job_completion.h',gui/'platform.c',gui/'Makefile',ROOT/'tools/ui-store-outcomes.py',ROOT/'tools/ui-preview-fixtures.py',ROOT/'tools/fb2png.py']
 frozen={str(path):sha(path) for path in source_paths}
 receipt={'status':'running','scope':'host ARM/QEMU only; synthetic helper statuses, actual GUI','suite':args.suite,'sources':frozen,'runs':{},'captures':{}}
 with tempfile.TemporaryDirectory(prefix='flip-store-outcomes-') as d:
  work=Path(d);objects=work/'objects';objects.mkdir()
  for source in sorted((gui/'obj').glob('*')):
   if source.suffix not in ('.o','.a') or source.name in ('main.o','apps.o','message_notifications.o'):continue
   before=source.stat();shutil.copyfile(source,objects/source.name);after=source.stat()
   if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise RuntimeError('GUI object changed during snapshot: '+str(source))
  receipt['objects']={x.name:sha(x) for x in sorted(objects.iterdir())}
  includes=[gui,gui/'lvgl',tree/'build/input',tree/'tools/ux/contacts',tree/'tools/ux/clock-alarm',tree/'tools/ux/clock-timer',tree/'tools/ux/music',tree/'tools/ux/calculator',tree/'tools/ux/nanp',gui/'vterm/include']
  binary=work/'fixture';command=['arm-linux-gnueabihf-gcc','-static','-O2','-Wall','-Wextra','-Werror','-Wno-unused-parameter','-Wno-missing-field-initializers','-DLV_CONF_INCLUDE_SIMPLE',*['-I'+str(x) for x in includes],'-DAPPS_SOURCE="'+str(gui/'apps.c')+'"','-DNOTICES_SOURCE="'+str(gui/'message_notifications.c')+'"',str(tree/fixture),*[str(x) for x in sorted(objects.glob('*.o'))],str(objects/'liblvgl.a'),str(objects/'libvterm.a'),'-lutil','-lm','-Wl,--wrap=job_run_argv','-Wl,--wrap=job_run_argv_global_read','-o',str(binary)]
  subprocess.run(command,check=True);receipt['fixture_binary_sha256']=sha(binary)
  rendered={}
  for theme in themes:
   run=work/theme;run.mkdir();fixtures=run/'fx'
   subprocess.run(['python3','-I',str(ROOT/'tools/ui-preview-fixtures.py'),str(fixtures)],check=True,stdout=subprocess.DEVNULL)
   (run/'settings').mkdir();env=dict(os.environ,FLIPUI_THEME=theme,FLIPUI_FAKEFB=str(run/'fb0'),FLIPUI_FAKEFB1=str(run/'fb1'),FLIPUI_MOCK=str(fixtures/'mock'),FLIP_CONTACTS=str(fixtures/'contacts'),FLIPUI_EVENTS=str(run/'events'),FLIP_FILE_ROOT=str(fixtures/'files'),FLIP_FILE_MOUNTS=str(fixtures/'mounts'),FLIP_SETTINGS_DIR=str(run/'settings'),FLIP_LOCK_DIR=str(run/'lock'),FLIP_MEDIA_CACHE=str(fixtures/'cache'),FLIP_MEDIA_ROOT=str(fixtures/'media'),FLIPUI_GALLERY_TOKEN='99999999999999999999999999999999',FLIP_CONTACT_PHOTOS=str(fixtures/'no-contact-photos'))
   if args.out or args.docs:env['OUTCOME_CAPTURES']=str(run)
   result=subprocess.run(['qemu-arm',str(binary)],env=env,capture_output=True,text=True,timeout=60)
   if result.returncode:
    sys.stdout.write(result.stdout);sys.stderr.write(result.stderr)
    raise subprocess.CalledProcessError(result.returncode,result.args,result.stdout,result.stderr)
   print(theme+': '+result.stdout.strip(),flush=True);receipt['runs'][theme]={'status':'PASS','stdout':result.stdout.strip()}
   if args.out or args.docs:
    from PIL import Image
    for scene,number in scenes:
     stem=scene+'-'+theme;raw=run/(stem+'.raw');outer_raw=run/(stem+'.outer.raw')
     if not raw.is_file() or not outer_raw.is_file():raise RuntimeError('missing fixture capture '+stem)
     main_png=run/(stem+'.png');outer_png=run/(stem+'.outer.png')
     subprocess.run(['python3','-I',str(ROOT/'tools/fb2png.py'),str(raw),str(main_png),'xres=240 yres=320 xvirt=256 yvirt=960 xoff=0 yoff=0 bpp=32 line=1024 r=0/8 g=8/8 b=16/8 a=24/8'],check=True)
     if args.docs:
      subprocess.run(['python3','-I',str(ROOT/'tools/fb2png.py'),str(outer_raw),str(outer_png),'xres=128 yres=128 xvirt=128 yvirt=128 xoff=0 yoff=0 bpp=16 line=256 r=11/5 g=5/6 b=0/5 a=0/0'],check=True)
      main=Image.open(main_png);outer=Image.open(outer_png);canvas=Image.new('RGB',(main.width+outer.width+12,main.height),(40,40,40));canvas.paste(main,(0,0));canvas.paste(outer,(main.width+12,0))
      name=capture_name(scene,number,theme,args.suite)
      combined=run/name;canvas.resize((canvas.width*2,canvas.height*2),Image.Resampling.NEAREST).save(combined);rendered[name]=combined
     else:rendered[main_png.name]=main_png
  if {str(path):sha(path) for path in source_paths}!=frozen:raise RuntimeError('capture source changed while fixture ran')
  destination=args.docs or args.out
  if destination:
   destination.mkdir(parents=True,exist_ok=True)
   for name,source in rendered.items():
    target=destination/name;shutil.copyfile(source,target);receipt['captures'][name]=sha(target);print(target,flush=True)
  receipt['status']='PASS'
  if args.receipt:args.receipt.parent.mkdir(parents=True,exist_ok=True);args.receipt.write_text(json.dumps(receipt,indent=2)+'\n')
 return 0
if __name__=='__main__':raise SystemExit(main())
