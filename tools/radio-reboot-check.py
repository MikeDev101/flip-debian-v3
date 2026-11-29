#!/usr/bin/env python3
"""Explicit hardware acceptance: clean reboot, Home frame, LTE and IMS recovery.

Runs only when --cycles is supplied. Keeps identifiers/content out of its report.
"""
import argparse
import json
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
REMOTE = r'''
import hashlib,json,os,pathlib,re,socket,time
def read(path):
 try: return pathlib.Path(path).read_text().strip()
 except OSError: return ''
def pids(name):
 return [int(p.name) for p in pathlib.Path('/proc').iterdir()
         if p.name.isdigit() and read(p/'comm')==name]
def config(name): return read('/etc/flip/'+name)
pathlib.Path('/run/flip-quiet-test').touch(mode=0o600)
try: pathlib.Path('/sys/power/wake_lock').write_text('flip-development')
except OSError: pass
status=read('/run/flip-modem.sock.status').split()
ims=False
if len(status)>=5 and status[2] in ('1','5'):
 try:
  with socket.socket(socket.AF_UNIX) as s:
   s.settimeout(1); s.connect('/run/flip-modem.sock')
   s.sendall(b'AT+CIREG?\n'); s.shutdown(socket.SHUT_WR)
   data=b''
   while len(data)<4096:
    block=s.recv(1024)
    if not block: break
    data+=block
   m=re.search(rb'\+CIREG:\s*\d+,\s*(\d+)',data)
   ims=bool(m and m[1]==b'1')
 except OSError: pass
frame=read('/run/flip-ui/home-first-frame').split()
ui=pids('flip-ui')
props=read('/run/android-props')
nvram=re.findall(r'^vendor.service.nvram_init=(.*)$',props,re.M)
shutdown=read('/var/log/flip-radio-shutdown.log')
results=re.search(r'dereg=(\d+) radio=(\d+) modem=(\d+)',shutdown)
wifi=read('/sys/class/net/wlan0/address')
baseline=json.loads(read('/var/lib/flip/boot-check-address.json') or '{}')
battery=json.loads(read('/run/flip-battery-guard.status') or '{}')
print(json.dumps(dict(boot_id=read('/proc/sys/kernel/random/boot_id'),
 uptime=float(read('/proc/uptime').split()[0]),
 root=read('/run/flip-root').strip(),
 home_ms=int(frame[1]) if len(frame)==2 and int(frame[0]) in ui else None,
 gui=bool(ui),radio=bool(pids('flip-rild')),ims=ims,
 audio_running=bool(pids('flip-audiod')),
 battery_guard=bool(pids('flip-batt-guard')) and bool(battery.get('valid')) and not battery.get('shutdown_requested',True),
 thermal_peer=bool(pids('thermalloadalgo')),
 thermal_policy=pathlib.Path('/run/flip-thermal-policy.ready').exists(),
 registered=len(status)>=5 and status[2] in ('1','5'),
 quiet=all(config(k)=='0' for k in ('call_sound','call_vibration','message_vibration')),
 screen=int(read('/sys/class/leds/lcd-backlight/brightness') or 0),
 nvram_ready=bool(nvram and nvram[-1]=='Ready'),
 shutdown_complete='radio shutdown complete' in shutdown,
 shutdown_results=list(map(int,results.groups())) if results else None,
 wifi_stable=bool(wifi and hashlib.sha256(wifi.encode()).hexdigest()==baseline.get('wifi')),
 calls_idle='+FLIPCALL: idle' in read('/run/flip-modem.sock.calls'))))
'''


def snapshot():
    # tools/flip supplies USB-only SSH options and the existing key setup.
    try:
        result = subprocess.run([str(ROOT/'tools/flip'), 'ssh', 'python3 -'],
                                input=REMOTE, text=True, capture_output=True, timeout=8)
    except subprocess.TimeoutExpired:
        return None
    if result.returncode:
        return None
    try:
        return json.loads(result.stdout)
    except ValueError:
        return None


# What every snapshot set for the test (quiet audio: media on the earpiece; a wake lock), undone after the last cycle:
# left behind, the audio service kept media on the earpiece and the wake lock blocked suspend (found 2026-11-23).
CLEANUP = ("rm -f /run/flip-quiet-test; echo flip-development > /sys/power/wake_unlock 2>/dev/null; "
           "flip-audio-native route speaker >/dev/null 2>&1; true")


def cleanup():
    subprocess.run([str(ROOT/'tools/flip'), 'ssh', CLEANUP], capture_output=True, timeout=30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cycles', required=True, type=int, choices=range(1,11))
    parser.add_argument('--output', type=Path, default=ROOT/'build/logs/acceptance/radio-reboots.json')
    parser.add_argument('--timeout', type=int, default=180)
    args = parser.parse_args()
    if not 30 <= args.timeout <= 300: parser.error('timeout must be30–300 seconds')
    before = snapshot()
    if not before or not before['calls_idle'] or not before['ims']:
        raise SystemExit('Phone must be reachable, idle and IMS-registered')
    rows = []
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for cycle in range(1,args.cycles+1):
        if not before['calls_idle']: raise SystemExit('Call active; stopping reboot checks')
        reboot = subprocess.run([str(ROOT/'tools/flip'), 'reboot'], capture_output=True, timeout=12)
        if reboot.returncode: raise SystemExit('Could not request reboot')
        start = time.monotonic(); after = None
        while time.monotonic()-start < args.timeout:
            current = snapshot()
            if current and current['boot_id'] != before['boot_id']:
                after = current
                if current['gui'] and current['ims'] and current['registered']: break
            time.sleep(1)
        errors = []; warnings = []
        if not after: errors.append('No new boot observed')
        else:
            for name in ('gui','radio','registered','ims','quiet','nvram_ready','shutdown_complete',
                         'battery_guard','thermal_peer','thermal_policy'):
                if not after[name]: errors.append(name)
            if after['home_ms'] is None or after['home_ms'] > 25000: errors.append('Home deadline')
            if after['uptime'] > 45: errors.append('Observed IMS deadline')
            # a silent fallback to the golden root would pass every other check (power-lifecycle README)
            if after.get('root') != 'main': errors.append('Root %r, not main' % after.get('root'))
            if after['screen'] <= 0: errors.append('Screen off')
            stages = after['shutdown_results']
            if not stages or stages[1:] != [0,0]: errors.append('Radio/modem shutdown stages')
            if stages and stages[0]: warnings.append('IMS completion event unconfirmed; bounded fallback used')
            if not after['wifi_stable']: warnings.append('Wi-Fi address changes across boots')
            # Commit this live boot even if a performance gate failed; it is
            # still usable and must not roll back to an older root on reboot.
            subprocess.run([str(ROOT/'tools/flip'),'ssh','/usr/local/sbin/flip-commit'], stdout=subprocess.DEVNULL, timeout=15, check=True)
        row = dict(cycle=cycle,elapsed=round(time.monotonic()-start,2),state=after,errors=errors,warnings=warnings)
        rows.append(row)
        args.output.write_text(json.dumps(rows,indent=2)+'\n')
        print(json.dumps(row),flush=True)
        if errors: return 1
        before=after
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    finally:
        cleanup()
