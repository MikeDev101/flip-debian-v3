#!/usr/bin/env python3
"""Explicit modem fault acceptance; reports numeric state without identifiers.

Faults: reset (CCCI modem reset), assert (CCCI forced modem exception, the stock muxreport case 1), mux (gsm0710muxd
killed), ril (the RIL killed), hang (the RIL stopped with SIGSTOP for --hold seconds, then continued).
Stock has no recovery for a hung RIL: RIL.java releases its wake lock after DEFAULT_WAKE_LOCK_TIMEOUT_MS (60 s) and
RadioBugDetector only files an anomaly after 10 such timeouts (radio_bug_wakelock_timeout_count_threshold); nothing
restarts rild. So "hang" passes when, during the hold, the GUI stays up and no wake lock but the test's own is held
past 60 s, and after it the radio is ready again (the same RIL or a new one, recorded) without a phone reboot. The
stop and the continue are one phone-side process with its own timer: a host that dies cannot leave the RIL stopped."""
import argparse
import json
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]

def record_controlled_completion(state):
    if state["recovery"] != "ready":
        return
    script = r'''
import os,tempfile
from pathlib import Path
def read(path):return Path(path).read_text().strip()
assert read('/proc/sys/kernel/random/boot_id')==boot
assert read('/run/flip-modem.sock.status').split()[0]==str(pid)
assert read(f'/proc/{pid}/comm')=='flip-rild'
start=read(f'/proc/{pid}/stat').rsplit(') ',1)[1].split()[19]
assert start.isdecimal()
target=Path('/run/flip-controlled-radio-recovery')
fd,temp=tempfile.mkstemp(prefix='.flip-controlled-radio-recovery.',dir=target.parent)
try:
 with os.fdopen(fd,'w') as out: out.write(f'{boot} {pid} {start}\n')
 os.replace(temp,target)
finally:
 Path(temp).unlink(missing_ok=True)
'''
    prefix = f"boot={state['boot_id']!r}\npid={int(state['radio'])}\n"
    subprocess.run([str(ROOT/'tools/flip'),'ssh','python3 -'],input=prefix+script,
                   text=True,check=True,capture_output=True,timeout=10)


REMOTE = r'''
import json,os,pathlib,re,socket
def read(path):
 try:return pathlib.Path(path).read_text().strip()
 except OSError:return ''
def pids(comm):
 return [int(p.name) for p in pathlib.Path('/proc').iterdir() if p.name.isdigit() and read(p/'comm')==comm]
def first(comm):
 found=pids(comm);return found[0] if len(found)==1 else None
pathlib.Path('/run/flip-heartbeat').touch()
state=read('/run/flip-modem.sock.status').split()
pid=int(state[0]) if len(state)>=5 and read('/proc/'+state[0]+'/comm')=='flip-rild' else None
kernel=re.match(r'md1:(\d+)',read('/sys/kernel/ccci/boot'))
md=int(kernel[1]) if kernel else None
registered=bool(pid and md==4 and state[2] in ('1','5'))
ims=False
def at(command):
 try:
  with socket.socket(socket.AF_UNIX) as s:
   s.settimeout(1);s.connect('/run/flip-modem.sock');s.sendall(command.encode()+b'\n');s.shutdown(socket.SHUT_WR)
   data=b''
   while len(data)<4096:
    b=s.recv(1024)
    if not b:break
    data+=b
   return data
 except OSError:return b''
props=dict(line.split('=',1) for line in read('/run/android-props').splitlines() if '=' in line)
ecc_count=0;alerts_ready=False
if registered:
 m=re.search(rb'\+CIREG:\s*\d+,\s*(\d+)',at('AT+CIREG?'));ims=bool(m and m[1]==b'1')
 m=re.search(rb'"radio_count":\s*(\d+)',at('AT+FLIPECC=911'));ecc_count=int(m[1]) if m else 0
 try:
  line=at('AT+FLIPCBSTATE').decode().splitlines()[0]
  cb=json.loads(line[line.index('{'):]);alerts_ready=cb.get('generation',0)>0 and cb.get('generation')==cb.get('applied')
 except (ValueError,IndexError,UnicodeError):pass
battery=json.loads(read('/run/flip-battery-guard.status') or '{}')
restore=read('/run/flip-radio-restore').split()
print(json.dumps(dict(boot_id=read('/proc/sys/kernel/random/boot_id'),uptime=float(read('/proc/uptime').split()[0]),
 md=md,radio=pid,radio_state=(read('/proc/%d/stat'%pid).rsplit(') ',1)[-1][:1] if pid else ''),mux=first('gsm0710muxd'),fsd=first('ccci_fsd'),owner=first('android-shim'),
 sim=int(state[1]) if len(state)>=5 else None,registration=int(state[2]) if len(state)>=5 else None,
 registered=registered,ims=ims,gui=bool(first('flip-ui')),
 sms_ready=props.get('vendor.sms.md.ready')=='1',ecc_count=ecc_count,alerts_ready=alerts_ready,
 recovery=props.get('flip.radio.recovery',''),
 restore_done=bool(pid and restore[:2]==[str(pid),'ok']),
 calls_idle='+FLIPCALL: idle' in read('/run/flip-modem.sock.calls'),
 quiet=all(read('/etc/flip/'+key)=='0' for key in ('call_sound','call_vibration','message_vibration')),
 screen=int(read('/sys/class/leds/lcd-backlight/brightness') or 0),
 battery_guard=bool(first('flip-batt-guard')) and bool(battery.get('valid')) and not battery.get('shutdown_requested',True),
 thermal_peer=bool(first('thermalloadalgo')),thermal_policy=pathlib.Path('/run/flip-thermal-policy.ready').exists())))
'''


