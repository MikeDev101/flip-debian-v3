#!/usr/bin/env python3
"""Bounded Vortex module-only CONSYS tests (Wi-Fi, Bluetooth); never writes MPU permissions.

VORTEX_ARTIFACTS: the build directory of the kernel on the phone (default artifacts/vortex-v3).
Modules go to /run on the phone: they are gone after a reboot.
  bt-supply  Wi-Fi joined: 10 x Bluetooth on/off through /dev/stpbt, then Wi-Fi off/on under Bluetooth, then both off.
             Checks the shared VCN33 supply (use counts, PMIC output status) and the Wi-Fi ping at every step.
  restart    Wi-Fi joined: 10 x Wi-Fi off/on with Bluetooth on, 8 x with Bluetooth off; every start must work at the
             first try and join again.
  bt-hci     Wi-Fi joined: BlueZ on vortex_btstp: power on, info, BR/EDR and LE scan, 5 x power off/on, unload.
             Needs a discoverable BR/EDR and an advertising LE device nearby.
  soak       Wi-Fi joined: checksummed transfers and ping for --minutes while Bluetooth scans (BR/EDR, LE) and is
             powered off and on over and over. Compares ping loss and speed with the same traffic without Bluetooth
             and with Bluetooth on but idle. The limits for the busy part are a floor under what this build reaches
             (18% and 23% of the speed, 2.5% ping loss on 2026-12-16), not a goal.
             Needs this computer on the same network (scripts/vortex-wifi-traffic.py).
"""
import argparse
import contextlib
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
ART = Path(os.environ.get('VORTEX_ARTIFACTS', ROOT / 'artifacts/vortex-v3')).resolve()
PORT = ART / 'wireless/mt6750-connsys'
LAUNCHER = ART / 'wireless/build/mtk_stp_launcher'
REMOTE = '/run/vortex-consys-codex'
ADB = ['adb', '-s', 'VORTEXV3-DIAG']
MODULES = ['btif/mtk_btif_drv.ko', 'conn_soc/mtk_stp_wmt_soc.ko',
           'conn_soc/mtk_wmt_wifi_soc.ko', 'wlan/wlan_gen2.ko']

def shell(command, timeout=15, check=True):
    return subprocess.run(ADB + ['shell', command], text=True, capture_output=True,
                          timeout=timeout, check=check)

NM_CONF = '/run/NetworkManager/conf.d/90-vortex-consys-test.conf'

def network_manager(join):
    """Unless joining is asked for, keep NetworkManager from auto-joining a saved network during a test."""
    shell(f'mkdir -p {Path(NM_CONF).parent}; rm -f {NM_CONF}' if join else
          f'mkdir -p {Path(NM_CONF).parent}; '
          f'printf "[device-vortex-test]\\nmatch-device=interface-name:wlan0\\nmanaged=0\\n" >{NM_CONF}')
    shell('nmcli general reload conf')

def battery():
    value = shell('cat /sys/class/power_supply/battery/capacity').stdout.strip()
    if not value.isdigit() or not 0 <= int(value) <= 100:
        raise RuntimeError('Invalid capacity telemetry; no test authorized')
    print(f'capacity={value}', flush=True)
    if int(value) <= 25:
        print('Mandatory 25% cutoff: CONSYS stopped, no further tests. Recharging needs the vendor '
              'image on boot_a: ask the owner, then run scripts/vortex-flash-boot.sh', flush=True)
        shell('timeout 5 sh -c "echo 0 > /dev/wmtWifi"; sync', check=False)
        raise SystemExit(25)
    if int(value) <= 30:
        print('WARNING: 26–30% battery band; avoid lengthy tests', flush=True)

def stop():
    result = shell('''set -e
if [ -d /sys/module/mtk_wmt_wifi_soc ] && [ -c /dev/wmtWifi ]; then timeout 12 sh -c 'echo 0 > /dev/wmtWifi'; fi
for pid in $(pidof mtk_stp_launcher || :); do
    case "$(readlink /proc/$pid/exe)" in /usr/local/bin/mtk_stp_launcher|/run/vortex-consys-codex/mtk_stp_launcher*) kill -TERM "$pid";; esac
done
sleep 1
for module in wlan_gen2 mtk_wmt_wifi_soc mtk_stp_wmt_soc mtk_btif_drv; do
    if [ -d /sys/module/$module ]; then timeout -k 2 12 rmmod "$module"; fi
done
lsmod
''', timeout=60)
    print(result.stdout, end='')

