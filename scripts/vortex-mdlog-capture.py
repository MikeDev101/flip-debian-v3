#!/usr/bin/env python3
"""Development: capture the modem's own trace log (DHL) from the phone, for reading why the modem refuses something.

  scripts/vortex-mdlog-capture.py SECONDS OUT.bin

Needs the driver's log channel (scripts/vortex-ccci-module.sh mdlog on, then a reboot): /dev/vortex-ccci-mdlog is the
stock ttyC1. The modem logs only after it is given a filter; stock's engineering filter
(vendor/etc/firmware/em_filter_*.bin, read from the phone's own vendor partition through a running stock IMS program's
root) is a run of ready DHL frames (magic ACDBCFE5, type, 16-bit length, payload, 16-bit check), written here one frame
per write as is. Everything read for SECONDS goes to OUT.bin on the PC; nothing is kept on the phone (/run, removed).
The capture holds the modem's own traces, which can name the network and the SIM: it stays out of Git.
"""
import subprocess
import sys

PHONE = r'''
import glob, os, select, sys, time
seconds = float(sys.argv[1])
pid = os.popen("pgrep -x volte_stack").read().split()
if not pid:
    sys.exit("no stock IMS program running: its root holds the vendor partition")
filters = glob.glob("/proc/%s/root/vendor/etc/firmware/em_filter_*.bin" % pid[0])
if len(filters) != 1:
    sys.exit("stock filter not found: %s" % filters)
data = open(filters[0], "rb").read()
magic = bytes.fromhex("acdbcfe5")
starts = [i for i in range(len(data)) if data.startswith(magic, i)]
frames = [data[a:b] for a, b in zip(starts, starts[1:] + [len(data)])]
for f in frames:
    length = int.from_bytes(f[6:8], "little")
    if length + 16 != len(f):
        sys.exit("filter frame of %d bytes says %d" % (len(f), length))
fd = os.open("/dev/vortex-ccci-mdlog", os.O_RDWR)
out = open("/run/vortex-mdlog.bin", "wb")
for f in frames:
    os.write(fd, f)
end = time.time() + seconds
total = 0
while time.time() < end:
    r, _, _ = select.select([fd], [], [], 1)
    if r:
        chunk = os.read(fd, 65536)
        out.write(chunk)
        total += len(chunk)
out.close()
os.close(fd)
print("filter: %d frames; read %d bytes" % (len(frames), total), file=sys.stderr)
'''


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__.split("\n\n")[1])
    seconds, out = sys.argv[1], sys.argv[2]
    float(seconds)
    try:
        subprocess.run(["adb", "shell", "python3", "-", seconds], input=PHONE.encode(), check=True)
        subprocess.run(["adb", "pull", "/run/vortex-mdlog.bin", out], check=True, stdout=subprocess.DEVNULL)
    finally:
        subprocess.run(["adb", "shell", "rm", "-f", "/run/vortex-mdlog.bin"], check=False)


if __name__ == "__main__":
    main()