def remote(script, timeout=6):
    return subprocess.run([str(ROOT/'tools/flip'), 'ssh', 'python3 -'], input=script,
                          text=True, capture_output=True, timeout=timeout)


def snapshot():
    try:
        result = remote(REMOTE)
        return json.loads(result.stdout) if result.returncode == 0 else None
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return None


def save_report(path, rows):
    staged=path.with_name(path.name+'.tmp')
    staged.write_text(json.dumps(rows,indent=2)+'\n')
    staged.replace(path)


def readiness_errors(state, before=None):
    errors=[key for key in ('registered','ims','sms_ready','alerts_ready') if not state.get(key)]
    if state.get('ecc_count',0)<(before.get('ecc_count',1) if before else 1):
        errors.append('Emergency list incomplete')
    return errors


def fault(kind, before, hold=0):
    common = """
from pathlib import Path
import os,signal,subprocess
assert '+FLIPCALL: idle' in Path('/run/flip-modem.sock.calls').read_text()
assert not Path('/run/flip-radio-shutdown').exists()
assert all(Path('/etc/flip/'+k).read_text().strip()=='0' for k in ('call_sound','call_vibration','message_vibration'))
"""
    if kind in ('reset', 'assert'):
        common += f"subprocess.run(['/usr/local/sbin/ccci-reset',{kind!r}],check=True,timeout=5)\n"
    elif kind == 'hang':
        pid = int(before['radio'])
        common += (f"assert Path('/proc/{pid}/comm').read_text().strip()=='flip-rild'\n"
                   f"subprocess.Popen(['setsid','sh','-c','kill -STOP {pid}; sleep {int(hold)}; kill -CONT {pid}'],"
                   "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)\n")
    else:
        pid = before['mux' if kind == 'mux' else 'radio']
        comm = 'gsm0710muxd' if kind == 'mux' else 'flip-rild'
        common += f"assert Path('/proc/{int(pid)}/comm').read_text().strip()=={comm!r}\nos.kill({int(pid)},signal.SIGKILL)\n"
    return remote(common, timeout=8).returncode == 0


HELD = r'''
import json,pathlib
def read(path):
 try:return pathlib.Path(path).read_text()
 except OSError:return ''
gui=[p.name for p in pathlib.Path('/proc').iterdir() if p.name.isdigit() and read(p/'comm').strip()=='flip-ui']
locks=[n for n in read('/sys/power/wake_lock').split() if n!='flip-development']
print(json.dumps(dict(uptime=float(read('/proc/uptime').split()[0]),gui=len(gui)==1,locks=locks)))
'''


def held_now():
    try:
        result=remote(HELD)
        return json.loads(result.stdout) if result.returncode==0 else None
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return None


def hang_observations(hold, every=5):
    """While the RIL is stopped: the GUI, and the wake locks held (the test's own excluded), every EVERY seconds."""
    seen=[]; start=time.monotonic()
    while time.monotonic()-start < hold:
        row=held_now()
        seen.append(dict(at=round(time.monotonic()-start,1),**(row or dict(unreachable=True))))
        time.sleep(every)
    return seen


