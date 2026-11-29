#!/usr/bin/env python3
"""Decode this phone's FPWea tones for the native PCM player; output is private.

Usage: extract-alert-tones.py FPWea.apk OUTPUT_DIRECTORY
Requires host ffmpeg. No proprietary audio belongs in git.
"""
from pathlib import Path
import subprocess
import sys
import tempfile
import os
import wave
import zipfile

NAMES=('default_tone','etws_default','etws_earthquake','etws_tsunami','etws_other_disaster','info','area')


def extract(apk, destination):
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    # Finish every decode before touching the cached set; publish each file by
    # rename on the same filesystem. The build checks the entire set, so an
    # interrupted publication is repaired instead of accepting the first file.
    with zipfile.ZipFile(apk) as archive, tempfile.TemporaryDirectory(prefix='.tones-',dir=destination.parent) as work:
        for name in NAMES:
            data=archive.read('res/raw/'+name+'.ogg')
            target=Path(work)/(name+'.wav')
            subprocess.run(['ffmpeg','-nostdin','-v','error','-f','ogg','-i','pipe:0',
                '-map_metadata','-1','-ac','1','-ar','48000','-c:a','pcm_s16le','-f','wav',str(target)],
                input=data,check=True)
            target.chmod(0o644)
        check(work)
        for name in NAMES:
            os.replace(Path(work)/(name+'.wav'),destination/(name+'.wav'))


def check(destination):
    for name in NAMES:
        with wave.open(str(Path(destination)/(name+'.wav'))) as source:
            seconds=source.getnframes()/source.getframerate()
            target=10.5 if name=='default_tone' else 0.6 if name in ('info','area') else 10
            if source.getnchannels()!=1 or source.getsampwidth()!=2 or source.getframerate()!=48000 or abs(seconds-target)>0.05:
                raise ValueError('Invalid stock alert tone: '+name)


if __name__=='__main__':
    if len(sys.argv)!=3:raise SystemExit(__doc__)
    if sys.argv[1]=='--check':
        try:check(sys.argv[2])
        except (OSError,EOFError,wave.Error,ValueError):raise SystemExit(1)
    else:extract(*sys.argv[1:])