def push(files):
    shell(f'mkdir -p {REMOTE}')
    for file in files:
        subprocess.run(ADB + ['push', str(file), REMOTE + '/' + Path(file).name],
                       check=True, stdout=subprocess.DEVNULL, timeout=15)

def load(dma=True):
    stop()  # before the push: a replaced launcher's /proc exe path no longer matches
    push([PORT / module for module in MODULES] + [LAUNCHER])
    print(shell(f'''set -e
insmod {REMOTE}/mtk_btif_drv.ko
insmod {REMOTE}/mtk_stp_wmt_soc.ko
if [ ! -e /dev/stpwmt ]; then mknod -m 600 /dev/stpwmt c 190 0; fi
test -c /dev/stpwmt
echo '9 3 0' > /proc/driver/wmt_dbg  # WMT log level INFO: shows the ROM patch download
chmod 700 {REMOTE}/mtk_stp_launcher
nohup {REMOTE}/mtk_stp_launcher -m 3 -p /system/etc/firmware/ >{REMOTE}/launcher.log 2>&1 </dev/null &
echo $! >{REMOTE}/launcher.pid
sleep 2
insmod {REMOTE}/mtk_wmt_wifi_soc.ko
if [ ! -e /dev/wmtWifi ]; then mknod -m 600 /dev/wmtWifi c 155 0; fi
test -c /dev/wmtWifi
insmod {REMOTE}/wlan_gen2.ko dma={int(dma)}
echo '0 0 0' > /proc/driver/wmt_dbg
lsmod
''', timeout=20).stdout, end='')

def wait_for(command, seconds, what):
    end = time.monotonic() + seconds
    while shell(command, check=False).returncode:
        if time.monotonic() > end:
            raise RuntimeError(f'{what}: not within {seconds} s')
        time.sleep(0.5)

def wifi(on):
    command = f'timeout 25 sh -c "echo {int(on)} > /dev/wmtWifi"'
    if shell(command, timeout=30, check=False).returncode:
        check(False, f'Wi-Fi {"on" if on else "off"}: first attempt')
        shell(command, timeout=30)  # a second failure ends the test
    wait_for(('' if on else '! ') + 'test -d /sys/class/net/wlan0', 10, f'wlan0 {"present" if on else "gone"}')

def wifi_connected():
    """Address and gateway on wlan0; returns the gateway (never printed)."""
    start = time.monotonic()
    wait_for('ip -4 route show default dev wlan0 | grep -q via', 90, 'Wi-Fi connection')
    gateway = shell("ip -4 route show default dev wlan0 | awk '{print $3; exit}'").stdout.strip()
    wait_for(f'ping -I wlan0 -c1 -W1 {gateway}', 15, 'answer from the gateway')
    print(f'Wi-Fi connected, gateway answers ({time.monotonic() - start:.0f} s)', flush=True)
    return gateway

# One line of the PMIC regmap file is 11 bytes ("1b2c: 8000\n"), one for every second address.
def pmic(address):
    return ('dd if=/sys/kernel/debug/regmap/1000d000.pmic-wrapper/registers bs=11 count=1 '
            f'skip={address // 2} 2>/dev/null')

failures = []

def check(ok, what):
    print(f'{"ok  " if ok else "FAIL"} {what}', flush=True)
    if not ok:
        failures.append(what)

