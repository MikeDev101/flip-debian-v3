"""Native RIL policy: exact stock masks, state events and bounded application."""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]


class DeviceState(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build=tempfile.TemporaryDirectory(prefix='flip-device-build-')
        cls.binary=Path(cls.build.name)/'rild'
        subprocess.run(['cc','-DFLIP_RILD_HOST_TEST','-O2','-Wall','-Wextra','-Werror','-pthread',
                        '-o',str(cls.binary),str(ROOT/'build/tools/flip-rild.c'),str(ROOT/'tools/telephony/signal/signal_level.c'),str(ROOT/'tools/telephony/signal/data_registration.c'),str(ROOT/'tools/telephony/sar/wifi_sar.c')],check=True)

    @classmethod
    def tearDownClass(cls):cls.build.cleanup()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='flip-device-');self.root=Path(self.tmp.name)
        self.state=self.root/'state';self.state.mkdir();self.sock=self.root/'radio'
        self.battery=self.root/'battery';self.battery.write_text('Full\n')
        self.display=self.root/'brightness';self.display.write_text('120\n')
        self.env=dict(os.environ,FLIP_MODEM_SOCK=str(self.sock),FLIP_DEVICE_DIR=str(self.state),
            FLIP_DEVICE_BATTERY=str(self.battery),FLIP_DEVICE_DISPLAY=str(self.display),
            FLIP_SMS_INBOX=str(self.root/'inbox'),FLIP_RADIO_SHUTDOWN_MARKER=str(self.root/'shutdown'))
        self.env.update({'ro.vendor.mtk_fd_support':'1','vendor.ril.fd.mode':'1',
                         'persist.vendor.fd.screen.off.only':'1','persist.vendor.fd.on.charge':'0'})
        self.process=None

    def tearDown(self):
        if self.process:
            self.process.terminate();self.process.wait(timeout=3)
        self.tmp.cleanup()

    def start(self,settle=True):
        self.process=subprocess.Popen([self.binary],env=self.env)
        self.wait(lambda:self.sock.exists())
        self.wait(lambda:self.query().get('ready') and (not settle or self.query()['pending']==0))

    def wait(self,predicate,timeout=5):
        deadline=time.monotonic()+timeout
        while not predicate():
            if self.process:self.assertIsNone(self.process.poll())
            if time.monotonic()>deadline:self.fail('Policy transition deadline')
            time.sleep(.01)

    def command(self,command):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(2);s.connect(str(self.sock));s.sendall(command.encode()+b'\n');s.shutdown(socket.SHUT_WR)
            out=b''
            while chunk:=s.recv(4096):out+=chunk
        return out

    def query(self):return json.loads(self.command('AT+FLIPDEVICESTATE').splitlines()[0])

    def sar(self):return json.loads(self.command('AT+FLIPSARSTATE').splitlines()[0])

    def memory(self):return json.loads(self.command('AT+FLIPMEMORYSTATE').splitlines()[0])

    def set(self,**values):
        for key,value in values.items():(self.state/key).write_text(f'{value}\n')

    def applied(self,expected):
        self.wait(lambda:self.query()['applied']==expected and self.query()['pending']==0)

    def test_boot_replays_all_four_typed_payloads(self):
        self.start();self.applied([127,0,1,0])
        events=Path(str(self.sock)+'.events').read_text()
        for item in ('139 127 -1','138 0 0','138 1 1','138 2 0'):
            self.assertIn('TEST device request '+item,events)

    def test_sar_follows_call_route_and_returns_to_default(self):
        self.start();self.set(wifi=1,earpiece=1)
        self.wait(lambda:self.sar()['wifi_applied']==0)
        self.command('ATD123;')
        self.wait(lambda:self.sar()['cell_applied']==1 and self.sar()['wifi_applied']==1)
        self.set(earpiece=0)
        self.wait(lambda:self.sar()['cell_applied']==0 and self.sar()['wifi_applied']==0)
        self.set(earpiece=1);self.wait(lambda:self.sar()['cell_applied']==1)
        self.command('ATH')
        self.wait(lambda:self.sar()['cell_applied']==0 and self.sar()['wifi_applied']==0)

    def test_sar_dormant_or_active_bearer_uses_lower_head_profile(self):
        self.start();self.set(wifi=1,earpiece=1);self.command('ATD123;')
        self.wait(lambda:self.sar()['wifi_applied']==1)
        self.command('AT+TESTBEARER=1');self.wait(lambda:self.sar()['wifi_applied']==2)
        self.command('AT+TESTBEARER=0');self.wait(lambda:self.sar()['wifi_applied']==1)
        self.set(gnss=1);self.wait(lambda:self.sar()['cell_applied']==5)
        self.command('ATH');self.wait(lambda:self.sar()['cell_applied']==4)
        self.set(gnss=0);self.wait(lambda:self.sar()['cell_applied']==0)

    def test_sar_wifi_restart_replays_even_when_profile_did_not_change(self):
        self.env['FLIP_TEST_SAR_WIFI_DELAY']='1';self.start();self.set(wifi=1)
        self.wait(lambda:self.sar()['inflight']==1)
        self.set(wifi=1)
        self.wait(lambda:self.sar()['wifi_applied']==0 and self.sar()['inflight']==0)
        events=Path(str(self.sock)+'.events').read_text()
        self.assertGreaterEqual(events.count('TEST Wi-Fi SAR normal'),2)

    def test_sar_wifi_errors_stop_after_bounded_retries(self):
        self.env['FLIP_TEST_SAR_WIFI_ERROR']='1';self.start();self.set(wifi=1)
        events=Path(str(self.sock)+'.events')
        self.wait(lambda:events.read_text().count('TEST Wi-Fi SAR normal')==4)
        time.sleep(.2);self.assertEqual(events.read_text().count('TEST Wi-Fi SAR normal'),4)
        self.assertIn(b'OK',self.command('AT+CSQ'))

    def test_sms_memory_available_is_reported_at_start(self):
        self.start();self.wait(lambda:self.memory()['applied']==1)
        self.assertFalse(self.memory()['blocked'])
        self.assertIn('TEST SMS memory 1',Path(str(self.sock)+'.events').read_text())

    def test_sms_nack_reports_full_then_storage_event_recovers_availability(self):
        self.start();self.wait(lambda:self.memory()['applied']==1)
        inbox=self.root/'inbox';inbox.rmdir();inbox.write_text('blocked')
        self.command('AT+TESTSMS')
        self.wait(lambda:self.memory()['applied']==0)
        events=Path(str(self.sock)+'.events').read_text()
        self.assertIn('TEST SMS ACK rejected',events)
        self.assertIn('TEST SMS memory 0',events)
        inbox.unlink();inbox.mkdir(exist_ok=True);self.set(storage=1)
        self.wait(lambda:self.memory()['applied']==1 and not self.memory()['blocked'])
        events=Path(str(self.sock)+'.events').read_text()
        self.assertLess(events.index('TEST SMS memory 0'),events.rindex('TEST SMS memory 1'))
        self.assertEqual(list(inbox.glob('.memory-check-*')),[])

    def test_storage_fault_retry_recovers_without_any_incoming_sms(self):
        inbox=self.root/'inbox';inbox.write_text('blocked')
        self.env['FLIP_TEST_MEMORY_FAST']='1';self.start()
        self.wait(lambda:self.memory()['applied']==0)
        inbox.unlink();inbox.mkdir()
        self.wait(lambda:self.memory()['applied']==1 and not self.memory()['blocked'])
        self.assertEqual(list(inbox.iterdir()),[])
        def switches():
            return sum(int(line.split(':')[1]) for line in Path(f'/proc/{self.process.pid}/status').read_text().splitlines() if 'ctxt_switches:' in line)
        time.sleep(.1);before=switches();time.sleep(.5)
        self.assertLessEqual(switches()-before,2)  # fault timer is gone after recovery

    def test_second_failure_during_recovery_probe_cannot_clear_or_wedge_full_state(self):
        self.env['FLIP_TEST_MEMORY_DELAY']='1';self.start()
        self.wait(lambda:self.memory()['applied']==1)
        inbox=self.root/'inbox';inbox.rmdir();inbox.write_text('blocked')
        self.command('AT+TESTSMS');self.wait(lambda:self.memory()['probe_inflight']==1)
        self.command('AT+TESTSMS')
        self.wait(lambda:self.memory()['probe_inflight']==0)
        self.assertTrue(self.memory()['blocked']);self.assertEqual(self.memory()['applied'],0)
        self.assertFalse(self.memory()['recovery_pending'])
        inbox.unlink();inbox.mkdir(exist_ok=True);self.set(storage=1)
        self.wait(lambda:self.memory()['applied']==1 and not self.memory()['blocked'])

    def test_failed_availability_report_keeps_recovery_alive_until_acknowledged(self):
        failure=self.root/'memory-failure';failure.write_text('1\n')
        self.env.update(FLIP_TEST_MEMORY_FAIL_FILE=str(failure),FLIP_TEST_MEMORY_FAST='1')
        self.start();events=Path(str(self.sock)+'.events')
        self.wait(lambda:events.read_text().count('TEST SMS memory 1')>=4)
        self.assertTrue(self.memory()['blocked']);self.assertNotEqual(self.memory()['applied'],1)
        failure.unlink()
        self.wait(lambda:self.memory()['applied']==1 and not self.memory()['blocked'])

    def test_screen_off_on_battery_preserves_registration_reject_reports(self):
        self.start();self.set(display=0,charge=0);self.applied([32,0,0,1])
        self.set(display=1);self.applied([127,0,0,0])

    def test_charging_keeps_stock_full_reporting_even_with_screen_off(self):
        self.start();self.set(display=0);self.applied([127,0,1,0])
        self.wait(lambda:self.query()['screen']==0)

    def test_tether_car_and_signal_override_have_distinct_masks(self):
        self.start();self.set(display=0,charge=0,tether=1);self.applied([126,0,0,0])
        self.set(tether=0,car=1);self.applied([126,0,0,1])
        self.set(car=0,**{'always-signal':1});self.applied([33,0,0,1])

    def test_saver_is_its_own_device_state(self):
        self.start();self.set(saver=1);self.applied([127,1,1,0])

    def test_fast_dormancy_respects_vendor_support(self):
        self.env['ro.vendor.mtk_fd_support']='0';self.start()
        self.set(display=0,charge=0);self.applied([32,0,0,0])

    def test_fast_dormancy_carrier_flags_apply_while_charging(self):
        self.env['persist.vendor.fd.screen.off.only']='0';self.env['persist.vendor.fd.on.charge']='1'
        self.start();self.applied([127,0,1,1])

    def test_atomic_rename_and_duplicate_events_do_not_repeat_requests(self):
        self.start();self.set(charge=0)
        temporary=self.state/'temporary';temporary.write_text('0\n');temporary.replace(self.state/'display')
        self.applied([32,0,0,1])
        path=Path(str(self.sock)+'.events');count=path.read_text().count('TEST device request')
        for _ in range(10):self.set(display=0,charge=0)
        self.set(unrelated=1);time.sleep(.15)
        self.assertEqual(path.read_text().count('TEST device request'),count)

    def test_malformed_or_symlink_input_uses_safe_real_sensor_fallback(self):
        self.set(display=0);(self.state/'display').write_text('garbage')
        target=self.root/'target';target.write_text('0\n');(self.state/'charge').symlink_to(target)
        self.start();self.applied([127,0,1,0]);self.assertEqual(target.read_text(),'0\n')

    def test_removed_override_returns_to_defaults_but_malformed_keeps_last_state(self):
        self.start();self.set(display=0,charge=0,car=1);self.applied([126,0,0,1])
        (self.state/'car').unlink();self.applied([32,0,0,1])
        (self.state/'display').write_text('broken');time.sleep(.05);self.applied([32,0,0,1])
        (self.state/'display').unlink();self.applied([127,0,0,0])

    def test_no_idle_polling_after_application(self):
        self.start();self.applied([127,0,1,0]);time.sleep(.2)
        def switches():
            data=Path(f'/proc/{self.process.pid}/status').read_text()
            return sum(int(line.split(':')[1]) for line in data.splitlines() if 'ctxt_switches:' in line)
        before=switches();time.sleep(.5);self.assertLessEqual(switches()-before,2)

    def test_unknown_battery_reports_once_instead_of_silently_disabling_saving(self):
        self.battery.unlink();self.start()
        for value in (0,1,0,1):self.set(display=value);time.sleep(.02)
        events=Path(str(self.sock)+'.events').read_text()
        self.assertEqual(events.count('battery status unavailable'),1)

    def test_modem_restart_discards_backend_caches_for_full_native_replay(self):
        self.start();self.assertEqual(self.command('AT+TESTMODEMRESET'),b'')
        self.assertEqual(self.process.wait(timeout=2),1)
        self.assertIn('fresh backend required',Path(str(self.sock)+'.events').read_text())

    def test_error_retries_are_bounded_without_blocking_calls_or_commands(self):
        self.env['FLIP_TEST_DEVICE_FAIL']='139';self.start(settle=False)
        start=time.monotonic();self.assertIn(b'OK',self.command('AT+CSQ'));self.assertLess(time.monotonic()-start,.5)
        events=Path(str(self.sock)+'.events')
        self.wait(lambda:events.read_text().count('TEST device request 139')==4)
        self.assertEqual(self.query()['pending'],1);self.assertEqual(self.query()['applied'][0],-1)
        time.sleep(.2);self.assertEqual(events.read_text().count('TEST device request 139'),4)

    def test_unsupported_optional_hints_are_reported_and_never_retried(self):
        self.env['FLIP_TEST_DEVICE_UNSUPPORTED']='1';self.start()
        state=self.query();self.assertEqual(state['unsupported_mask'],6)
        self.assertEqual(state['applied'],[127,-1,-1,0]);self.assertEqual(state['pending'],0)
        events=Path(str(self.sock)+'.events');count=events.read_text().count('TEST device request 138')
        self.set(saver=1,charge=0);self.applied([127,-1,-1,0]);time.sleep(.1)
        self.assertEqual(events.read_text().count('TEST device request 138'),count)

    def test_hung_policy_does_not_hold_commands_and_restarts_backend(self):
        self.env['FLIP_TEST_DEVICE_HANG']='139';self.start(settle=False)
        start=time.monotonic();self.assertIn(b'OK',self.command('AT+CSQ'));self.assertLess(time.monotonic()-start,.5)
        self.assertEqual(self.process.wait(timeout=12),1)
        self.assertIn('device-state request timeout',Path(str(self.sock)+'.events').read_text())

    def test_rapid_changes_coalesce_while_callbacks_are_delayed(self):
        self.env['FLIP_TEST_DEVICE_DELAY']='1';self.start(settle=False)
        self.set(charge=0)
        for _ in range(12):self.set(display=1);self.set(display=0)
        self.applied([32,0,0,1])
        events=Path(str(self.sock)+'.events').read_text()
        self.assertLessEqual(events.count('TEST device request 139'),3)
