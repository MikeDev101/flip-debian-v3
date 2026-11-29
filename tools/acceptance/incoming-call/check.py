#!/usr/bin/env python3
"""An incoming far-end call watched from the phone's side, for the acceptances a short ring cannot prove by itself
(found 2026-11-20: unrouted far-end calls also ended after 2-6 s, so "rang briefly, logged Missed" proved nothing).

    check.py [--ring S] [--hold S] [--watch S] [--out DIR]

The Google Voice far end (tools/telephony/far-end/voice.py) calls the handset. Meanwhile the phone records, every
0.1 s: whether the ring hook marked the call as routed to voicemail (/run/flip-call-routed), the radio's call
records (+FLIPCALL), and every 0.5 s a frame of the main display. Prints one JSON object: when the call rang and went
idle on the phone, whether the routing mark appeared, what the far end saw, and the frames taken while it rang (PNG,
in --out, private: they can show the caller). Run it only when the phone may ring (or with the ringtone off).
Reads nothing it does not need, changes nothing on the phone except its own files in /run/flip-acceptance-call."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[3]
WATCHER = r'''
d=/run/flip-acceptance-call; rm -rf $d; mkdir -p $d; end=$(( $(date +%s) + {watch} )); n=0; echo "$(date +%s) start"
while [ $(date +%s) -lt $end ]; do
  t=$(date +%s.%N | cut -c1-14)
  [ -d /run/flip-call-routed ] && [ -n "$(ls /run/flip-call-routed 2>/dev/null)" ] && echo "$t routed"
  n=$((n+1)); [ $((n % 5)) -eq 0 ] && cat /dev/fb0 > $d/$t.fb
  sleep 0.1
done
grep -a "FLIPCALL" /run/flip-modem.events | tail -n 8 | sed -E 's/"[^"]*"/"-"/'
'''


def flip(*args, **kw):
    return subprocess.run([str(ROOT / "tools/flip"), *args], **kw)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--ring", type=float, default=25); p.add_argument("--hold", type=float, default=3)
    p.add_argument("--watch", type=int, default=45); p.add_argument("--out", default=None)
    a = p.parse_args()
    out = Path(a.out or tempfile.mkdtemp(prefix="incoming-call-")); out.mkdir(parents=True, exist_ok=True)
    watcher = subprocess.Popen([str(ROOT / "tools/flip"), "ssh", WATCHER.format(watch=a.watch)],
                               stdout=subprocess.PIPE, text=True)
    time.sleep(2)
    far = subprocess.run([sys.executable, str(ROOT / "tools/telephony/far-end/voice.py"), "call", "--ring", str(a.ring),
                          "--hold", str(a.hold)], capture_output=True, text=True, timeout=a.ring + a.hold + 90)
    lines = watcher.communicate(timeout=a.watch + 60)[0].splitlines()
    routed = [float(l.split()[0]) for l in lines if l.endswith(" routed")]
    start = next(float(l.split()[0]) for l in lines if l.endswith(" start"))
    calls = [l for l in lines if "+FLIPCALL" in l and float(l.split()[0]) >= start]   # this call's records only
    ring = next((float(l.split()[0]) for l in calls if re.search(r"FLIPCALL: [45],1,", l)), None)
    idle = next((float(l.split()[0]) for l in calls if ring and l.endswith("idle") and float(l.split()[0]) >= ring), None)
    info = flip("ssh", "/usr/local/bin/fbkeys info /dev/fb0", capture_output=True, text=True).stdout.strip()
    names = flip("ssh", "ls /run/flip-acceptance-call", capture_output=True, text=True).stdout.split()
    frames = []
    for name in names:
        at = float(name[:-3])
        if ring and at >= ring - 1 and (idle is None or at <= idle + 1):
            raw = out / name
            raw.write_bytes(flip("ssh", f"cat /run/flip-acceptance-call/{name}", capture_output=True).stdout)
            png = raw.with_suffix(".png")
            subprocess.run([sys.executable, str(ROOT / "tools/fb2png.py"), str(raw), str(png), info], check=True)
            raw.unlink(); frames.append(str(png))
    flip("ssh", "rm -rf /run/flip-acceptance-call")
    try:
        voice = json.loads(far.stdout)
        voice = {"result": voice.get("result"), "events": voice.get("events")}
    except ValueError:
        voice = {"error": (far.stderr or far.stdout).strip()[-200:]}
    print(json.dumps({"rang_on_phone": ring is not None, "ring_seconds": round(idle - ring, 1) if ring and idle else None,
                      "routed_mark_seen": bool(routed), "far_end": voice, "frames_while_ringing": frames}, indent=1))


if __name__ == "__main__":
    main()