def supply(label, bt, wifi_users):
    """The two users of VCN33 and what the PMIC reports for its one output (0x1b2c bit 15). BlueZ answers a power off
    just before the driver has switched off, so a state in between gets 2 s to settle."""
    end = time.monotonic() + 2
    while True:
        out = shell('for name in vcn33-bt vcn33-wifi; do for r in /sys/class/regulator/*; do '
                    '[ "$(cat $r/name)" != $name ] || cat $r/num_users; done; done; '
                    + '; '.join(pmic(address) for address in (0x1b1c, 0x1b2a, 0x1b2c))).stdout.split()
        if len(out) != 8 or out[2::2] != ['1b1c:', '1b2a:', '1b2c:']:
            raise RuntimeError(f'VCN33 state not readable: {out}')
        output = int(out[7], 16) >> 15
        good = (int(out[0]), int(out[1]), output) == (bt, wifi_users, int(bt + wifi_users > 0))
        if good or time.monotonic() > end:
            break
        time.sleep(0.2)
    check(good, f'{label}: use_count bt={out[0]} wifi={out[1]}, 0x1b1c={out[3]} 0x1b2a={out[5]} 0x1b2c={out[7]} '
                f'(output {"on" if output else "off"})')

def bt_open():
    """Hold /dev/stpbt open on the phone: opening it turns Bluetooth on, closing it turns it off."""
    shell(f'rm -f {REMOTE}/bt.open; '
          f'nohup setsid sh -c "echo \\$\\$ >{REMOTE}/bt.pid; exec 3</dev/stpbt && touch {REMOTE}/bt.open && '
          f'exec sleep 3600" >/dev/null 2>&1 </dev/null &')
    wait_for(f'test -e {REMOTE}/bt.open', 20, 'Bluetooth on (/dev/stpbt open)')

def bt_close():
    shell(f'kill $(cat {REMOTE}/bt.pid)')
    wait_for(f'! kill -0 $(cat {REMOTE}/bt.pid) 2>/dev/null', 20, 'Bluetooth off (/dev/stpbt closed)')

@contextlib.contextmanager
def watched(gateway, output=True, loss=0):
    """Ping the gateway over Wi-Fi 5 times a second, at most loss (a fraction) unanswered; with output, also sample
    the VCN33 output status as fast as a shell can."""
    shell(f'cd {REMOTE}; nohup ping -I wlan0 -i 0.2 {gateway} >ping.log 2>&1 </dev/null & echo $! >{REMOTE}/ping.pid')
    if output:
        shell(f'nohup sh -c "while :; do {pmic(0x1b2c)}; done" '
          f'>{REMOTE}/output.log 2>&1 </dev/null & echo $! >{REMOTE}/output.pid')
    try:
        yield
    finally:
        shell(f'kill -INT $(cat {REMOTE}/ping.pid); '
              + (f'kill $(cat {REMOTE}/output.pid); ' if output else '') + 'sleep 1', check=False)
    summary = re.search(r'(\d+) packets transmitted, (\d+) received.*',
                        shell(f'tail -3 {REMOTE}/ping.log').stdout)
    if not summary:
        raise RuntimeError('No ping summary')
    sent, received = int(summary[1]), int(summary[2])
    times = re.search(r'= [\d.]+/([\d.]+)/([\d.]+)', shell(f'tail -1 {REMOTE}/ping.log').stdout)
    check(sent - received <= max(1, loss * sent) and sent > 20,  # 1: in flight at the end
          f'ping over Wi-Fi: {sent} sent, {received} received ({100 * (sent - received) / sent:.2f}% lost)'
          + (f', {times[1]} ms average, {times[2]} ms maximum' if times else ''))
    if output:
        total, off = shell(f"awk 'NF==2 {{n++; if ($2 !~ /^[89a-f]/) off++}} END {{print n+0, off+0}}' "
                           f'{REMOTE}/output.log').stdout.split()
        check(int(total) > 100 and off == '0', f'VCN33 output sampled {total} times, off in {off}')
    shell(f'rm -f {REMOTE}/ping.log {REMOTE}/output.log')

def kernel_log(marker):
    """Kernel messages since the marker that name a fault; device addresses are masked."""
    log = shell(f"dmesg | sed -n '/{marker}/,$p'", timeout=30).stdout
    bad = [re.sub(r'(?i)\b((?:[0-9a-f]{2}:){3})(?:[0-9a-f]{2}:){2}[0-9a-f]{2}\b', r'\1xx:xx:xx', line)
           for line in log.splitlines()
           if re.search(r'WARNING|BUG|Oops|Call trace|blocked for|rcu.*stall|[Bb]luetooth.*(fail|err|timeout|tx)|'
                        r'vortex.btstp.*(fail|err)|(WMT|STP|BTIF|MTK-BT).*(fail|FAIL|[Ee]rror|timeout|assert)', line)]
    check(bool(log), 'kernel log still holds the start of the test')
    check(not bad, f'kernel log: {len(bad)} suspicious of {len(log.splitlines())} lines')
    print('\n'.join(bad[:60]), flush=True)

