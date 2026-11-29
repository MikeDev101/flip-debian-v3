#!/usr/bin/env python3
"""Black-box tests of flip-mobiled: the real daemon (host build, times divided by TIME_SCALE) asking the real
flip-hookd (host build) to run a fake `flip-data` that records its calls and answers from a script, in a private
directory tree.

    python3 -B tools/platform/mobile-data/test_mobiled.py           (MOBILED_SOURCE=<file> tests another source)
"""
import atexit
import json
import os
import shutil
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
SOURCE = Path(os.environ.get("MOBILED_SOURCE", HERE / "flip-mobiled.c"))
HOOKD = HERE.parents[2] / "build/tools/flip-hookd.c"
SCALE = 100                     # linger 300 ms, stall 3.6 s (fast 600 ms), step bound 3 s, broken-step retry 600 ms
_binary = None

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
root = Path(__file__).resolve().parents[3]          # ROOT/usr/local/sbin/flip-data: hookd passes no environment
args = sys.argv[1:]
with open(root / "calls", "a") as log:
    log.write(" ".join(args) + "\n")
state = root / "run" / "flip-data-default.json"
if args[:2] == ["connect", "default"]:
    sys.stderr.write("flip-data: modem retry count reset for test.apn\n" if args[2] == "0" else "")
    answers = (root / "answers").read_text().splitlines() if (root / "answers").exists() else []
    answer = answers.pop(0) if answers else "ok 10000"
    (root / "answers").write_text("".join(a + "\n" for a in answers))
    if answer.startswith("hang"):
        time.sleep(60)
    if answer.startswith("slow "):
        time.sleep(0.5); answer = answer[5:]
    if answer.startswith("ok"):
        state.write_text(json.dumps({"interface": "ccmni3", "cid": 7, "role": "default"}))
    print(answer)
    sys.exit(0 if answer.startswith("ok") else 1)
if args == ["down", "default"]:
    state.unlink(missing_ok=True)
