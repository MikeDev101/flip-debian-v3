#!/usr/bin/env python3
"""Temporarily exercise the Vortex splash on the phone, restoring installed services.
Usage: test-splash.py BUILT_DIRECTORY EVIDENCE_DIRECTORY
BUILT_DIRECTORY contains flip-bootanim and drm-snapshot. No reboot or flash.
"""
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[4]
ADB = ['adb', '-s', 'VORTEXV3-DIAG']
REMOTE = '/run/vortex-splash-acceptance'


def shell(command, check=True):
    return subprocess.run(ADB + ['shell', command], check=check, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20).stdout.strip()


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    built, evidence = map(pathlib.Path, sys.argv[1:])
    evidence.mkdir(parents=True, exist_ok=True)
    capacity = int(shell('cat /sys/class/power_supply/battery/capacity'))
    if capacity <= 30:
        raise SystemExit(f'Battery {capacity}%: defer splash testing; cutoff is 25%.')
    shell(f'test ! -e {REMOTE} && test ! -e /run/systemd/system/flip-ui.service.d/90-vortex-splash-test.conf && '
          'test ! -e /run/systemd/system/flip-splash.service')
    was_active = shell('systemctl is-active flip-ui.service', check=False) == 'active'
    shell(f'mkdir -m 0700 {REMOTE}')
    try:
        for binary in ('flip-bootanim', 'drm-snapshot'):
            subprocess.run(ADB + ['push', str(built / binary), REMOTE + '/' + binary], check=True)
        unit = ROOT / 'build/targets/vortex-v3/rootfs/overlay/etc/systemd/system'
        for service in ('flip-splash.service',):
            contents = (unit / service).read_text().replace('/usr/local/bin/flip-bootanim', REMOTE + '/flip-bootanim')
            local = evidence / service
            local.write_text(contents)
            subprocess.run(ADB + ['push', str(local), '/run/systemd/system/' + service], check=True)
        dropin = evidence / '90-vortex-splash-test.conf'
        dropin.write_text(f'[Service]\nExecStartPre=-+{REMOTE}/flip-bootanim --release\n')
        shell('mkdir -p /run/systemd/system/flip-ui.service.d')
        subprocess.run(ADB + ['push', str(dropin), '/run/systemd/system/flip-ui.service.d/' + dropin.name], check=True)
        shell('systemctl stop flip-ui.service; rm -f /run/flip-ui/home-first-frame; systemctl daemon-reload')
        shell('systemctl start flip-splash.service')  # Type=notify waits for a displayed frame.
        assert shell('systemctl is-active flip-splash.service') == 'active'
        shot = subprocess.run(ADB + ['exec-out', REMOTE + '/drm-snapshot /dev/dri/card0'],
                              check=True, capture_output=True, timeout=10).stdout
        if not shot.startswith(b'P6\n240 320\n255\n'):
            raise RuntimeError('No 240x320 hardware scanout captured')
        (evidence / 'splash-phone.ppm').write_bytes(shot)
        shell('systemctl start flip-ui.service')
        for _ in range(50):
            if shell('systemctl is-active flip-splash.service', check=False) == 'inactive':
                break
            time.sleep(.1)
        else:
            raise RuntimeError('Splash did not exit after the first UI frame')
        assert shell('systemctl is-active flip-ui.service') == 'active'
        for _ in range(50):
            if shell('test -f /run/flip-ui/home-first-frame && echo ready', check=False) == 'ready':
                break
            time.sleep(.1)
        else:
            raise RuntimeError('UI did not display its first frame')
        print('PASS: displayed splash, released DRM, UI first frame, clean splash exit')
        shell('systemctl stop flip-ui.service; rm -f /run/flip-ui/home-first-frame')
        shell('systemctl start flip-splash.service')
        shell(f'{REMOTE}/flip-bootanim --release')
        state = shell('cat /sys/kernel/debug/dri/0/state')
        (evidence / 'released-state.txt').write_text(state)
        if 'allocated by = [fbcon]' not in state or 'active=1' not in state:
            raise RuntimeError('Kernel console was not restored after the splash closed')
        print('PASS: kernel console restored before the UI opens')
        shell(f'systemd-run --unit=vortex-splash-timeout --wait --collect -p Type=notify '
              f'{REMOTE}/flip-bootanim --ready {REMOTE}/absent --timeout 2')
        print('PASS: timeout without UI')
        shell('systemctl start flip-splash.service; systemctl stop flip-splash.service')
        assert shell('test ! -e /run/flip-bootanim.pid && echo clean') == 'clean'
        print('PASS: interrupted splash cleanup')
        (evidence / 'journal.txt').write_text(shell('journalctl -b -u flip-splash -u flip-ui -u vortex-splash-timeout --no-pager -n 90'))
    finally:
        # Save failure evidence too, before removing our runtime configuration.
        try:
            (evidence / 'final-journal.txt').write_text(shell('journalctl -b -u flip-splash -u flip-ui --no-pager -n 50', check=False))
        except (OSError, subprocess.SubprocessError) as exc:
            print(f'Could not save final journal: {exc}', file=sys.stderr)
        shell('systemctl stop flip-splash.service flip-ui.service; systemctl reset-failed flip-splash.service', check=False)
        shell('rm -f /run/systemd/system/flip-ui.service.d/90-vortex-splash-test.conf /run/systemd/system/flip-splash.service; systemctl daemon-reload')
        if was_active:
            shell('systemctl reset-failed flip-ui.service; systemctl restart flip-ui.service')
        shell(f'rm -rf {REMOTE}')
    assert shell('systemctl is-active flip-ui.service') == ('active' if was_active else 'inactive')
    print('PASS: restored installed UI and removed temporary service overrides')
    print('Battery:', shell('cat /sys/class/power_supply/battery/capacity'))


if __name__ == '__main__':
    main()