@contextlib.contextmanager
def marked(name):
    marker = f'VORTEX-TEST-{name}-{int(time.time())}'
    shell(f'echo {marker} >/dev/kmsg')
    try:
        yield
    finally:
        kernel_log(marker)

@contextlib.contextmanager
def stpbt():
    """/dev/stpbt for bt_open() and bt_close(); Bluetooth is off and the module gone afterwards."""
    push([PORT / 'conn_soc/mtk_stp_bt_soc.ko'])
    shell(f'rm -f {REMOTE}/bt.pid; insmod {REMOTE}/mtk_stp_bt_soc.ko; '
          '[ -e /dev/stpbt ] || mknod -m 600 /dev/stpbt c 192 0')
    try:
        yield
    finally:
        shell(f'[ ! -e {REMOTE}/bt.pid ] || kill $(cat {REMOTE}/bt.pid) 2>/dev/null; sleep 2; '
              'timeout 20 rmmod mtk_stp_bt_soc; rm -f /dev/stpbt', timeout=30, check=False)

def restart():
    """Wi-Fi off and on again, after a session that moved data."""
    wifi_connected()
    with stpbt(), marked('restart'):
        for bluetooth, cycles in (True, 10), (False, 8):
            if bluetooth:
                bt_open()
            before = len(failures)
            for _ in range(cycles):
                wifi(False)
                wifi(True)
                wifi_connected()
            check(len(failures) == before, f'Bluetooth {"on" if bluetooth else "off"}: '
                  f'{cycles - (len(failures) - before)} of {cycles} Wi-Fi starts worked at the first try')
            if bluetooth:
                bt_close()

def bt_supply():
    gateway = wifi_connected()
    with stpbt():
        with marked('supply'):
            supply('Wi-Fi only', 0, 1)
            with watched(gateway):
                for cycle in range(1, 11):
                    bt_open()
                    supply(f'cycle {cycle} Bluetooth on', 1, 1)
                    time.sleep(1)
                    bt_close()
                    supply(f'cycle {cycle} Bluetooth off', 0, 1)
                    time.sleep(1)
            bt_open()
            supply('Bluetooth on again', 1, 1)
            wifi(False)
            supply('Wi-Fi off, Bluetooth on', 1, 0)
            wifi(True)
            supply('Wi-Fi on, Bluetooth on', 1, 1)
            with watched(wifi_connected()):
                time.sleep(10)
            wifi(False)
            supply('Wi-Fi off again', 1, 0)
            bt_close()
            supply('both off', 0, 0)

def with_dependencies(names):
    """Module files of this kernel build in load order."""
    files = {f.stem.replace('-', '_'): f for f in (ART / 'kernel-out').rglob('*.ko')}
    order = []
    def add(name):
        for needed in subprocess.run(['modinfo', '-F', 'depends', files[name]], text=True, capture_output=True,
                                     check=True).stdout.strip().split(','):
            if needed:
                add(needed)
        if files[name] not in order:
            order.append(files[name])
    for name in names:
        add(name)
    return order

def btmgmt(command, seconds=20):
    result = shell(f'timeout {seconds} script -qec "btmgmt --index 0 {command}" /dev/null </dev/null',
                   timeout=seconds + 10, check=False)
    return re.sub(r'\x1b\[[0-9;?]*[A-Za-z]|\r', '', result.stdout)

