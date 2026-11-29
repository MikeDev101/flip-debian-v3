#!/usr/bin/python3 -B
"""CPU the stock radio daemons use while the phone sits still, measured on the phone.

    tools/acceptance/property-cost/measure.py [SECONDS]        (default 60; the phone connected over USB)

Prints, for every process that has the property shim loaded, the CPU it used over the interval as a share of one
core, and the total. The stock AT multiplexer and the RIL ask for system properties hundreds of times a second;
before the shim kept its two files in memory that alone cost a quarter of a core in the multiplexer.
Leave the phone alone while it runs (screen as it is, no keys). Exit 1 when the total is over LIMIT percent."""
import subprocess
import sys
from pathlib import Path

FLIP = Path(__file__).resolve().parents[2] / "flip"
LIMIT = 5.0                                    # percent of one core, all shim users together, phone idle

PHONE = r'''
import os, sys, time
def users():
    found = {}
    for pid in filter(str.isdigit, os.listdir('/proc')):
        try:
            if 'libpropshim.so' not in open(f'/proc/{pid}/maps').read(): continue
            fields = open(f'/proc/{pid}/stat').read().rsplit(')', 1)[1].split()
            found[pid] = (open(f'/proc/{pid}/comm').read().strip(), int(fields[11]) + int(fields[12]))
        except OSError:
            pass
    return found
seconds = int(sys.argv[1]); before = users(); time.sleep(seconds); after = users()
tick = os.sysconf('SC_CLK_TCK')
for pid, (name, ticks) in sorted(after.items(), key=lambda item: -(item[1][1] - before.get(item[0], item[1])[1])):
    if pid in before:
        print(name, f"{(ticks - before[pid][1]) / tick / seconds * 100:.2f}")
'''


def main(argv):
    seconds = int(argv[0]) if argv else 60
    if not 5 <= seconds <= 3600:
        raise SystemExit("between 5 and 3600 seconds")
    result = subprocess.run([str(FLIP), "ssh", f"python3 - {seconds}"], input=PHONE, capture_output=True, text=True,
                            timeout=seconds + 60)
    if result.returncode:
        raise SystemExit("the phone did not answer")
    rows = [line.rsplit(" ", 1) for line in result.stdout.splitlines() if line.strip()]
    total = sum(float(share) for _, share in rows)
    for name, share in rows:
        if float(share) >= 0.05:
            print(f"  {float(share):6.2f} %  {name}")
    print(f"{'PASS' if total <= LIMIT else 'FAIL'}  {total:.2f} % of one core over {seconds} s, {len(rows)} stock processes "
          f"(limit {LIMIT:.0f} %)")
    return 0 if total <= LIMIT else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
