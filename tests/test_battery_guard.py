"""Stock battery thresholds, kernel event trust and bounded shutdown effects."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BatteryGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='flip-battery-tests-')
        cls.directory = Path(cls.tmp.name)
        cls.helper = cls.directory / 'poweroff'
        cls.helper.write_text('#!/usr/bin/python3\nimport os,time\n'
                              'open(os.environ["FLIP_TEST_POWER_EFFECT"],"a").write("requested")\n'
                              'time.sleep(float(os.environ.get("FLIP_TEST_POWER_DELAY","0")))\n'
                              'raise SystemExit(int(os.environ.get("FLIP_TEST_POWER_EXIT","0")))\n')
        cls.helper.chmod(0o755)
        cls.watch_directory = cls.directory / 'watch'
        cls.watch_directory.mkdir()
        cls.watch_battery = cls.watch_directory / 'battery'
        cls.watch_battery.mkdir()
        cls.watch_status = cls.watch_directory / 'status'
        cls.watch_history = cls.watch_directory / 'history'
        (cls.watch_directory / 'wake').touch()
        (cls.watch_directory / 'unlock').touch()
        source = cls.directory / 'harness.c'
        source.write_text(r'''
#define _GNU_SOURCE
#include <unistd.h>
static uid_t test_euid(void) { return 0; }
#define geteuid test_euid
#define main battery_program_main
#include "@SOURCE_PATH@"
#undef main
#include <assert.h>

static void policy(void) {
    struct guard g = {0};
    struct sample s = {.valid=true, .present=1, .level=50, .voltage_uv=4000000, .temp_dc=250};
    assert(evaluate(&g,s,true)==SAFE);
    s.voltage_uv=3399999;
    assert(evaluate(&g,s,true)==SAFE && g.low_count==1);
    assert(evaluate(&g,s,false)==SAFE && g.low_count==1); // charger/timer rescan
    assert(evaluate(&g,s,true)==SAFE && g.low_count==2);
    s.voltage_uv=3400000;
    assert(evaluate(&g,s,true)==SAFE && g.low_count==0); // strict less-than
    s.voltage_uv=3399000;
    assert(evaluate(&g,s,true)==SAFE && g.low_count==1);
    assert(evaluate(&g,s,true)==SAFE && g.low_count==2);
    assert(evaluate(&g,s,true)==LOW_DISCHARGE && g.low_count==3);
    assert(evaluate(&g,s,true)==LOW_DISCHARGE && g.low_count==3); // saturates
    s.charging=true; s.voltage_uv=3200000;
    assert(evaluate(&g,s,true)==SAFE && g.low_count==0);
    s.voltage_uv=3199999;
    assert(evaluate(&g,s,true)==LOW_CHARGE);
    s.voltage_uv=4000000; s.level=0;
    assert(evaluate(&g,s,true)==SAFE); // charging a depleted battery is allowed
    s.charging=false;
    assert(evaluate(&g,s,true)==LOW_LEVEL);
    s.level=1;
    assert(evaluate(&g,s,true)==SAFE); // no invented 3% or 5% cutoff
    s.temp_dc=-199; assert(evaluate(&g,s,true)==SAFE);
    s.temp_dc=-200; assert(evaluate(&g,s,true)==COLD);
    s.temp_dc=599; assert(evaluate(&g,s,true)==SAFE);
    s.temp_dc=600; assert(evaluate(&g,s,true)==HOT);
    s.present=0; assert(evaluate(&g,s,true)==SAFE);
    s.present=1; s.valid=false; assert(evaluate(&g,s,true)==SAFE);
    s.valid=true; s.temp_dc=250; s.voltage_uv=3300000;
    assert(evaluate(&g,s,true)==SAFE && g.low_count==1);
    s.valid=false; assert(evaluate(&g,s,true)==SAFE && g.low_count==0);
    s.valid=true; assert(evaluate(&g,s,true)==SAFE && g.low_count==1);
}

static void events(void) {
    const char good[]="change@/devices/battery\0ACTION=change\0SUBSYSTEM=power_supply\0POWER_SUPPLY_NAME=battery\0";
    const char wrong[]="ACTION=change\0SUBSYSTEM=net\0";
    const char broken[]="SUBSYSTEM=power_supply\0ACTION=change";
    struct ucred kernel={.pid=0,.uid=0,.gid=0}, user={.pid=12,.uid=0,.gid=0};
    assert(kernel_power_event(good,sizeof good,0,&kernel,0));
    assert(!kernel_power_event(good,sizeof good,123,&kernel,0));
    assert(!kernel_power_event(good,sizeof good,0,&user,0));
    user.pid=0; user.uid=1000;
    assert(!kernel_power_event(good,sizeof good,0,&user,0));
    assert(!kernel_power_event(good,sizeof good,0,NULL,0));
    assert(!kernel_power_event(good,sizeof good,0,&kernel,MSG_TRUNC));
    assert(!kernel_power_event(good,sizeof good,0,&kernel,MSG_CTRUNC));
    assert(!kernel_power_event(wrong,sizeof wrong,0,&kernel,0));
    assert(!kernel_power_event(broken,sizeof broken-1,0,&kernel,0));
    assert(!kernel_power_event("",0,0,&kernel,0));
}

int main(int argc,char **argv) {
    if(argc==2 && !strcmp(argv[1],"policy")) { policy(); return 0; }
    if(argc==2 && !strcmp(argv[1],"events")) { events(); return 0; }
    if(argc==2 && !strcmp(argv[1],"shutdown")) return request_shutdown()?0:1;
    return battery_program_main(argc,argv);
}
'''.replace('@SOURCE_PATH@', str(ROOT / 'build/tools/flip-battery-guard.c')))
        cls.binary = cls.directory / 'guard'
        # geteuid() is the harness's root: its lock is the test user's own (flip-run-file.h)
        subprocess.run(['cc', '-Os', '-Wall', '-Wextra', '-Werror', '-DFLIP_RUN_SELF=flip_run_env_owner()',
                        '-DFLIP_BATTERY_POWEROFF="' + str(cls.helper) + '"',
                        '-DBATTERY=' + json.dumps(str(cls.watch_battery)),
                        '-DSTATUS=' + json.dumps(str(cls.watch_status)),
                        '-DHISTORY=' + json.dumps(str(cls.watch_history)),
                        '-DBATTERY_LOCK=' + json.dumps(str(cls.watch_directory / 'lock')),
                        '-DBATTERY_WAKELOCK=' + json.dumps(str(cls.watch_directory / 'wake')),
                        '-DBATTERY_WAKEUNLOCK=' + json.dumps(str(cls.watch_directory / 'unlock')),
                        '-o', str(cls.binary), str(source)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.fixture = tempfile.TemporaryDirectory(prefix='flip-battery-sample-')
        self.addCleanup(self.fixture.cleanup)
        self.path = Path(self.fixture.name)
        self.effect = self.path / 'effect'
        self.env = dict(os.environ, FLIP_TEST_POWER_EFFECT=str(self.effect),
                        FLIP_DEVICE_DIR=str(self.watch_directory/'device'),
                        FLIP_BATTERY_DEFAULTS=str(self.path/'defaults'),FLIP_BATTERY_RUNTIME=str(self.path/'runtime'))

    def check(self, **overrides):
        before = self.effect.read_bytes() if self.effect.exists() else None
        values = dict(NAME='battery', STATUS='Discharging', PRESENT='1',
                      CAPACITY='50', VOLTAGE_NOW='4000000', TEMP='250')
        values.update(overrides)
        (self.path / 'uevent').write_text(''.join(
            f'POWER_SUPPLY_{k}={v}\n' for k, v in values.items() if v is not None))
        result = subprocess.run([self.binary, '--check', self.path], capture_output=True,
                                text=True, env=self.env, timeout=3)
        after = self.effect.read_bytes() if self.effect.exists() else None
        self.assertEqual(after, before, 'Read-only check must never request shutdown')
        return result, json.loads(result.stdout)

    def test_stock_thresholds_and_consecutive_health_updates(self):
        subprocess.run([self.binary, 'policy'], check=True, timeout=3)

    def test_product_override_uses_stock_3200_discharge_cutoff(self):
        (self.path/'defaults').write_text('ro.vendor.battery.dischargeVol=3200\n')
        result,state=self.check(VOLTAGE_NOW='3300000')
        self.assertEqual(result.returncode,0);self.assertEqual(state['low_samples'],0)
        self.assertEqual(state['discharge_cutoff_uv'],3200000)
        _,state=self.check(VOLTAGE_NOW='3199999');self.assertEqual(state['low_samples'],1)

    def test_runtime_overrides_and_malformed_property_fallback(self):
        (self.path/'defaults').write_text('ro.vendor.battery.dischargeVol=3200\nro.vendor.battery.chargeVol=3100\n')
        (self.path/'runtime').write_text('ro.vendor.battery.dischargeVol=3300\nro.vendor.battery.dischargeVol=invalid\nro.vendor.battery.chargeVol=-1\n')
        _,state=self.check(STATUS='Charging',VOLTAGE_NOW='3150000')
        self.assertEqual(state['discharge_cutoff_uv'],3300000)
        self.assertEqual(state['charge_cutoff_uv'],3100000);self.assertEqual(state['reason'],'normal')

    def test_rejects_forged_truncated_or_unrelated_events(self):
        subprocess.run([self.binary, 'events'], check=True, timeout=3)

    def test_check_is_read_only_even_when_critical(self):
        for values, reason in ((dict(CAPACITY='0'), 'empty'),
                               (dict(TEMP='600'), 'too-hot'),
                               (dict(TEMP='-200'), 'too-cold'),
                               (dict(STATUS='Charging', VOLTAGE_NOW='3199000'), 'low-voltage-charging')):
            with self.subTest(values=values):
                result, sample = self.check(**values)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(sample['reason'], reason)
                self.assertFalse(sample['shutdown_requested'])

    def test_invalid_or_incomplete_samples_are_not_critical(self):
        for values in (dict(TEMP='-1270'), dict(TEMP=None), dict(TEMP='bad'),
                       dict(VOLTAGE_NOW='0'), dict(VOLTAGE_NOW='99999999999999999999'),
                       dict(CAPACITY='101'), dict(CAPACITY='-1'), dict(PRESENT=None),
                       dict(STATUS='invalid'), dict(NAME='usb')):
            with self.subTest(values=values):
                result, sample = self.check(**values)
                self.assertEqual(result.returncode, 1)
                self.assertFalse(sample['valid'])
                self.assertEqual(sample['reason'], 'normal')

    def test_absent_battery_does_not_trigger(self):
        result, sample = self.check(PRESENT='0', CAPACITY='0')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(sample['reason'], 'normal')

    def test_discharge_low_voltage_requires_further_events(self):
        result, sample = self.check(VOLTAGE_NOW='3399000')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(sample['low_samples'], 1)
        self.assertEqual(sample['reason'], 'normal')

    def test_shutdown_uses_a_direct_bounded_child(self):
        result = subprocess.run([self.binary, 'shutdown'], env=self.env, timeout=3)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.effect.read_text(), 'requested')

    def test_shutdown_failure_is_reported(self):
        result = subprocess.run([self.binary, 'shutdown'], timeout=3,
                                env=dict(self.env, FLIP_TEST_POWER_EXIT='7'))
        self.assertEqual(result.returncode, 1)

    def test_stuck_poweroff_cannot_hang_the_guard(self):
        start = time.monotonic()
        result = subprocess.run([self.binary, 'shutdown'], timeout=3,
                                env=dict(self.env, FLIP_TEST_POWER_DELAY='20'))
        self.assertEqual(result.returncode, 1)
        self.assertLess(time.monotonic() - start, 2.8)

    def test_bad_cli_cannot_enable_actions(self):
        for args in ([], ['--observe', '0'], ['--observe', '61'], ['--check', '/', 'extra']):
            self.assertEqual(subprocess.run([self.binary, *args], capture_output=True,
                                            env=self.env, timeout=3).returncode, 2)
        self.assertFalse(self.effect.exists())

    def test_missing_or_fifo_sample_does_not_block(self):
        for fifo in (False, True):
            if fifo:
                os.mkfifo(self.path / 'uevent')
            result = subprocess.run([self.binary, '--check', self.path], capture_output=True,
                                    env=self.env, timeout=1)
            self.assertEqual(result.returncode, 1)

    def test_real_watch_loop_persists_and_latches_an_isolated_shutdown(self):
        # All paths, privilege checks and the shutdown child are compiled for
        # this private fixture. Nothing can reach host sysfs or host poweroff.
        self.check(TEMP='600')
        (self.watch_battery / 'uevent').write_text((self.path / 'uevent').read_text())
        self.watch_status.unlink(missing_ok=True)
        self.watch_history.unlink(missing_ok=True)
        with subprocess.Popen([self.binary, '--watch'], env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                deadline = time.monotonic() + 2
                saved = {}
                while time.monotonic() < deadline:
                    if self.watch_status.exists():
                        saved = json.loads(self.watch_status.read_text())
                        if saved['shutdown_requested']:
                            break
                    if process.poll() is not None:
                        self.fail('Isolated watcher exited: ' + process.stderr.read().decode())
                    time.sleep(.01)
                self.assertTrue(saved.get('shutdown_requested'))
                self.assertEqual(saved['reason'], 'too-hot')
                self.assertEqual(json.loads(self.watch_history.read_text()), saved)
                self.assertEqual(self.effect.read_text(), 'requested')
                self.assertIn('flip-battery-shutdown', (self.watch_directory / 'wake').read_text())
                # A second guard cannot acquire ownership or duplicate an action.
                self.assertEqual(subprocess.run([self.binary, '--watch'], env=self.env,
                                                timeout=1).returncode, 1)
            finally:
                process.terminate()
                process.wait(timeout=1)

    def test_full_battery_publishes_charging_device_state_without_shutdown(self):
        self.check(STATUS='Full')
        (self.watch_battery/'uevent').write_text((self.path/'uevent').read_text())
        output=self.watch_directory/'device'/'charge';output.unlink(missing_ok=True)
        with subprocess.Popen([self.binary,'--watch'],env=self.env) as process:
            try:
                deadline=time.monotonic()+2
                while not output.exists() and time.monotonic()<deadline:time.sleep(.01)
                self.assertEqual(output.read_text(),'1\n')
                self.assertFalse(self.effect.exists())
            finally:process.terminate();process.wait(timeout=1)

    def test_failed_shutdown_keeps_protection_until_valid_recovery(self):
        self.check(TEMP='600')
        battery = self.watch_battery / 'uevent'
        battery.write_text((self.path / 'uevent').read_text())
        self.watch_status.unlink(missing_ok=True)
        (self.watch_directory / 'wake').write_text('')
        (self.watch_directory / 'unlock').write_text('')
        with subprocess.Popen([self.binary, '--watch'],
                              env=dict(self.env, FLIP_TEST_POWER_EXIT='7')) as process:
            try:
                deadline = time.monotonic() + 2
                while not self.watch_status.exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue(self.watch_status.exists())
                self.assertEqual(json.loads(self.watch_status.read_text())['reason'], 'too-hot')
                battery.write_text('invalid\n')
                deadline = time.monotonic() + 6
                while time.monotonic() < deadline:
                    if not json.loads(self.watch_status.read_text())['valid']:
                        break
                    time.sleep(.02)
                self.assertFalse(json.loads(self.watch_status.read_text())['valid'])
                self.assertEqual(self.effect.read_text(), 'requested')
                self.assertEqual((self.watch_directory / 'unlock').read_text(), '')
                # Missing telemetry must not be interpreted as recovery or cause
                # another power-off attempt. A valid recovered sample releases
                # the critical wake lock on the bounded retry observation.
                self.check(TEMP='250')
                battery.write_text((self.path / 'uevent').read_text())
                deadline = time.monotonic() + 6
                while time.monotonic() < deadline:
                    if (self.watch_directory / 'unlock').read_text():
                        break
                    time.sleep(.02)
                self.assertEqual((self.watch_directory / 'unlock').read_text(), 'flip-battery-shutdown')
                self.assertTrue(json.loads(self.watch_status.read_text())['valid'])
                self.assertEqual(self.effect.read_text(), 'requested')
            finally:
                process.terminate()
                process.wait(timeout=1)
