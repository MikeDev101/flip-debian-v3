"""Host tests for flip-sim-watch with a fake modem behind a real UNIX socket
(same one-command-per-connection protocol as flip-modemd).

usage: python3 -I tools/telephony/test_flip_sim_watch.py
"""
import importlib.machinery
import json
import os
import pathlib
import socket
import tempfile
import threading
import time
import unittest

H = pathlib.Path(__file__).resolve().parent
W = pathlib.Path(tempfile.mkdtemp())
os.environ.update(
    FLIP_MODEM_SOCK=str(W / "modem.sock"), FLIP_SIM_STATUS=str(W / "sim.json"),
    FLIP_SIM_PID=str(W / "pid"), FLIP_SIM_LOCK=str(W / "lock"), FLIP_MODEM_LOCK=str(W / "modem.lock"),
    FLIP_SIM_LOG=str(W / "log"), FLIP_SIM_READY_WAIT="3", FLIP_SIM_BACKOFF="30", FLIP_SIM_LOCK_WAIT="1",
    FLIP_CARRIER_JSON=str(W / "carrier.json"),
    FLIP_CARRIER_CMD="echo carrier >> %s/calls; exit $(cat %s/carrier_rc 2>/dev/null || echo 0)" % (W, W),
    FLIP_CARRIER_PACK_CMD="echo pack >> %s/calls; exit $(cat %s/pack_rc 2>/dev/null || echo 0)" % (W, W))
sw = importlib.machinery.SourceFileLoader("simwatch", str(H / "flip-sim-watch")).load_module()


class FakeModem:
    def __init__(self):
        self.cpin = "+CPIN: READY"
        self.imsi = "311480123456789"
        self.iccid_hex = "98101400000000000000"
        self.cops = 0
        self.sent = []
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            os.unlink(os.environ["FLIP_MODEM_SOCK"])
        except OSError:
            pass
        self.srv.bind(os.environ["FLIP_MODEM_SOCK"])
        self.srv.listen(8)
        threading.Thread(target=self.serve, daemon=True).start()

    def reply(self, cmd):
        self.sent.append(cmd)
        if cmd == "AT+CPIN?":
            return self.cpin if self.cpin.startswith("+CME") else self.cpin + "\nOK"
        if cmd == "AT+CIMI":
            return (self.imsi + "\nOK") if self.imsi else "+CME ERROR: 10"
        if cmd.startswith("AT+CRSM=176,12258"):
            return '+CRSM: 144,0,"%s"\nOK' % self.iccid_hex
        if cmd == "AT+COPS?":
            return "+COPS: %d\nOK" % self.cops
        if cmd == "AT+COPS=0":
            self.cops = 0
        return "OK"

    def serve(self):
        while True:
            c, _ = self.srv.accept()
            with c:
                data = b""
                while not data.endswith(b"\n"):
                    part = c.recv(1024)
                    if not part:
                        break
                    data += part
                c.sendall((self.reply(data.decode().strip()) + "\n").encode())


M = FakeModem()
ORIG_UP = sw.modem_up_running


def calls():
    p = W / "calls"
    return p.read_text().split() if p.exists() else []


def status():
    return json.loads((W / "sim.json").read_text())


