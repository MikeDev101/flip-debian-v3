#!/usr/bin/env python3
"""Charge the Vortex phone under continuous supervision from this computer.

Uses the kernel's own verified limits and only grants short authorizations: each one is renewed after fresh safety
checks, so charging ends by itself within a minute if this script, the computer or ADB stops.
"""
import argparse
import csv
import signal
import subprocess
import sys
import time

ADB = ['adb', '-s', 'VORTEXV3-DIAG', 'shell']
DEV = '/sys/bus/platform/devices/mt6357-battery'
GRANT = 60      # seconds per authorization
INTERVAL = 10   # seconds between checks
FIELDS = ['time', 'minutes', 'charger_enabled', 'state', 'jeita_zone', 'unloaded_pulse_active', 'ichg_ua', 'cic2_ua',
          'vbat_uv', 'vbus_uv', 'temp', 'added_mah', 'capacity']


def shell(command):
    return subprocess.run(ADB + [command], text=True, capture_output=True, timeout=10, check=True).stdout


def sample():
    ps = '/sys/class/power_supply'
    text = shell(f'cd {DEV} && cat charger_hw vendor_linear_shadow soc_diag; echo vbus_uv=$(cat {ps}/usb/voltage_now); '
                 f'echo temp=$(cat {ps}/battery/temp); echo capacity=$(cat {ps}/battery/capacity); '
                 'echo boot=$(cat /proc/sys/kernel/random/boot_id)')
    pairs = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
    return {key: value if key == 'boot' else int(value) for key, value in pairs.items()
            if key == 'boot' or value.lstrip('-').isdigit()}


def problem(s):
    """The reason this sample must end charging, or None. A missing field raises KeyError, which also ends it."""
    checks = [
        (s['hw_shutdown_fault'] or s['battery_ov_fault'] or s['vbus_ov_fault'], 'charger fault'),
        (s['safety_timeout_latched'], 'kernel safety timeout'),
        (s['watchdog_output'], 'charger watchdog fired'),
        (s['charger_enabled'] and not s['watchdog_enabled'], 'charger on without its watchdog'),
        (not s['valid'], 'battery sensors invalid'),
        (not s['online'], 'USB power removed'),
        (s['configured_current_ua'] > 450000 or s['cv_selector'] > 21, 'charger limits are not the verified ones'),
        (s['vbat_uv'] > 4450000, 'battery above 4.45 V'),
        (not 0 < s['temp'] < 450, 'battery temperature outside 0-45 C'),
        (not 4500000 <= s['vbus_uv'] <= 5500000, 'USB voltage outside 4.5-5.5 V'),
        (s['cic2_ua'] > 520000, 'battery current above 520 mA'),
        (s['ichg_ua'] > 800000, 'charger current above 800 mA'),
    ]
    return next((reason for bad, reason in checks if bad), None)


def confirmed_overcurrent(s):
    """ichg_ua is the difference of two voltage readings taken one after the other, so a single sample can be 100 mA
    or more off. Above 560 mA, three samples a second apart must agree."""
    readings = [s['ichg_ua']]
    while readings[-1] > 560000 and len(readings) < 3:
        time.sleep(1.1)  # the kernel samples once a second
        s = sample()
        if problem(s):
            return problem(s)
        readings.append(s['ichg_ua'])
    if len(readings) > 1:
        print(f"{time.strftime('%H:%M:%S')} charger current check: {readings} uA, cic2={s['cic2_ua']}", flush=True)
    return 'charger current above 560 mA' if readings[-1] > 560000 else None


def stop():
    """Cancel and confirm on the hardware registers that the charger is off."""
    for _ in range(5):
        try:
            shell(f'echo 0 > {DEV}/charge_supervised_auth_sec')
            s = sample()
            if not s['charger_enabled'] and not s['actual_hw_authorized']:
                return f"charger confirmed off, fault={s['hw_shutdown_fault']}"
        except (subprocess.SubprocessError, KeyError, ValueError):
            pass
        time.sleep(2)
    return f'COULD NOT CONFIRM THE CHARGER IS OFF: unplug USB. The authorization expires within {GRANT} s'


def interrupted(*_):
    raise KeyboardInterrupt


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--add-mah', type=int, required=True, help='stop after this much net charge (coulomb counter)')
parser.add_argument('--max-minutes', type=int, default=120)
parser.add_argument('--out', required=True, help='CSV log')
args = parser.parse_args()
signal.signal(signal.SIGTERM, interrupted)
signal.signal(signal.SIGHUP, interrupted)

first = sample()
reason = problem(first)
if reason:
    sys.exit(f'Not started: {reason}')
begin, idle_since, lost_since, shown, ok = time.monotonic(), None, None, 0, False
try:
    with open(args.out, 'w', newline='') as stream:
        log = csv.DictWriter(stream, FIELDS, extrasaction='ignore')
        log.writeheader()
        while True:
            now = time.monotonic()
            try:
                s = sample()
                reason = 'phone rebooted' if s['boot'] != first['boot'] else problem(s) or confirmed_overcurrent(s)
                if reason:
                    print('tripped on', {key: s[key] for key in s if key != 'boot'}, flush=True)
                    break
                shell(f'echo {GRANT} > {DEV}/charge_supervised_auth_sec')
                lost_since = None
            except subprocess.SubprocessError:
                lost_since = lost_since or now
                if now - lost_since > GRANT:
                    reason = 'phone not reachable'
                    break
                time.sleep(2)
                continue
            s.update(time=time.strftime('%H:%M:%S'), minutes=round((now - begin) / 60, 1),
                     added_mah=round((s['car_uah'] - first['car_uah']) / 1000, 1))
            log.writerow(s)
            stream.flush()
            if now - shown > 300 or now - begin < 45:
                shown = now
                print(' '.join(f'{key}={s[key]}' for key in FIELDS), flush=True)
            if s['batfull_latched']:
                reason, ok = 'battery full', True
                break
            if s['added_mah'] >= args.add_mah:
                reason, ok = f"target reached: {s['added_mah']} mAh added", True
                break
            if now - begin > args.max_minutes * 60:
                reason, ok = 'time limit reached', True
                break
            if s['charger_enabled'] or s['unloaded_pulse_active']:
                idle_since = None
            else:
                idle_since = idle_since or now
                if now - idle_since > GRANT:
                    reason = 'charger stays off although authorized'
                    break
            time.sleep(INTERVAL)
except KeyboardInterrupt:
    reason = 'stopped by request'
except (KeyError, ValueError) as error:
    reason = f'unreadable telemetry: {error!r}'
finally:
    print(f'STOPPED: {reason}; {stop()}', flush=True)
sys.exit(0 if ok else 1)
