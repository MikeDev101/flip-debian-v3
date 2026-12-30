#!/usr/bin/env python3
"""C2599 identification and runtime-PM acceptance on the phone, with the camera modules installed
(kernel #181 with vortex-v3-camera.dtsi, modules from build-modules.sh via vortex-kernel-modules-install.sh).
Usage: test-camera-sensor.py EVIDENCE_DIRECTORY [CLOCK_MODULE.ko]
With CLOCK_MODULE.ko (a clk-mt6739-camera.ko built against the running kernel), that build replaces the
installed one until the next restart, for trying a fix before it is installed; nothing on disk changes.
Does not stream or capture frames; no I2C bus scan or direct register writes.
"""
from pathlib import Path
import subprocess
import sys
import time

ADB = ['adb', '-s', 'VORTEXV3-DIAG']


def shell(command, check=True):
    return subprocess.run(ADB + ['shell', 'set -e\n' + command], check=check, capture_output=True,
                          text=True, timeout=20).stdout.strip()


def main():
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    evidence = Path(sys.argv[1])
    evidence.mkdir(parents=True, exist_ok=True)
    if int(shell('cat /sys/class/power_supply/battery/capacity')) <= 30:
        raise SystemExit('Battery at/below warning level; defer hardware tests.')
    shell('modinfo c2599 >/dev/null && modinfo clk-mt6739-camera >/dev/null')
    if len(sys.argv) == 3:
        stage = '/run/vortex-camera-test'
        shell(f'rm -rf {stage}; mkdir -m 0755 {stage}')
        subprocess.run(ADB + ['push', sys.argv[2], stage + '/clk-mt6739-camera.ko'], check=True,
                       capture_output=True)
        # The bus holds the clock module: release it, swap the module, and let the bus bind again.
        shell('sudo -n modprobe -r c2599 || true')
        shell('if test -e /sys/bus/platform/drivers/i2c-mt65xx/11009000.i2c; then '
              'echo 11009000.i2c | sudo -n tee /sys/bus/platform/drivers/i2c-mt65xx/unbind >/dev/null; fi')
        shell('if test -d /sys/module/clk_mt6739_camera; then sudo -n rmmod clk_mt6739_camera; fi')
        shell(f'sudo -n insmod {stage}/clk-mt6739-camera.ko; rm -rf {stage}')
        shell('echo 11009000.i2c | sudo -n tee /sys/bus/platform/drivers/i2c-mt65xx/bind >/dev/null || true')
    # The bus waits for its clock: loading the clock module must let it bind.
    shell('sudo -n modprobe clk-mt6739-camera')
    for _ in range(30):
        if shell('readlink /sys/bus/platform/devices/11009000.i2c/driver || true').endswith('/i2c-mt65xx'):
            break
        time.sleep(.1)
    else:
        raise RuntimeError('I2C bus 2 did not bind after the camera clocks loaded')
    shell('sudo -n modprobe -r c2599 || true')
    before = shell('dmesg')
    try:
        for cycle in range(3):
            shell('sudo -n modprobe c2599')
            sensor = shell("for d in /sys/bus/i2c/devices/*-0036; do test ! -e \"$d/of_node/compatible\" || "
                           "{ grep -q 'vortex,c2599' \"$d/of_node/compatible\" && echo \"$d\"; }; done")
            if not sensor or len(sensor.splitlines()) != 1:
                raise RuntimeError('C2599 DT device not found uniquely')
            if shell(f'cat {sensor}/name') != 'c2599' or not shell(f'readlink {sensor}/driver').endswith('/c2599'):
                raise RuntimeError('C2599 sensor did not bind')
            for _ in range(30):
                if shell(f'cat {sensor}/power/runtime_status') == 'suspended':
                    break
                time.sleep(.1)
            else:
                raise RuntimeError('Camera did not runtime-suspend')
            summary = shell('sudo -n cat /sys/kernel/debug/regulator/regulator_summary /sys/kernel/debug/clk/clk_summary')
            (evidence / f'idle-resources-{cycle}.txt').write_text(summary + '\n')
            shell('sudo -n modprobe -r c2599')
            print(f'PASS: identification/bind, autosuspend and module unload cycle {cycle + 1}')
        after = shell('dmesg')
        expected = before.count('C2599 found, chip ID 0x020e') + 3
        if after.count('C2599 found, chip ID 0x020e') != expected:
            raise RuntimeError('Missing successful chip-ID confirmation for each cycle')
        print('PASS: C2599 ID read on three fresh probes. Inspect saved rail/clock summaries before claiming power gating.')
    finally:
        try:
            (evidence / 'dmesg.txt').write_text(shell('dmesg', check=False) + '\n')
        except (OSError, subprocess.SubprocessError) as error:
            print(f'Could not collect final dmesg: {error}', file=sys.stderr)
        # Leave the sensor driver loaded, as after a normal boot (it powers the sensor only while used).
        shell('sudo -n modprobe c2599', check=False)
    print('Battery:', shell('cat /sys/class/power_supply/battery/capacity'))


if __name__ == '__main__':
    main()
