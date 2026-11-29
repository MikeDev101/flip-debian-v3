"""flip-rild emergency-alert wiring: channel activation and durable pages.
  python3 -I tools/telephony/cellbroadcast/patches/test_rild_alerts.py"""
import os
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/"tools/telephony"))
from radio_fixture import wait_for_listener

SOURCES = ["build/tools/flip-rild.c", "tools/telephony/signal/signal_level.c",
           "tools/telephony/signal/data_registration.c", "tools/telephony/sar/wifi_sar.c"]
sys.path.insert(0, str(ROOT / "tools/telephony/cellbroadcast"))


def setUpModule():
    if not (ROOT / "build/tools/rild-cb.h").exists():
        raise unittest.SkipTest("patch 0001-rild-alerts is not applied to this tree")


class Alerts(unittest.TestCase):
    extra = {}

    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-cb-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def start(self, fallback=None, **extra):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-cb-")
        root = Path(self.directory.name)
        self.path, self.channels, self.inbox = root / "radio.sock", root / "cb-channels", root / "alerts"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(root / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(root / "shutting-down"), FLIP_DEVICE_DIR=str(root / "device"),
                   FLIP_CB_CHANNELS=str(self.channels), FLIP_CB_INBOX=str(self.inbox), **extra)
        if fallback:
            default=root/'default-channels';default.write_text(fallback)
            env['FLIP_CB_DEFAULT_CHANNELS']=str(default)
        self.process = subprocess.Popen([self.binary], env=env)
        wait_for_listener(self.process,self.path)

    def tearDown(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        self.directory.cleanup()

    def request(self, text):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(str(self.path))
            s.sendall(text.encode() + b"\n")
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
        return reply.decode()

    def events(self):
        return Path(str(self.path) + ".events").read_text()

    def state(self):
        return json.loads(self.request('AT+FLIPCBSTATE').splitlines()[0])

    def applied(self):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            state=self.state()
            if state['generation']==state['applied'] and not state['running'] and not state['pending']:return state
            time.sleep(.01)
        self.fail(f'channels not applied: {self.state()}')

    def test_automatic_default_then_carrier_change_without_polling(self):
        self.start(fallback='4352 4354\n4370 4379\n')
        self.applied()
        self.assertIn('TEST alert channels 4352-4354/0-255/1 4370-4379/0-255/1',self.events())
        replacement=self.channels.with_suffix('.new');replacement.write_text('919 922\n4370 4379\n')
        os.replace(replacement,self.channels)
        self.applied()
        self.assertIn('TEST alert channels 919-922/0-255/1 4370-4379/0-255/1',self.events())
        count=self.events().count('TEST alert activation')
        time.sleep(.15)
        self.assertEqual(self.events().count('TEST alert activation'),count)

    def test_configuration_waits_for_radio_on_and_replays_after_power_change(self):
        self.start(fallback='4370 4379\n');self.applied()
        self.request('AT+TESTRADIO=0');time.sleep(.05)
        before=self.events().count('TEST alert channels')
        self.channels.write_text('919 922\n');time.sleep(.1)
        self.assertEqual(self.events().count('TEST alert channels'),before)
        self.request('AT+TESTRADIO=1');self.applied()
        self.assertGreater(self.events().count('TEST alert channels'),before)

    def test_error_retries_are_bounded(self):
        self.start(fallback='4370 4379\n',FLIP_TEST_CB_FAIL='90')
        deadline=time.monotonic()+3
        while time.monotonic()<deadline and self.state()['failures']<4:time.sleep(.01)
        self.assertEqual(self.state()['failures'],4)
        count=self.events().count('TEST alert channels');time.sleep(.1)
        self.assertEqual(self.events().count('TEST alert channels'),count)
        self.assertNotIn('TEST alert activation',self.events())

    def test_unready_sms_never_queues_requests_or_restarts_the_backend(self):
        self.start(fallback='4370 4379\n',FLIP_TEST_CB_NOT_READY='1')
        self.assertIn('ERROR SMS modem not ready',self.request('AT+FLIPCB'))
        self.assertNotIn('TEST alert channels',self.events())
        self.assertEqual(self.state()['running'],0)
        self.request('AT+TESTSMSREADY');self.applied()
        self.assertIn('TEST alert activation 0',self.events())

    def test_changes_during_apply_coalesce_and_latest_generation_wins(self):
        self.start(fallback='4370 4379\n',FLIP_TEST_CB_DELAY='1')
        for i in range(10):
            self.channels.write_text(f'{900+i} {900+i}\n');time.sleep(.005)
        self.applied()
        self.assertIn('TEST alert channels 909-909/0-255/1',self.events())
        self.assertLessEqual(self.events().count('TEST alert channels'),3)

    def test_channels_then_activation_in_stock_order(self):
        self.start()
        self.channels.write_text("4370 4379\n4383 4392\n919 922\n")
        self.assertEqual(self.request("AT+FLIPCB"), "+FLIPCB: 3\nOK\n")
        events = self.events()
        self.assertIn("TEST alert channels 4370-4379/0-255/1 4383-4392/0-255/1 919-922/0-255/1", events)
        self.assertLess(events.index("TEST alert channels"), events.index("TEST alert activation 0"))

    def test_missing_or_bad_table_never_touches_the_modem(self):
        self.start()
        self.assertIn("ERROR no alert channel table", self.request("AT+FLIPCB"))
        for bad in ("4370\n", "4379 4370\n", "0 70000\n", "4370 4379 extra\n", "x y\n", "1 2\n" * 65):
            self.channels.write_text(bad)
            self.assertIn("ERROR no alert channel table", self.request("AT+FLIPCB"), bad)
        self.assertNotIn("TEST alert", self.events())

    def test_failed_configuration_is_not_followed_by_activation(self):
        self.start(FLIP_TEST_CB_FAIL="90")
        self.channels.write_text("4370 4379\n")
        self.assertIn("ERROR alert channels 2", self.request("AT+FLIPCB"))
        self.assertNotIn("TEST alert activation", self.events())

    def test_received_page_is_durable_and_decodable(self):
        import alerts
        from test_cb_pdu import fill7, gsm_page
        self.start()
        page = bytes(gsm_page(0x4010, 4370, 0x01, 1, 1, fill7("Synthetic test alert")))
        self.request("AT+TESTCB=" + page.hex())
        self.request("AT+TESTCB=0102")                                   # too short: refused, logged
        files = list(self.inbox.glob("*.cb"))
        self.assertEqual(len(files), 1)
        self.assertEqual(bytes.fromhex(files[0].read_text().strip()), page)
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
        self.assertIn("+FLIPALERT: page stored", self.events())
        self.assertIn("ERROR alert page could not be saved", self.events())
        new = alerts.process(self.inbox, Path(self.directory.name) / "absent.json")
        self.assertEqual([(a["category"], a["text"]) for a in new], [("cmas_presidential_alerts", "Synthetic test alert")])

    def test_multi_page_burst_coalesces_to_one_processor_at_a_time(self):
        from test_cb_pdu import fill7,gsm_page
        with tempfile.TemporaryDirectory() as hold:
            gate=Path(hold)/'gate';gate.touch()
            self.start(FLIP_TEST_CB_GATE=str(gate))
            page=bytes(gsm_page(0x4010,4370,0x01,1,1,fill7('Synthetic test alert')))
            for _ in range(15):self.request('AT+TESTCB='+page.hex())
            self.assertEqual(self.events().count('TEST alert processor started'),1)
            self.assertEqual(len(list(self.inbox.glob('*.cb'))),15)
            gate.unlink();deadline=time.monotonic()+3
            while self.events().count('TEST alert processor started')<2 and time.monotonic()<deadline:time.sleep(.01)
            time.sleep(.05)
            self.assertEqual(self.events().count('TEST alert processor started'),2)


if __name__ == "__main__":
    unittest.main()
