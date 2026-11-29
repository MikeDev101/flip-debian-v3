#!/usr/bin/env python3
"""Measure keypad injection to the first framebuffer change on the handset.

Alternates Up and Down in Settings and returns Home. This measures the
framebuffer update rather than the panel's scan-out or animation completion.
"""
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
from statistics import median

NAVIGATION = Path(__file__).with_name("check-ui-navigation.py")
spec = importlib.util.spec_from_file_location("navigation", NAVIGATION)
nav = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nav)

MEASURE = r"""
import fcntl,json,mmap,subprocess

info = subprocess.check_output(['/usr/local/bin/fbkeys','info','/dev/fb0'],text=True,timeout=2)
fb = dict(word.split('=',1) for word in info.split())
stride, rows = int(fb['line']), int(fb['yvirt'])
if not 960 <= stride <= 4096 or not 320 <= rows <= 1280:
    raise SystemExit('Unexpected framebuffer stride or height')
var = bytearray(160)  # Linux fb_var_screeninfo consists of 40 32-bit words.
geometry = struct.Struct('=7I')

def sample():
    fcntl.ioctl(fb_fd,0x4600,var,True)  # FBIOGET_VSCREENINFO
    width,height,virtual_width,virtual_height,x,y,bpp = geometry.unpack_from(var)
    if (width,height,bpp) != (240,320,32) or (x+width)*4 > stride or y+height > rows:
        raise SystemExit('Unexpected framebuffer geometry')
    # Sample the side of the first two settings rows. Exclude clocks,
    # status indicators, scrollbars and the text and icon columns.
    return b''.join(buffer[(y+i)*stride+(x+212)*4:(y+i)*stride+(x+220)*4]
                    for i in range(53,134,4))

def key(code):
    start = time.monotonic_ns()
    send(key_fd,code,1)
    send(key_fd,code,0)
    return start

guard()
fb_fd = os.open('/dev/fb0',os.O_RDONLY | os.O_CLOEXEC)
key_fd = os.open('/dev/input/event2',os.O_WRONLY | os.O_CLOEXEC)
with mmap.mmap(fb_fd,stride*rows,access=mmap.ACCESS_READ) as buffer:
    first = sample()
    key(down); time.sleep(.25)
    second = sample()
    if first == second:
        raise SystemExit('Reference cursor move did not change the framebuffer')
    key(up); time.sleep(.25)
    if sample() != first:
        raise SystemExit('Reference cursor move did not return to its first row')
    times = []
    for code,previous,target in ((down,first,second),(up,second,first))*12:
        guard()
        if sample() != previous:
            raise SystemExit('The screen changed before the probe key')
        start = key(code)
        while sample() == previous:
            if time.monotonic_ns()-start > 300_000_000:
                raise SystemExit('A probe key produced no visible framebuffer change')
            time.sleep(.001)
        times.append((time.monotonic_ns()-start)/1_000_000)
        time.sleep(.20)
        if sample() != target:
            raise SystemExit('A probe key did not settle on the expected row')
print(json.dumps(times))
"""


def main():
    before = nav.radio.snapshot()
    if not before or not all(before[k] for k in ("gui", "quiet", "calls_idle", "screen", "registered", "ims")):
        raise RuntimeError("The handset must be idle, quiet, registered and awake")
    boot = before["boot_id"]
    try:
        nav.taps(boot, nav.END, *nav.SETTINGS)
        # The existing input helper handles the same boot, active-call and
        # screen guards. No packet or graphic content is returned to the host.
        prefix = f"boot_id={boot!r}\nsteps=[]\nup={nav.UP}\ndown={nav.DOWN}\n"
        result = nav.radio.remote(prefix + nav.INPUT + MEASURE, timeout=20)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "The latency probe failed")
        values = sorted(json.loads(result.stdout))
        if len(values) != 24 or not all(math.isfinite(value) and value>=0 for value in values):
            raise RuntimeError("The latency probe returned incomplete samples")
    finally:
        nav.taps(boot, nav.END)
    after = nav.radio.snapshot()
    if not after or after["radio"] != before["radio"] or after["boot_id"] != boot:
        raise RuntimeError("The handset or radio restarted during the probe")
    print(json.dumps({"scope": "evdev injection to first framebuffer change",
                      "samples": len(values), "p50_ms": round(median(values), 2),
                      "p95_ms": round(values[math.ceil(.95*len(values))-1], 2),
                      "max_ms": round(values[-1], 2), "samples_ms": [round(value, 2) for value in values],
                      "each_at_most_50_ms": values[-1]<=50, "same_boot_and_radio": True}))
    return 0 if values[-1]<=50 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Key latency check failed: {error}", file=sys.stderr)
        sys.exit(1)
