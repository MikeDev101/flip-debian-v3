#!/usr/bin/env python3
"""Send one SMS to the SIM's own number and verify the real heads-up.

Requires an idle connected handset on Home, with message previews enabled.
This uses one real text message and keeps the two test entries in Messages.
The subscriber number and screenshot content are never emitted.
"""
import argparse
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

from PIL import Image

TOOLS = Path(__file__).resolve().parents[1]
FLIP = TOOLS / "flip"
RADIO = r"""
import csv,json,re,sqlite3,subprocess,time
from pathlib import Path

def send(command):
    return subprocess.run(['/usr/local/sbin/flip-modemd','-c-'],input=command+'\n',
        capture_output=True,text=True,timeout=5)
if Path('/run/flip-modem.sock.calls').read_text().splitlines()[1:]!=['+FLIPCALL: idle']:
    raise SystemExit('The handset is on a call')
if not all(Path('/etc/flip',name).read_text().strip()=='0' for name in ('message_vibration','call_sound','call_vibration')):
    raise SystemExit('The handset is not quiet')
if int(Path('/sys/class/leds/lcd-backlight/brightness').read_text()) <= 0:
    raise SystemExit('The inner display is off')
config=Path('/etc/flip/message_preview')
if config.exists() and config.read_text().strip()=='0':
    raise SystemExit('Message previews are disabled')
own=send('AT+CNUM')
numbers=set()
if own.returncode==0 and own.stdout.endswith('OK\n'):
    for line in own.stdout.splitlines():
        if line.startswith('+CNUM:'):
            row=next(csv.reader([line.partition(':')[2].strip()],skipinitialspace=True))
            if len(row)>2 and re.fullmatch(r'\+?[0-9]{10,15}',row[1]):
                numbers.add(row[1])
if len(numbers)!=1:
    raise SystemExit('The SIM did not report exactly one valid subscriber number')
try:
    result=subprocess.run(['/usr/local/sbin/flip-sms','send',numbers.pop(),probe],
        capture_output=True,text=True,timeout=75)
except subprocess.TimeoutExpired:
    raise SystemExit('SMS submission did not confirm') from None
if result.returncode or not re.search(r'^\+CMGS: [0-9]+$', result.stdout,re.M) or not result.stdout.endswith('OK\n'):
    raise SystemExit('SMS submission did not confirm')
deadline=time.monotonic()+delivery_wait
with sqlite3.connect('file:/var/lib/flip/messages.sqlite?mode=ro',uri=True,timeout=2) as db:
    while time.monotonic()<deadline:
        rows=db.execute("SELECT direction FROM messages WHERE body=? AND kind='sms'",(probe,)).fetchall()
        directions={row[0] for row in rows}
        if directions=={'incoming','outgoing'}:
            print(json.dumps({'sim_number_source':'CNUM','sent_once':True,'incoming_stored':True}))
            break
        time.sleep(.2)
    else:
        print(json.dumps({'sim_number_source':'CNUM','sent_once':True,'incoming_stored':False}))
"""


def flip(*args, text=False, **kwargs):
    return subprocess.run([str(FLIP),*args],capture_output=True,text=text,**kwargs)


def peek(work, token):
    snapshot=flip("ssh","/usr/local/bin/fbkeys info /dev/fb0 && cat /dev/fb0",check=True,timeout=5)
    info,_,pixels=snapshot.stdout.partition(b"\n")
    raw=work/"raw"
    raw.write_bytes(pixels)
    frame=work/"main.png"
    subprocess.run([sys.executable,str(TOOLS/"fb2png.py"),str(raw),str(frame),info.decode("ascii")],
                   stdout=subprocess.DEVNULL,check=True,timeout=6)
    photo=Image.open(frame).convert("L").crop((0,18,240,106))
    photo.resize((960,352)).save(work/"notice.png")
    result=subprocess.run(["tesseract",str(work/"notice.png"),"stdout","--psm","6"],
                          text=True,capture_output=True,check=True,timeout=5)
    stripped="".join(ch for ch in result.stdout.upper() if ch.isalnum())
    return ("FLIPTEST"+token) in stripped


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wait",type=int,default=180,metavar="SECONDS",help="Time to watch for delivery (default: 180)")
    args=parser.parse_args()
    if not 1<=args.wait<=600:
        parser.error("--wait must be between 1 and 600 seconds")
    if not shutil.which("tesseract"):
        raise RuntimeError("Tesseract is required before sending the test message")
    # Avoid lookalike characters in the short test text. Never reuse one test's
    # body when judging whether a later one was newly delivered.
    token="".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(7))
    result=flip("ssh","python3 -",input=f"probe={'Flip test '+token!r}\ndelivery_wait={args.wait}\n"+RADIO,
                text=True,timeout=args.wait+90)
    if result.returncode:
        known={"The handset is on a call","The handset is not quiet","The inner display is off","Message previews are disabled",
               "The SIM did not report exactly one valid subscriber number","SMS submission did not confirm"}
        summary=result.stderr.strip()
        raise RuntimeError(summary if summary in known else "The handset could not complete the SMS check")
    report=json.loads(result.stdout)
    report["heads_up_visible"]=False
    if not report["incoming_stored"]:
        print(json.dumps(report))
        return 1
    with tempfile.TemporaryDirectory(prefix="flip-sms-preview-") as directory:
        work=Path(directory)
        for _ in range(4):
            if peek(work,token):
                report["heads_up_visible"]=True
                break
            time.sleep(.35)
    print(json.dumps(report))
    return 0 if report["heads_up_visible"] else 1


if __name__=="__main__":
    try:
        sys.exit(main())
    except (RuntimeError,ValueError,OSError,subprocess.SubprocessError) as error:
        print(f"SMS journey failed: {error}",file=sys.stderr)
        sys.exit(1)