sys.exit(0)
'''


def binary(name="flip-mobiled"):
    """The host builds of flip-mobiled and flip-hookd, made once."""
    global _binary
    if _binary is None:
        directory = tempfile.mkdtemp(prefix="mobiled-build-")
        atexit.register(shutil.rmtree, directory, True)
        _binary = Path(directory)
        subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", f"-DTIME_SCALE={SCALE}", "-o",
                        str(_binary / "flip-mobiled"), str(SOURCE)], check=True)
        subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(_binary / "flip-hookd"), str(HOOKD)], check=True)
    return _binary / name


class Daemon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for d in ("etc", "run", "run/flip-wifi", "device", "power", "net/ccmni3/statistics"):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        helper = self.root / "usr/local/sbin/flip-data"
        helper.parent.mkdir(parents=True); helper.write_text(FAKE); helper.chmod(0o755)
        self.hookd_out = open(self.root / "hookd.log", "w")
        self.hookd = subprocess.Popen([str(binary("flip-hookd")), str(self.root / "hookd.sock")], stderr=self.hookd_out,
                                      env=dict(os.environ, FLIP_HOOKD_PREFIX=str(self.root), FLIP_HOOKD_UIDS=str(os.getuid())))
        self.addCleanup(lambda: (self.hookd.kill(), self.hookd.wait(), self.hookd_out.close()))
        deadline = time.monotonic() + 5
        while not (self.root / "hookd.sock").exists():
            self.assertLess(time.monotonic(), deadline); time.sleep(0.01)
        self.net(0, 0)
        self.status(reg=1)
        self.put("run/flip-modem.sock.data-retry-reset", "0\n")           # flip-rild makes it at start
        self.proc = None

    def tearDown(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill(); self.proc.wait()

    # inputs ------------------------------------------------------------------------------------------------
    def put(self, path, text):
        path = self.root / path
        temporary = path.with_name("." + path.name + ".new")
        temporary.write_text(text); os.replace(temporary, path)

    def status(self, reg, sim=1, pid=None):
        self.put("run/flip-modem.sock.status", f"{pid or os.getpid()} {sim} {reg} 14 -80 3\n")

    def setting(self, name, value):
        if value is None:
            (self.root / "etc" / name).unlink(missing_ok=True)
        else:
            self.put(f"etc/{name}", f"{value}\n")

    def wifi(self, up):
        if up:
            self.put("run/flip-wifi/network", "0:opaque\n")
        else:
            (self.root / "run/flip-wifi/network").unlink(missing_ok=True)

    def device(self, key, value):
        self.put(f"device/{key}", f"{value}\n")

    def net(self, tx, rx):
        for name, value in (("tx_packets", tx), ("rx_packets", rx)):
            self.put(f"net/ccmni3/statistics/{name}", f"{value}\n")

    def answers(self, *lines):
        (self.root / "answers").write_text("".join(line + "\n" for line in lines))

    # the daemon --------------------------------------------------------------------------------------------
    def start(self):
        env = dict(os.environ, FAKE_ROOT=str(self.root), FLIP_MOBILE_ETC=str(self.root / "etc"),
                   FLIP_MOBILE_STATUS=str(self.root / "run/flip-modem.sock.status"),
                   FLIP_MOBILE_STATE=str(self.root / "run/flip-data-default.json"),
                   FLIP_MOBILE_WIFI=str(self.root / "run/flip-wifi/network"),
                   FLIP_DEVICE_DIR=str(self.root / "device"), FLIP_MOBILE_HOOKD=str(self.root / "hookd.sock"),
                   FLIP_MOBILE_NET=str(self.root / "net"), FLIP_MOBILE_POWER=str(self.root / "power"),
                   FLIP_MOBILE_LOG=str(self.root / "log"), FLIP_MOBILE_REPORT=str(self.root / "run/flip-mobile-data"),
                   FLIP_MOBILE_RESET=str(self.root / "run/flip-modem.sock.data-retry-reset"))
        self.proc = subprocess.Popen([str(binary())], env=env)

    def calls(self):
        path = self.root / "calls"
        return path.read_text().splitlines() if path.exists() else []

    def wait_calls(self, count, timeout=3.0):
        deadline = time.monotonic() + timeout
        while len(self.calls()) < count and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.calls()

    def call(self, n, timeout=3.0):
        """The n-th call (1-based), failing when it never came: a repeated call is not mistaken for a new one."""
        calls = self.wait_calls(n, timeout)
        self.assertGreaterEqual(len(calls), n, calls)
        return calls[n - 1]

    def until(self, predicate, timeout=3.0):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            time.sleep(0.01)
        return predicate()

    def quiet(self, seconds):
        before = list(self.calls()); time.sleep(seconds)
        self.assertEqual(self.calls(), before)

    def up(self):
        return (self.root / "run/flip-data-default.json").exists()

    def helper_log(self):
        return (self.root / "hookd.log").read_text()

    def log(self):
        path = self.root / "log"
        return path.read_text() if path.exists() else ""

    def reported(self):
        path = self.root / "run/flip-mobile-data"
        return path.read_text().strip() if path.exists() else ""

    def says(self, word, timeout=10.0):          # a ceiling: it returns as soon as the word is said (16 suites at once took >3 s)
        self.assertTrue(self.until(lambda: self.reported() == word, timeout), (word, self.reported()))

    # scenarios ---------------------------------------------------------------------------------------------
    def test_without_wifi_the_internet_context_comes_up_once(self):
        self.start()
        self.assertEqual(self.wait_calls(1), ["connect default 0"])
        self.assertTrue(self.until(self.up))
        self.quiet(0.4)

    def test_wifi_with_an_address_needs_no_cellular_context(self):
        self.wifi(True); self.start()
        self.says("wifi")                                               # told at start, before any event
        self.quiet(0.5)

    def test_wifi_back_releases_after_the_linger_and_a_flap_keeps_it(self):
        self.start(); self.wait_calls(1)
        self.wifi(True); time.sleep(0.15); self.wifi(False)           # back within the 300 ms linger
        time.sleep(0.4)
        self.assertNotIn("down default", self.calls())
        self.assertEqual(self.calls()[1:], ["connect default 0"])     # Wi-Fi gone again: the route is ours again
        self.wifi(True); time.sleep(0.1)
        self.status(reg=1)                                            # unrelated events during the linger
        self.device("display", 1); time.sleep(0.1)
        self.assertNotIn("down default", self.calls())                # not before 300 ms
        self.assertEqual(self.call(3), "down default")
        self.assertTrue(self.until(lambda: not self.up()))
        self.quiet(0.4)

    def test_the_switch_airplane_mode_and_roaming_gate(self):
        self.setting("mobile_data", 0); self.start()
        self.quiet(0.3)
        self.setting("mobile_data", 1)
        self.assertEqual(self.wait_calls(1), ["connect default 0"])
        self.setting("mobile_data", 0)
        self.assertEqual(self.call(2), "down default")        # at once: no linger
        self.setting("mobile_data", None)                               # absent: stock default on
        self.assertEqual(self.call(3), "connect default 0")
        self.setting("flight_mode", 1)
        self.assertEqual(self.call(4), "down default")
        self.setting("flight_mode", 0)
        self.wait_calls(5)
        self.status(reg=5)                                              # roaming, Roaming off
        self.assertEqual(self.call(6), "down default")
        self.quiet(0.3)
        self.setting("data_roaming", 1)
        self.assertEqual(self.calls()[6:] if len(self.wait_calls(8)) >= 8 else self.calls(), ["settings", "connect default 0"])

    def test_a_changed_roaming_switch_reaches_the_modem_at_once(self):
        self.start(); self.call(1)
        self.quiet(0.3)                                                 # connect handed the switch over
        self.setting("data_roaming", 1)
        self.assertEqual(self.call(2), "settings")
        self.quiet(0.3)
        self.setting("data_roaming", 0)
        self.assertEqual(self.call(3), "settings")

    def test_no_service_neither_connects_nor_releases(self):
        self.status(reg=2); self.start()
        self.quiet(0.3)
        self.status(reg=1); self.wait_calls(1)
        self.status(reg=2); self.quiet(0.3)
        self.assertTrue(self.up())
        self.status(reg=1, sim=0)                                       # SIM gone: release
        self.assertEqual(self.call(2), "down default")

    def test_failures_follow_the_answered_delay_and_count_retries(self):
        self.answers("retry 50000", "retry 20000", "ok 10000")         # 500 ms, 200 ms (scaled)
        self.start()
        started = time.monotonic()
        self.wait_calls(1)
        self.assertEqual(self.wait_calls(2), ["connect default 0", "connect default 1"])
        self.assertGreater(time.monotonic() - started, 0.45)
        self.assertEqual(self.call(3), "connect default 2")
        self.assertTrue(self.until(lambda: "connected after 2 retries" in self.log()), self.log())
        self.assertTrue(self.until(self.up))

    def test_block_waits_for_a_registration_sim_or_carrier_change(self):
        self.answers("block", "block")
        self.start(); self.wait_calls(1)
        self.quiet(0.5)
        self.status(reg=1, pid=os.getpid() + 1)                         # radio adapter restarted
        self.assertEqual(self.call(2), "connect default 0")
        self.quiet(0.3)
        self.put("etc/carrier.json", "{}")                              # new carrier selection
        self.assertEqual(self.call(3), "connect default 0")

    def test_the_modems_retry_reset_ends_the_wait(self):
        self.answers("block", "retry 6000000", "ok 10000")             # blocked, then a 60 s (scaled) wait
        self.start(); self.call(1)
        self.quiet(0.3)
        self.put("run/flip-modem.sock.data-retry-reset", "1\n")        # URC 3059, published by flip-rild
        self.assertEqual(self.call(2), "connect default 1")            # at once; not a fresh sequence
        self.put("run/flip-modem.sock.data-retry-reset", "2\n")
        self.assertEqual(self.call(3), "connect default 2")
        self.assertTrue(self.until(lambda: "modem retry count reset" in self.helper_log()), self.helper_log())
        self.put("run/flip-modem.sock.data-retry-reset", "3\n")        # nothing pending: nothing to do
        self.quiet(0.3)

    def test_a_retry_reset_during_an_attempt_is_not_lost(self):
        self.answers("slow block", "ok 10000")
        self.start(); self.call(1)                                      # the attempt is still running
        self.put("run/flip-modem.sock.data-retry-reset", "1\n")
        self.assertEqual(self.call(2), "connect default 1")            # applied after the attempt's answer

    def test_a_dropped_context_is_set_up_again_after_the_carrier_delay(self):
        self.answers("ok 50000")                                        # 500 ms after a drop (scaled)
        self.start(); self.wait_calls(1)
        (self.root / "run/flip-data-default.json").unlink()            # URC 1010 -> flip-data reconcile
        time.sleep(0.3)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.call(2), "connect default 0")
        self.assertTrue(self.until(lambda: "dropped" in self.log()), self.log())

    def test_the_hotspot_owns_the_context_while_it_is_on(self):
        self.start(); self.wait_calls(1)
        self.device("tether", 1)
        self.wifi(True); self.setting("mobile_data", 0)
        self.quiet(0.5)
        self.assertTrue(self.up())
        self.device("tether", 0)
        self.assertEqual(self.call(2), "down default")

    def test_data_stall_rereads_then_resets_the_context(self):
        self.device("display", 1)                                       # fast period: 600 ms
        self.start(); self.wait_calls(1)
        self.net(5, 3); time.sleep(0.7)                                 # traffic both ways: healthy
        self.net(30, 3)                                                 # 25 sent, none received
        self.assertEqual(self.call(2, 2.0), "reconcile")
        self.net(60, 3)
        self.assertEqual(self.wait_calls(4, 2.0)[1:], ["reconcile", "down default", "connect default 0"])
        self.assertTrue(self.until(lambda: "data stall" in self.log()), self.log())

    def test_received_packets_end_a_suspected_stall(self):
        self.device("display", 1)
        self.start(); self.wait_calls(1)
        time.sleep(0.7); self.net(30, 0)
        self.wait_calls(2, 2.0)
        self.net(60, 9)                                                 # replies came back
        self.quiet(1.4)
        self.net(90, 9)                                                 # a new stall starts over at step 1
        self.assertEqual(self.call(3, 2.0), "reconcile")

    def test_a_hung_step_is_stopped_and_retried(self):
        self.answers("hang", "ok 10000")
        self.start()
        self.assertEqual(self.wait_calls(2, 6.0), ["connect default 0", "connect default 1"])
        self.assertTrue(self.until(lambda: "hung" in self.log()), self.log())

    def test_terminate_stops_a_running_step(self):
        self.answers("hang")
        self.start(); self.wait_calls(1)
        self.proc.send_signal(signal.SIGTERM)
        self.assertEqual(self.proc.wait(timeout=2), 0)
        helper = str(self.root / "usr/local/sbin/flip-data")                # hookd ends the step when we hang up
        self.assertTrue(self.until(lambda: not subprocess.run(["pgrep", "-f", helper], capture_output=True).stdout, 4.0))

    def test_what_settings_is_told(self):
        # the helper's cause is the effective one (flip-data keeps the network's last answer per SIM selection)
        self.answers("retry 30000 33", "block 33", "block 33", "block", "ok 10000")
        self.put("etc/carrier.json", '{"sim_fingerprint": "a"}')
        self.start()
        self.says("no-plan")                                            # ESM #33: the line has no data
        self.call(2); self.says("no-plan")                              # still no plan, no more retries
        self.status(reg=1, pid=os.getpid() + 1)                         # a change: try again
        self.call(3); self.says("no-plan")                              # a local refusal: the kept #33
        self.put("etc/carrier.json", '{"sim_fingerprint": "b"}')        # another SIM: nothing kept for it
        self.call(4); self.says("unavailable")
        self.put("etc/carrier.json", "{}"); self.call(5); self.says("connected")
        self.wifi(True); self.says("wifi")
        self.wifi(False); self.status(reg=2, pid=os.getpid() + 1); self.says("no-service")
        self.status(reg=1, pid=os.getpid() + 1)
        self.setting("mobile_data", 0); self.says("off")
        self.setting("flight_mode", 1); self.setting("mobile_data", 1); self.says("airplane")
        self.setting("flight_mode", 0); self.status(reg=5, pid=os.getpid() + 1); self.says("roaming")
        self.device("tether", 1); self.status(reg=1, pid=os.getpid() + 1); self.says("hotspot")

    def test_after_airplane_mode_settings_says_what_the_helper_kept(self):
        # Handset 2026-11-19 (US Mobile): #33 with never-retry, then airplane on and off; the new attempt got the
        # modem's own throttle ("AT+EAPNACT CAUSE: FFFF"). flip-data answers with the kept #33 for the same SIM
        # (tools/platform/mobile-data/test_data_verdict.py), so Settings and the hotspot both say "No data plan".
        self.answers("block 33", "block 33", "block 65535")
        self.put("etc/carrier.json", '{"sim_fingerprint": "a"}')
        self.start(); self.says("no-plan")
        self.setting("flight_mode", 1); self.says("airplane")
        self.setting("flight_mode", 0)
        self.assertEqual(self.call(2), "connect default 0")     # a fresh sequence: flip-data resets the modem count
        self.says("no-plan"); self.quiet(0.3)
        self.put("etc/carrier.json", '{"sim_fingerprint": "b"}')        # another SIM: the helper kept nothing
        self.call(3); self.says("unavailable")

    def test_a_success_ends_the_verdict(self):
        self.answers("block 33", "ok 10000", "block 65535")
        self.start(); self.says("no-plan")
        self.status(reg=1, pid=os.getpid() + 1); self.says("connected")
        (self.root / "run/flip-data-default.json").unlink()             # dropped; the next attempt is refused locally
        self.call(3); self.says("unavailable")

    def test_the_steps_own_lines_reach_the_log(self):
        """flip-data's own lines go to flip-hookd's log (on the phone, android-shim's, beside this daemon's)."""
        self.answers("block 33")
        self.start(); self.call(1)
        self.assertTrue(self.until(lambda: "flip-data: modem retry count reset for test.apn" in self.helper_log()), self.helper_log())

    def test_directories_created_later_are_watched(self):
        (self.root / "run/flip-wifi").rmdir()
        self.start(); self.wait_calls(1)
        (self.root / "run/flip-wifi").mkdir(); time.sleep(0.05)
        self.wifi(True)
        self.assertEqual(self.call(2), "down default")

    def switches(self):
        status = Path(f"/proc/{self.proc.pid}/status").read_text().splitlines()
        return int(next(l for l in status if l.startswith("voluntary_ctxt_switches")).split()[1])

    def test_no_wakeups_while_wifi_carries_the_traffic(self):
        self.wifi(True); self.start(); time.sleep(0.3)
        before = self.switches(); time.sleep(1.0)
        self.assertLessEqual(self.switches() - before, 1)

    def test_other_files_beside_its_inputs_never_wake_it(self):
        # Handset A9 (2026-11-19): 536 wakes in 600 s idle, because every write anywhere in /run (and /etc/flip, the
        # device directory) woke it. Other daemons' files are replaced and rewritten here 500 times; one real
        # input change follows and is still seen.
        self.wifi(True); self.start(); self.says("wifi"); time.sleep(0.2)
        before = self.switches()
        for n in range(100):
            self.put("run/flip-other.status", f"{n}\n")                 # replaced by rename, as the radio's snapshot
            for name in ("run/flip-other.status", "etc/other_setting", "device/other", "run/flip-wifi/other"):
                (self.root / name).write_text(f"{n}\n")                   # rewritten in place
        time.sleep(0.3)
        self.assertLessEqual(self.switches() - before, 2)
        self.wifi(False)                                                 # an input: Wi-Fi lost its address
        self.assertEqual(self.call(1), "connect default 0")

    def test_inputs_replaced_removed_and_created_are_followed(self):
        self.setting("mobile_data", 0); self.start(); self.says("off")
        for value in (1, 0, 1):                                          # replaced by rename, each time a new inode
            self.setting("mobile_data", value); self.says("connected" if value else "off")
        (self.root / "etc/mobile_data").write_text("0\n"); self.says("off")   # rewritten in place
        self.setting("mobile_data", None); self.says("connected")       # removed: the stock default (on)
        self.setting("mobile_data", 0); self.says("off")                 # created again


if __name__ == "__main__":
    unittest.main()