@contextlib.contextmanager
def hci0():
    """BlueZ's hci0 on vortex_btstp, with the phone's own address; everything is unloaded afterwards."""
    files = with_dependencies(['libaes', 'aes_generic', 'cmac', 'ecb', 'bluetooth'])
    # build-image.sh builds it in extra-modules/; the Kernel #150 test build has it in modules/
    driver = next((path for path in (ART / folder / 'vortex-btstp/vortex_btstp.ko' for folder in ('extra-modules', 'modules'))
                   if path.exists()), None)
    if not driver:
        raise SystemExit(f'No vortex_btstp.ko in {ART}: run build/targets/vortex-v3/build-image.sh')
    push(files + [driver])
    names = [file.stem for file in files] + ['vortex_btstp']
    # bluetoothd would power the controller on by itself; keep it out until the next reboot or the end of the test.
    shell('systemctl mask --runtime --now bluetooth.service', check=False)
    try:
        shell('; '.join(['set -e'] + [f'insmod {REMOTE}/{name}.ko' for name in names]))
        wait_for('timeout 5 script -qec "btmgmt --index 0 info" /dev/null </dev/null | grep -q "current settings"', 20,
                 'hci0 configured (without /etc/firmware/nvram/BT_Addr it stays unconfigured: scripts/vortex-nvram.py)')
        yield
    finally:
        shell('! test -d /sys/module/vortex_btstp || timeout 30 rmmod vortex_btstp', timeout=35, check=False)
        if not shell('test -d /sys/module/vortex_btstp', check=False).returncode:
            print('vortex_btstp is still loaded', flush=True)
        else:
            shell('; '.join(f'! test -d /sys/module/{name} || rmmod {name}' for name in reversed(names[:-1])), check=False)
        shell('systemctl unmask --runtime bluetooth.service', check=False)

def own_address(label):
    """The controller really uses the address of the NVRAM record (compared on the phone, not shown)."""
    same = shell("""want=$(od -An -tx1 -N6 /etc/firmware/nvram/BT_Addr | tr -d ' \\n'); """
                 """hcitool -i hci0 cmd 0x04 0x0009 | awk 'f {print tolower($10 $9 $8 $7 $6 $5)} /HCI Event/ {f=1}' """
                 """| grep -qx "$want" """, check=False).returncode == 0
    check(same, f'{label}: the controller has the address of the phone')

def find(kind):
    """One BlueZ scan; returns the number of devices."""
    start = time.monotonic()
    # BR/EDR: 10 s of inquiry, then the kernel asks every new device for its name, up to 5 s each.
    found = btmgmt(f'find {"-l" if kind == "LE" else "-b"}', 60)
    refused = re.search(r'.*failed.*', found)
    devices = set(re.findall(r'dev_found: ([0-9A-F:]{17})', found))
    check('discovering off' in found and not refused and bool(devices),
          f'{kind} scan: {time.monotonic() - start:.0f} s, {len(devices)} devices (addresses not shown)'
          + (f', {refused[0].strip()}' if refused else ''))
    return len(devices)

def power_cycle(label):
    """btmgmt power off and on, with Wi-Fi on."""
    off = btmgmt('power off')
    supply(f'{label} power off', 0, 1)
    on = btmgmt('power on')
    check('ailed' not in off + on and 'powered' in on, f'{label} btmgmt power off/on')
    supply(f'{label} power on', 1, 1)

def bt_hci():
    gateway = wifi_connected()
    with marked('hci'), hci0(), watched(gateway):
        out = btmgmt('power on')
        check('powered' in out and 'ailed' not in out, f'btmgmt power on: {out.split(chr(10))[0]}')
        supply('hci0 powered', 1, 1)
        info = btmgmt('info')
        check(bool(re.search(r'addr (?!00:00:00:00:00:00)[0-9A-F:]{17} version \d+ manufacturer \d+', info))
              and 'powered' in info.split('current settings:')[-1], 'btmgmt info: address, version, powered')
        own_address('after loading')
        btmgmt('le on')  # off until asked for; find refuses to look for LE devices before that
        find('BR/EDR')
        find('LE')
        for cycle in range(1, 6):
            power_cycle(f'cycle {cycle}')
        own_address('after the power cycles')
        find('LE')  # the controller forgets its setup at power off
        btmgmt('power off')
        supply('hci0 off', 0, 1)

