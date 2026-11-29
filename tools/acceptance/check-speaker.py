#!/usr/bin/env python3
"""Run the stock HAL loudspeaker/microphone probe on the idle, connected handset.

Build first with tools/build-stock-radio.sh tools/telephony/audio-stock-probe.c OUT.so.
The handset plays a low-level 1 kHz tone for about one second and samples
ambient sound before and during it. Use an idle phone in a private room.
Recordings stay in a private handset temporary directory and are removed
when the probe exits normally. Only numerical results come back to the host.
"""
import argparse
import base64
from pathlib import Path
import subprocess
import sys

TOOLS = Path(__file__).resolve().parents[1]
REMOTE = r"""
from pathlib import Path
import base64,importlib.util,json,os,subprocess,tempfile,wave

def require_audible():
    try:
        Path('/run/flip-quiet-test').lstat()
    except FileNotFoundError:
        return
    raise SystemExit('Speaker test refused while quiet mode is active')

def idle():
    calls=Path('/run/flip-modem.sock.calls').read_text().splitlines()
    return calls[1:]==['+FLIPCALL: idle'] and subprocess.run(
        ['pgrep','-x','flip-audiod'],stdout=subprocess.DEVNULL).returncode==1

require_audible()
if not idle():
    raise SystemExit('Speaker test needs an idle handset with audio released')
with tempfile.TemporaryDirectory(prefix='.speaker-',dir='/usr/local/lib/flip') as code, \
     tempfile.TemporaryDirectory(prefix='flip-audio-accept-',dir='/run') as directory:
    work=Path(directory)
    lib=Path(code)/'probe.so'
    lib.write_bytes(base64.b64decode(probe))
    helper=work/'measure.py'
    helper.write_bytes(base64.b64decode(analyser))
    spec=importlib.util.spec_from_file_location('measure',helper)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    levels=[]
    for pose in ('capture-room','capture'):
        if not idle():
            raise SystemExit('A call or audio owner started during the speaker test')
        raw=work/(pose+'.pcm')
        env=dict(os.environ,FLIP_AUDIO_ACTION=pose,FLIP_AUDIO_SAMPLE=str(raw),
            LD_PRELOAD='libpropshim.so:/apex/com.android.vndk.current/lib/libutils.so:'+str(lib),
            LD_LIBRARY_PATH='/vendor/lib:/apex/com.android.vndk.current/lib:/system/lib')
        require_audible()
        result=subprocess.run(['/usr/local/sbin/android-shim','--log-exec','/vendor/bin/wmt_loader'],
            env=env,capture_output=True,timeout=12)
        if result.returncode or not raw.is_file():
            raise SystemExit('Stock speaker probe failed, status '+str(result.returncode))
        data=raw.read_bytes()
        if len(data)<24000 or len(data)%2:
            raise SystemExit('Insufficient PCM')
        wav=work/(pose+'.wav')
        with wave.open(str(wav),'wb') as stream:
            stream.setparams((1,2,48000,0,'NONE','not compressed'))
            stream.writeframes(data)
        measured=module.measure(str(wav),1000)
        if not measured:
            raise SystemExit('Unusable PCM')
        levels.append((*measured,len(data)//2))
    room,heard=levels
    ratio=heard[0]/max(heard[1],1e-8)
    boost=heard[0]/max(room[0],1e-8)
    clean_room=room[0]<.002 or room[0]/max(room[1],1e-8)<8
    present=clean_room and heard[0]>=.002 and ratio>=8 and boost>=4
    print(json.dumps({'speaker_heard':present,'clean_room':clean_room,'tone_hz':1000,
        'frames':heard[2],'room_level':round(room[0],6),'tone_level':round(heard[0],6),
        'neighbor_ratio':round(ratio,2),'room_gain':round(boost,2),'stock_output_device':2,
        'stock_input_device':'built-in microphone','tone_peak_pcm16':1500}))
    raise SystemExit(0 if present else 1)
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("probe", type=Path)
    args = parser.parse_args()
    probe = base64.b64encode(args.probe.read_bytes()).decode()
    analyser = base64.b64encode((TOOLS / "acceptance/regress/tone_level.py").read_bytes()).decode()
    return subprocess.run(
        [str(TOOLS / "flip"), "ssh", "python3 -"],
        input=f"probe={probe!r}\nanalyser={analyser!r}\n" + REMOTE,
        text=True, timeout=32,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