class SimWatch(unittest.TestCase):
    def setUp(self):
        for f in ("calls", "carrier_rc", "pack_rc"):
            (W / f).unlink(missing_ok=True)
        M.cpin, M.imsi, M.iccid_hex, M.cops = "+CPIN: READY", "311480123456789", "98101400000000000000", 0
        (W / "carrier.json").write_text(json.dumps({"carrier": "US Mobile", "carrier_id": 2641, "profiles": {
            "default": {"apn": "vzwinternet", "type": "default,supl"},
            "ims": {"apn": "VZWIMS", "type": "ims,ia"}, "mms": {"apn": "VZWAPP", "type": "mms"}}}))
        self.st = {}

    def test_new_sim_runs_pack_then_apns_once(self):
        sw.step(self.st)
        self.assertEqual(calls(), ["pack", "carrier"])
        s = status()
        self.assertEqual((s["state"], s["carrier"], s["attach_apn"], s["mccmnc"]), ("ready", "US Mobile", "VZWIMS", "311480"))
        sw.step(self.st)
        sw.step(self.st)
        self.assertEqual(calls(), ["pack", "carrier"], "same SIM is not reconfigured")

    def test_swap_reconfigures(self):
        sw.step(self.st)
        M.imsi, M.iccid_hex = "310260987654321", "98014400000000000001"
        sw.step(self.st)
        self.assertEqual(calls(), ["pack", "carrier", "pack", "carrier"])

    def test_remove_and_reinsert_same_sim_reapplies(self):
        sw.step(self.st)
        M.cpin = "+CME ERROR: 10"
        sw.step(self.st)
        self.assertEqual(status()["state"], "no-sim")
        M.cpin = "+CPIN: READY"
        sw.step(self.st)
        self.assertEqual(calls(), ["pack", "carrier", "pack", "carrier"])

    def test_pin_locked_sim_is_reported_never_touched(self):
        M.cpin = "+CPIN: SIM PIN"
        sw.step(self.st)
        self.assertEqual(status()["state"], "pin")
        self.assertEqual(calls(), [])
        self.assertFalse([c for c in M.sent if c.startswith("AT+CPIN=")])
        M.cpin = "+CPIN: SIM PUK"
        sw.step(self.st)
        self.assertEqual(status()["state"], "puk")

    def test_failure_backs_off_then_kick_retries(self):
        (W / "carrier_rc").write_text("1")
        sw.step(self.st)
        s = status()
        self.assertEqual((s["state"], s["attempt"], s["retry_in"]), ("retrying", 1, 30))
        sw.step(self.st)
        self.assertEqual(calls().count("carrier"), 1, "waits for backoff")
        (W / "carrier_rc").write_text("0")
        sw.kicked = True                    # SIM URC arrived
        sw.step(self.st)
        self.assertEqual(calls().count("carrier"), 2)
        self.assertEqual(status()["state"], "ready")

    def test_backoff_doubles_and_caps(self):
        (W / "carrier_rc").write_text("1")
        delays = []
        for _ in range(8):
            self.st["next"] = 0
            sw.step(self.st)
            delays.append(status()["retry_in"])
        self.assertEqual(delays, [30, 60, 120, 240, 480, 600, 600, 600])

    def test_a_jump_of_the_system_clock_neither_fires_nor_freezes_the_retry(self):
        from unittest import mock
        (W / "carrier_rc").write_text("1")
        sw.step(self.st)                                         # fails: retry in 30 s
        tried = calls().count("carrier")
        wall, mono = time.time(), time.monotonic()
        with mock.patch.object(sw.time, "time", lambda: wall + 16 * 365 * 86400):   # network sets the clock: 2010 -> 2026
            sw.step(self.st)
        self.assertEqual(calls().count("carrier"), tried)        # not due yet: the jump must not fire it
        with mock.patch.object(sw.time, "time", lambda: wall - 16 * 365 * 86400), \
             mock.patch.object(sw.time, "monotonic", lambda: mono + 31):             # clock moved back, 31 s really passed
            sw.step(self.st)
        self.assertEqual(calls().count("carrier"), tried + 1)    # due: a clock set backwards must not freeze it

    def test_pack_failure_still_configures_apns(self):
        (W / "pack_rc").write_text("6")
        sw.step(self.st)
        s = status()
        self.assertEqual(s["state"], "ready")
        self.assertEqual(s["note"], "modem kept old SBP")

    def test_manual_network_selection_is_reset_to_automatic(self):
        M.cops = 1
        sw.step(self.st)
        self.assertIn("AT+COPS=0", M.sent)

    def test_waits_while_flip_modem_up_holds_its_lock(self):
        import fcntl
        with open(os.environ["FLIP_MODEM_LOCK"], "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            sw.step(self.st)
            self.assertEqual(calls(), [])
            fcntl.flock(lk, fcntl.LOCK_UN)
        sw.step(self.st)
        self.assertEqual(calls(), ["pack", "carrier"])

    def test_carrier_step_holds_flip_modem_lock(self):
        import fcntl
        probe = W / "probe.sh"
        probe.write_text("#!/bin/sh\nflock -n %s true && echo free >> %s/calls || echo held >> %s/calls\n"
                         % (os.environ["FLIP_MODEM_LOCK"], W, W))
        probe.chmod(0o755)
        saved = sw.CARRIER
        sw.CARRIER = str(probe)
        try:
            sw.step(self.st)
        finally:
            sw.CARRIER = saved
        self.assertEqual(calls(), ["pack", "held"], "lock held while flip-carrier runs")
        with open(os.environ["FLIP_MODEM_LOCK"]) as lk:      # and released afterwards
            fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_lock_contention_is_a_retry_not_a_crash(self):
        import fcntl, subprocess
        holder = subprocess.Popen(["flock", os.environ["FLIP_MODEM_LOCK"], "sleep", "3"])
        time.sleep(0.3)
        try:
            # pack step runs, carrier step cannot get the lock within 1 s
            self.st = {}
            sw.modem_up_running = lambda: False
            sw.step(self.st)
            s = status()
            self.assertEqual((s["state"], s["error"]), ("retrying", "flip-modem busy (lock held)"))
            self.assertNotIn("carrier", calls())
        finally:
            holder.wait()
            sw.modem_up_running = ORIG_UP

    def test_event_triggered_once_mode_keeps_state(self):
        os.environ["FLIP_SIM_STATE"] = str(W / "state.json")
        (W / "state.json").unlink(missing_ok=True)
        import sys as _s
        for _ in range(2):
            _s.argv = ["flip-sim-watch", "once"]
            sw.main()
        self.assertEqual(calls(), ["pack", "carrier"], "same SIM over two URC events: configured once")
        M.imsi, M.iccid_hex = "310260987654321", "98014400000000000001"
        _s.argv = ["flip-sim-watch", "once"]
        sw.main()
        self.assertEqual(calls(), ["pack", "carrier", "pack", "carrier"], "swap on next event")

    def test_modem_down_then_up_reapplies(self):
        sw.step(self.st)
        saved = os.environ["FLIP_MODEM_SOCK"]
        sw.SOCK = str(W / "nope.sock")
        sw.step(self.st)
        self.assertEqual(status()["state"], "no-modem")
        sw.SOCK = saved
        sw.step(self.st)
        self.assertEqual(calls(), ["pack", "carrier", "pack", "carrier"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