def traffic(seconds):
    """Checksummed transfers both ways in the background, seconds per direction."""
    return subprocess.Popen([sys.executable, str(ROOT / 'scripts/vortex-wifi-traffic.py'), '--seconds', str(seconds)],
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

def speeds(process, label):
    """Waits for traffic(); returns the average Mbit/s of both directions."""
    out = process.communicate(timeout=600)[0]
    found = {name: float(rate) for name, rate in re.findall(r'^(\w+): \d+ x .* avg ([\d.]+)', out, re.M)}
    print(out, end='', flush=True)
    check(process.returncode == 0 and len(found) == 2, f'{label}: every transfer has the right checksum')
    return found

def compare(label, alone, shared, least):
    for way in alone.keys() & shared.keys():
        check(shared[way] >= alone[way] * least, f'{way}, {label}: {shared[way]:.1f} Mbit/s, '
              f'{alone[way]:.1f} without Bluetooth ({100 * shared[way] / alone[way]:.0f}%, at least {100 * least:.0f}%)')

def soak(minutes):
    gateway = wifi_connected()
    with marked('soak'):
        with watched(gateway, output=False, loss=0.01):
            alone = speeds(traffic(60), 'Bluetooth off')
        with hci0():
            check('powered' in btmgmt('power on'), 'btmgmt power on')
            btmgmt('le on')
            with watched(gateway, output=False, loss=0.01):
                idle = speeds(traffic(60), 'Bluetooth on, idle')
            with watched(gateway, output=False, loss=0.05):
                transfers, rounds = traffic(minutes * 30), 0
                try:
                    while transfers.poll() is None:
                        rounds += 1
                        find('BR/EDR')
                        find('LE')
                        power_cycle(f'round {rounds}')
                finally:
                    if transfers.poll() is None:
                        transfers.terminate()
                busy = speeds(transfers, 'Bluetooth busy')
            btmgmt('power off')
        compare('Bluetooth on, idle', alone, idle, 0.9)
        compare('Bluetooth scanning and power cycling', alone, busy, 0.1)
        print(f'{rounds} rounds of two scans and a power cycle', flush=True)

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument('action', choices=['load', 'start', 'scan', 'restart', 'bt-supply', 'bt-hci', 'soak', 'stop', 'status'])
parser.add_argument('--join', action='store_true',
                    help='start: let NetworkManager manage wlan0 and join saved networks')
parser.add_argument('--no-dma', action='store_true', help='load: the CPU copies Wi-Fi data (for comparison)')
parser.add_argument('--minutes', type=int, default=15, help='soak: duration with Bluetooth busy')
args = parser.parse_args()
try:
    battery()
    if args.action == 'load':
        load(not args.no_dma)
    elif args.action == 'stop':
        stop()
        network_manager(join=True)
    elif args.action == 'start':
        network_manager(args.join)
        print(shell('test -c /dev/wmtWifi && timeout 25 sh -c "echo 1 > /dev/wmtWifi"; test -d /sys/class/net/wlan0',
                    timeout=30).stdout, end='')
    elif args.action == 'scan':
        shell('ip link set wlan0 up')
        scan = shell('timeout 20 iw dev wlan0 scan', timeout=25)
        # Report counts/frequencies only; keep neighbouring identities out of Git/logs.
        lines = scan.stdout.splitlines()
        frequencies = sorted({line.strip().split(':', 1)[1].strip()
                              for line in lines if line.strip().startswith('freq:')})
        count = sum(line.startswith('BSS ') for line in lines)
        print(f'scan_bss_count={count} frequencies={frequencies}')
        if not count:
            raise RuntimeError('No scan results: RF scan not verified')
    elif args.action == 'restart':
        restart()
    elif args.action == 'bt-supply':
        bt_supply()
    elif args.action == 'bt-hci':
        bt_hci()
    elif args.action == 'soak':
        soak(args.minutes)
    else:
        print(shell('uname -a; lsmod; ls /sys/class/net').stdout, end='')
    battery()
    if failures:
        sys.exit(f'{len(failures)} checks FAILED')
except (subprocess.SubprocessError, RuntimeError) as error:
    print(f'FAILED: {error}', file=sys.stderr)
    print(shell('ps -eo pid,state,comm | grep -E "wmt|wlan|stp|insmod|rmmod"; '
                'dmesg | tail -85', check=False).stdout, file=sys.stderr)
    battery()
    sys.exit(1)
