#!/usr/bin/env python3
"""Capture the shared loader's real ARM-rendered motion with synthetic inputs."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from PIL import Image

binary,output=map(Path,sys.argv[1:3])
if not os.environ.get('FLIPUI_MOCK'):raise SystemExit('A synthetic FLIPUI_MOCK directory is required')
with tempfile.TemporaryDirectory(prefix='flip-loading-motion-') as d:
    fb=Path(d)/'fb'
    env=dict(os.environ,FLIPUI_FAKEFB=str(fb),FLIPUI_FAKEFB1=d+'/outer',
             FLIPUI_LOADING_PREVIEW='busy',FLIPUI_EXIT_AFTER='3',FLIPUI_KEYSCRIPT='')
    process=subprocess.Popen(['qemu-arm',str(binary)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    try:
        time.sleep(.7);start=time.monotonic();frames=[]
        for i in range(20):
            time.sleep(max(0,start+i*.05-time.monotonic()))
            raw=fb.read_bytes()
            if len(raw)<1024*320:raise RuntimeError('Incomplete preview framebuffer')
            frame=Image.frombytes('RGBA',(240,320),raw,'raw','RGBA',1024).convert('RGB')
            frames.append(frame.crop((20,105,220,215)))
        _,errors=process.communicate(timeout=5)
        if process.returncode:raise RuntimeError(errors.decode())
        if all(frame.tobytes()==frames[0].tobytes() for frame in frames[1:]):raise RuntimeError('Loading preview did not animate')
        output.parent.mkdir(parents=True,exist_ok=True)
        frames[0].save(output,save_all=True,append_images=frames[1:],duration=50,loop=0,disposal=2)
    finally:
        if process.poll() is None:process.terminate();process.wait(timeout=3)
print(output)