def hang_errors(seen, baseline=()):
    """A GUI gone or a phone unreachable during the hold, or a wake lock still held 60 s into it (stock releases) that
    was not already held before the RIL was stopped (BASELINE: e.g. the GUI's own lock while the screen is on)."""
    errors=[]
    if any(row.get('unreachable') for row in seen):errors.append('Phone unreachable while the RIL was stopped')
    if any(not row.get('gui',True) for row in seen):errors.append('GUI gone while the RIL was stopped')
    late=sorted({lock for row in seen if row['at']>=60+5 for lock in row.get('locks',[])}-set(baseline))
    if late:errors.append('Wake lock held past 60 s of a hung RIL: '+','.join(late))
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fault', choices=('reset','assert','mux','ril','hang'), required=True)
    parser.add_argument('--hold', type=int, default=90, help='hang: seconds the RIL stays stopped (60-300)')
    parser.add_argument('--cycles', type=int, choices=range(1,6), required=True)
    parser.add_argument('--timeout', type=int, default=120)
    parser.add_argument('--output', type=Path, required=True)
    # The radio's supervisor (android-init-services.h) caps a crash loop: 3 resets without 5 healthy minutes in between
    # and it restarts the RIL alone ("degraded") until the RIL has been healthy 5 minutes. Faults that should each
    # take the full recovery path are spaced past that window (found on the phone 2026-11-23: cycle 5 "degraded").
    parser.add_argument('--gap', type=int, default=0, help='seconds between cycles (310 stays below the crash cap)')
    args = parser.parse_args()
    if not 30 <= args.timeout <= 180:
        parser.error('timeout must be30–180 seconds')
    if not 60 <= args.hold <= 300:
        parser.error('hold must be 60-300 seconds')
    prepare()                                    # undone by cleanup, whatever happens next
    before = snapshot()
    if not before or readiness_errors(before) or not all(before[k] for k in ('calls_idle','quiet','battery_guard','thermal_peer','thermal_policy')):
        raise SystemExit('Phone must be idle, quiet, registered and protected')
    results = []
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for cycle in range(1,args.cycles+1):
        start_locks=held_now() if args.fault=='hang' else {}
        if start_locks is None:
            raise SystemExit('Wake locks could not be read before the hang')
        baseline=start_locks.get('locks',[])
        if not fault(args.fault,before,args.hold):
            raise SystemExit('Fault was not submitted')
        start=time.monotonic(); after=None; changes=[]; previous=None; held=[]
        if args.fault=='hang':
            held=hang_observations(args.hold)
        while time.monotonic()-start < args.timeout+(args.hold if args.fault=='hang' else 0):
            current=snapshot()
            if current:
                after=current
                values=tuple(current.get(k) for k in ('md','radio','mux','fsd','sim','registration','registered','ims','restore_done','sms_ready','ecc_count','alerts_ready','recovery'))
                if values!=previous:
                    changes.append(dict(at=round(time.monotonic()-start,2),state=current));previous=values
                    save_report(args.output,results+[dict(fault=args.fault,cycle=cycle,completed=False,
                                before=before,state=current,transitions=changes,errors=['In progress'])])
                if current['boot_id']!=before['boot_id']:
                    break
                # A new backend generation and live IMS query are required;
                # an old status snapshot cannot pass a recovery test.
                if current['radio'] and current['radio']!=before['radio'] and not readiness_errors(current,before) and current['restore_done']:
                    break
                if args.fault=='hang' and current['radio'] and current.get('radio_state')!='T' and not readiness_errors(current,before):
                    break
            time.sleep(1)
        errors=[]
        if not after:errors.append('Phone not reachable')
        else:
            errors.extend(readiness_errors(after,before))
            if after['boot_id']!=before['boot_id']:errors.append('Phone rebooted during modem-only fault')
            if args.fault!='hang' and (after['radio']==before['radio'] or not after['radio']):
                errors.append('No new frontend generation')
            errors.extend(hang_errors(held,baseline))
            if after.get('radio_state')=='T':errors.append('RIL still stopped')
            if args.fault=='reset' and after['fsd']==before['fsd']:errors.append('Filesystem helper was not replaced')
            for key in ('registered','ims','restore_done','calls_idle','quiet','gui','battery_guard','thermal_peer','thermal_policy'):
                if not after[key]:errors.append(key)
            if not after['mux'] or not after['fsd']:errors.append('Missing modem helper')
            if after['screen']<=0:errors.append('Screen off')
        row=dict(fault=args.fault,cycle=cycle,completed=True,elapsed=round(time.monotonic()-start,2),
                 same_radio=bool(after and after['radio']==before['radio']),hold=held,locks_before=baseline,
                 before=before,state=after,transitions=changes,errors=errors)
        results.append(row)
        save_report(args.output,results)
        print(json.dumps({k:v for k,v in row.items() if k!='transitions'}),flush=True)
        if errors:return 1
        record_controlled_completion(after)
        before=after
        if cycle<args.cycles and args.gap>0:
            time.sleep(args.gap); before=snapshot() or before
    return 0


# The test's own state, set by main only (a snapshot only reads: other tools take snapshots too, and one that set this
# left it behind, 2026-11-28: call_faults left the loudspeaker refused for the next journey): quiet audio and a wake
# lock, undone at the end by cleanup. Left behind, the audio service kept media on the earpiece until the next boot.
def prepare():
    subprocess.run([str(Path(__file__).resolve().parent/'flip'), 'ssh',
                    ': > /run/flip-quiet-test; chmod 600 /run/flip-quiet-test; '
                    'echo flip-development > /sys/power/wake_lock 2>/dev/null; true'],
                   capture_output=True, timeout=30, check=True)


def cleanup():
    subprocess.run([str(Path(__file__).resolve().parent/'flip'), 'ssh',
                    'rm -f /run/flip-quiet-test; echo flip-development > /sys/power/wake_unlock 2>/dev/null; '
                    'flip-audio-native route speaker >/dev/null 2>&1; true'],
                   capture_output=True, timeout=30)


if __name__=='__main__':
    try:
        raise SystemExit(main())
    finally:
        cleanup()
