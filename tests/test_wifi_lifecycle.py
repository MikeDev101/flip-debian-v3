"""Wi-Fi address lifecycle: one owner asks for addresses; a watcher is started and stopped with every supplicant;
nothing left over from an earlier supplicant can act, record a result, or be mistaken for something else.
Commands are mocked (see test_wifi_backend.py); the watcher is a real background process.
python3 -I -m unittest discover -s tests -p test_wifi_lifecycle.py"""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_wifi_backend as base  # noqa: E402

EVENT = base.ROOT / "tools/platform/wifi/flip-wifi-event"


class Lifecycle(unittest.TestCase):
    setUp = base.WifiBackend.setUp
    run_wifi = base.WifiBackend.run_wifi
    connect = base.WifiBackend.connect
    calls = base.WifiBackend.calls
    saved = base.WifiBackend.saved
    watchers = base.WifiBackend.watchers
    stop_watchers = base.WifiBackend.stop_watchers
    clients = base.WifiBackend.clients
    stop_clients = base.WifiBackend.stop_clients
    mine = base.WifiBackend.mine
    stop_everything = base.WifiBackend.stop_everything
    settle = base.WifiBackend.settle
    legacy_store = base.WifiBackend.legacy_store

    def generation(self):
        return (self.root / "run/generation").read_text().strip()

    def event(self, name, generation=None, wait=True):
        env = dict(self.env, FLIP_WIFI_GENERATION=generation or self.generation(), FLIP_WIFI_AFTER_ADDRESS=f"sh {base.SCRIPT} _clock")
        process = subprocess.Popen(["sh", str(EVENT), "wlan0", name], env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return process.wait(timeout=60) if wait else process

    def requests(self):
        return [c for c in self.calls("dhcpcd") if "-w" in c["argv"]]

    def status(self):
        return self.run_wifi("status").stdout.decode()

    def test_one_address_request_per_connection_and_a_watcher_after_it_is_saved(self):
        self.legacy_store(); before = self.store.read_text()
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        self.assertEqual(len(self.requests()), 1)                              # the look-once did not ask a second time
        self.assertEqual(self.requests()[0]["store"], before)                  # the lease came before saving
        watcher = [c for c in self.calls("wpa_cli") if "-a" in c["argv"]]
        self.assertEqual(len(watcher), 1)
        self.assertIn("psk=" + base.KEY, watcher[0]["store"])                  # started only after it was saved
        self.assertEqual(watcher[0]["argv"][:3], ["-B", "-i", "wlan0"])
        self.assertEqual(watcher[0]["argv"][-2:], ["-a", str(EVENT)])
        ping = watcher[0]["argv"].index("-G")                 # no 5 s PING to the supplicant: once a day
        self.assertEqual(watcher[0]["argv"][ping + 1], "86400")
        self.assertEqual(watcher[0]["env"]["FLIP_WIFI_GENERATION"], self.generation())
        self.assertEqual(watcher[0]["std"], ["/dev/null"] * 3)
        self.assertFalse([f for f in watcher[0]["open_files"] if "lock" in f], watcher[0]["open_files"])   # holds no lock of ours
        self.assertEqual(len(self.watchers()), 1)
        self.assertIn("address watcher: running", self.status())
        self.assertEqual([c["argv"][0] for c in self.calls("flip-nitz")][:1], ["--apply"])   # network time follows the address
        self.assertNotIn(base.PASSWORD, json.dumps(self.calls()))

    def test_the_old_watcher_is_gone_before_the_network_can_change(self):
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        first, old_generation = self.watchers(), self.generation()
        self.assertEqual(self.connect("Second").returncode, 0); self.settle()
        second_start = self.calls("wpa_supplicant")[-1]
        self.assertEqual(second_start["watchers_alive"], [])                   # stopped before the new supplicant started
        self.assertEqual(len(self.watchers()), 1); self.assertNotEqual(self.watchers(), first)
        self.assertNotEqual(self.generation(), old_generation)

    def test_failed_lease_restores_the_previous_network_with_its_own_watcher(self):
        self.legacy_store(); before = self.store.read_bytes()
        (self.root / "rc-dhcpcd").write_text("1")
        result = self.connect("HomeNet")
        self.assertEqual(result.returncode, 1); self.assertIn("dhcp failed", result.stdout.decode())
        self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual([c["argv"][-1] for c in self.calls("wpa_supplicant")], [str(self.store) + ".candidate", str(self.store)])
        self.assertEqual(len(self.watchers()), 1)                              # the restored network is looked after
        self.assertFalse(Path(str(self.store) + ".candidate").exists())

    def test_boot_out_of_range_still_gets_an_address_when_a_saved_network_appears(self):
        self.legacy_store()
        (self.root / "status").write_text("wpa_state=SCANNING\n")
        result = self.run_wifi("reconnect")
        self.assertEqual(result.returncode, 1); self.assertIn("no saved network in range yet", result.stdout.decode())
        self.assertEqual(self.requests(), [])
        self.assertEqual(len(self.watchers()), 1)                              # ...but the watcher stays
        (self.root / "status").write_text("wpa_state=COMPLETED\nid=0\n")       # later: the supplicant associates
        self.assertEqual(self.event("CONNECTED"), 0)                           # what the watcher runs
        self.assertEqual(len(self.requests()), 1)
        self.assertTrue((self.root / "run/network").exists())
        deadline = time.monotonic() + 5
        while not self.calls("busybox") and time.monotonic() < deadline: time.sleep(.05)
        self.assertEqual(self.calls("flip-nitz")[0]["argv"][0], "--apply")     # and network time is asked then too
        self.assertEqual(self.event("CONNECTED"), 0)                           # another access point of it: nothing more
        self.assertEqual(len(self.requests()), 1)
        (self.root / "network-name").write_text('"Work"')                      # moved to another saved network (same id reused)
        self.assertEqual(self.event("CONNECTED"), 0)
        self.assertEqual(len(self.requests()), 2)
        self.assertEqual([c["argv"] for c in self.calls("dhcpcd")][-2:], [base.RELEASE, base.REQUEST])   # old address released first

    def test_reconnect_in_range_asks_once(self):
        self.legacy_store()
        self.assertEqual(self.run_wifi("reconnect").returncode, 0); self.settle()
        self.assertEqual(len(self.requests()), 1); self.assertEqual(len(self.watchers()), 1)

    def test_down_stops_everything_and_late_events_can_do_nothing(self):
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        old = self.generation(); asked = len(self.requests())
        self.assertEqual(self.run_wifi("down").returncode, 0)
        self.assertEqual(self.watchers(), [])
        self.assertFalse((self.root / "run/network").exists()); self.assertFalse((self.root / "has-address").exists())
        self.assertIn("address watcher: stopped", self.status())
        self.assertEqual(self.event("CONNECTED", generation=old), 0)           # an event queued before the stop
        self.assertEqual(self.event("ACQUIRE", generation=old), 2)             # a request from the old supplicant
        self.assertEqual(len(self.requests()), asked)
        self.assertFalse((self.root / "run/network").exists())

    def test_an_address_request_in_flight_is_cancelled_before_the_network_changes(self):
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        (self.root / "has-address").unlink(); (self.root / "run/network").unlink(); (self.root / "dhcp-hangs").touch()
        pending = self.event("CONNECTED", wait=False)                          # the watcher's request, server not answering
        deadline = time.monotonic() + 5
        while not (self.root / "run/action").exists() and time.monotonic() < deadline: time.sleep(.05)
        time.sleep(.5)
        started = time.monotonic()
        self.assertEqual(self.run_wifi("down").returncode, 0)
        self.assertLess(time.monotonic() - started, 12)                        # bounded, not the 30 s the server would take
        self.assertNotEqual(pending.wait(timeout=10), 0)
        hanging = subprocess.run(["pgrep", "-f", f"{self.root}/bin/dhcpcd -f"], capture_output=True).stdout.split()
        self.assertEqual(hanging, [])                                          # no orphan request left
        self.assertEqual(self.clients(), [])                                   # (parent or worker: the worker is a grandchild)
        self.assertFalse((self.root / "run/network").exists()); self.assertFalse((self.root / "run/action").exists())
        (self.root / "dhcp-hangs").unlink()
        self.assertEqual(self.connect("HomeNet").returncode, 0)                # and Wi-Fi works again afterwards

    def test_a_result_arriving_after_the_supplicant_was_restarted_is_not_recorded(self):
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        old = self.generation()
        (self.root / "run/network").unlink(); (self.root / "has-address").unlink()
        # The supplicant is restarted while the old request is between "address obtained" and "record it".
        (self.root / "bin/dhcpcd").write_text(f'#!/bin/sh\n'
                                              f'case " $* " in *" -w "*) echo 999 > {self.root}/run/generation; : > {self.root}/has-address ;; esac\nexit 0\n')
        self.assertEqual(self.event("CONNECTED", generation=old), 2)           # the lease itself succeeded: only the
        self.assertTrue((self.root / "has-address").exists())                  # generation makes this result stale
        self.assertFalse((self.root / "run/network").exists())

    def test_only_the_process_it_started_is_ever_stopped(self):
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        watcher = self.watchers()[0]
        bystander = subprocess.Popen(["sleep", "60"])
        self.addCleanup(bystander.wait, timeout=5); self.addCleanup(bystander.kill)
        born = lambda pid: Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()[19]
        (self.root / "run/watcher.id").write_text(f"{bystander.pid} {born(bystander.pid)}\n")       # pid now belongs to something else
        self.assertEqual(self.run_wifi("down").returncode, 0)
        self.assertIsNone(bystander.poll())
        self.assertIn(watcher, self.watchers())                                # (ours was not recorded any more: left alone too)
        (self.root / "run/watcher.id").write_text(f"{watcher} 1\n")            # right name, wrong start time: a reused pid
        self.assertEqual(self.run_wifi("down").returncode, 0)
        self.assertIn(watcher, self.watchers())
        (self.root / "run/watcher.id").write_text(f"{watcher} {born(watcher)}\n")
        self.assertEqual(self.run_wifi("down").returncode, 0)
        self.assertEqual(self.watchers(), [])
        for junk in ("", "abc def\n", "-1 5\n", "1 1\n"):                      # never init, never a group, never garbage
            (self.root / "run/watcher.id").write_text(junk); (self.root / "run/action").write_text(junk)
            self.assertEqual(self.run_wifi("down").returncode, 0)

    def test_a_watcher_that_cannot_start_is_said_and_shown_and_the_connection_still_counts(self):
        (self.root / "watcher-fails").touch()
        result = self.connect("HomeNet")
        self.assertEqual(result.returncode, 0)                                 # connected and saved: that is true
        self.assertIn("ERROR: address watcher not started", result.stdout.decode())
        self.assertIn("address watcher: failed", self.status())
        self.assertEqual(self.watchers(), [])
        self.env["FLIP_WIFI_TEST_FAULT"] = "after-rename"
        self.assertEqual(self.connect("Other").returncode, 3)                  # the partial-save code is not masked by it
        del self.env["FLIP_WIFI_TEST_FAULT"]; (self.root / "watcher-fails").unlink()
        self.assertEqual(self.connect("HomeNet").returncode, 0)
        self.assertIn("address watcher: running", self.status())

    def test_forget_keeps_or_stops_the_watcher_with_the_supplicant(self):
        self.legacy_store(); self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        (self.root / "rc-pkill").write_text("0"); first = self.watchers()
        (self.root / "network-name").write_text('"Old Net"')                   # what the supplicant joins once HomeNet is gone
        self.assertEqual(self.run_wifi("forget", "HomeNet").returncode, 0); self.settle()
        self.assertEqual(len(self.watchers()), 1); self.assertNotEqual(self.watchers(), first)   # restarted on the new list
        # Nobody waits on this restart, and the supplicant may associate before the new watcher listens: the
        # look-once after starting it is what gets the remaining network its address.
        self.assertEqual(len(self.requests()), 2)
        self.assertEqual(self.run_wifi("forget", "Old Net").returncode, 0)
        self.assertEqual(self.watchers(), []); self.assertIn("address watcher: stopped", self.status())


class LeaseClient(Lifecycle):
    """The lease client is dhcpcd: after a lease it forks to the background and stays as the renewer. The stand-in
    does the same (see the stub). One renewer at most, stopped with the network it belongs to; when it cannot be
    stopped, nothing changes."""
    for _name in [n for n in dir(Lifecycle) if n.startswith("test_")]: locals()[_name] = None      # not run twice
    del _name

    def legacy(self, iface="wlan0"):
        """A renewer left running (by a crash, or started by hand), never stopped by whoever started it."""
        subprocess.run([str(self.root / "bin/dhcpcd"), "-4", "-w", iface], env=self.env, check=True, timeout=20)

    def supplicant_starts(self):
        return len(self.calls("wpa_supplicant"))

    def test_one_renewer_through_joins_forget_reconnect_and_none_after_down(self):
        self.legacy_store()
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        first = self.clients(); self.assertEqual(len(first), 1)                # the waiting parent is gone, the renewer stays
        self.assertEqual(self.connect("Second").returncode, 0); self.settle()
        second = self.clients(); self.assertEqual(len(second), 1); self.assertNotEqual(first, second)
        (self.root / "rc-pkill").write_text("0")
        self.assertEqual(self.run_wifi("reconnect").returncode, 0); self.settle()
        self.assertEqual(len(self.clients()), 1)
        self.assertEqual(self.run_wifi("forget", "HomeNet").returncode, 0); self.settle()
        self.assertEqual(len(self.clients()), 1)
        self.assertEqual(self.run_wifi("join", "Second").returncode, 0); self.settle()
        self.assertEqual(len(self.clients()), 1)
        self.assertEqual(self.run_wifi("down").returncode, 0)
        self.assertEqual(self.clients(), []); self.assertFalse((self.root / "has-address").exists())

    def test_renewers_left_by_earlier_versions_are_stopped_and_other_interfaces_are_not_touched(self):
        for _ in range(3): self.legacy()
        self.legacy("usb0")
        old = self.clients(); self.assertEqual(len(old), 4)
        other = [p for p in old if b"usb0" in Path(f"/proc/{p}/cmdline").read_bytes().split(b"\0")]
        self.assertEqual(len(other), 1)
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        now = self.clients()
        self.assertEqual(len(now), 2); self.assertIn(other[0], now)            # ours and the other interface's
        self.assertEqual([p for p in now if p in old], other)
        self.assertEqual(self.run_wifi("down").returncode, 0)
        self.assertEqual(self.clients(), other)

    def test_a_request_that_ran_out_of_time_leaves_no_worker_to_set_an_address_later(self):
        self.env["FLIP_WIFI_DHCP_WAIT"] = "1"; (self.root / "dhcp-slow").write_text("3")
        result = self.connect("HomeNet")
        self.assertEqual(result.returncode, 1); self.assertIn("dhcp failed", result.stdout.decode())
        self.assertEqual(self.clients(), [])
        time.sleep(3.5)                                                        # when the worker would have got its lease
        self.assertFalse((self.root / "has-address").exists()); self.assertEqual(self.clients(), [])
        self.assertFalse(self.store.exists())

    def test_a_watcher_request_that_ran_out_of_time_leaves_no_worker_either(self):
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        (self.root / "network-name").write_text('"Work"')                      # moved to another saved network
        self.env["FLIP_WIFI_DHCP_WAIT"] = "1"; (self.root / "dhcp-slow").write_text("3")
        # `timeout` signals its process group, which reaches a worker that has not detached yet. One that has just
        # left the group (it detaches when it gets its lease) is only stopped because the handler looks for it.
        (self.root / "client-own-session").touch()
        self.assertEqual(self.event("CONNECTED"), 1)                           # nobody but the handler is there to clean up
        self.assertEqual(self.clients(), [])
        time.sleep(3.5)
        self.assertFalse((self.root / "has-address").exists()); self.assertFalse((self.root / "run/network").exists())

    def test_a_renewer_that_ignores_the_polite_signal_is_still_stopped(self):
        (self.root / "client-ignores-term").touch()
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        self.assertEqual(len(self.clients()), 1)
        self.assertEqual(self.run_wifi("down").returncode, 0)
        self.assertEqual(self.clients(), [])

    def refused(self, fault):
        """Connected to HomeNet; then FAULT makes stopping the old address handling impossible."""
        self.legacy_store()
        self.assertEqual(self.connect("HomeNet").returncode, 0); self.settle()
        (self.root / "rc-pkill").write_text("0")                               # its supplicant is running
        before, client, starts = self.store.read_bytes(), self.clients(), self.supplicant_starts()
        fault()
        for command, said in ((lambda: self.connect("Second"), "Wi-Fi left as it was"), (lambda: self.run_wifi("join", "Old Net"), "Wi-Fi left as it was"),
                              (lambda: self.run_wifi("forget", "Old Net"), "network not forgotten"), (lambda: self.run_wifi("reconnect"), "Wi-Fi left as it was")):
            result = command()
            self.assertEqual(result.returncode, 1, result.stdout); self.assertIn(said, result.stdout.decode())
            self.settle()
            self.assertEqual(self.store.read_bytes(), before)                  # saved list untouched
            self.assertEqual(self.supplicant_starts(), starts)                 # the running supplicant was not replaced
            self.assertFalse(Path(str(self.store) + ".candidate").exists())
            self.assertEqual(self.clients(), client)                           # same renewer, same address
            self.assertTrue((self.root / "has-address").exists()); self.assertTrue((self.root / "run/network").exists())
            self.assertIn("address watcher: running", self.status())           # and it is looked after again
        self.assertEqual(len(self.requests()), 1)                              # nothing asked for a second address
        return before

    def test_nothing_changes_when_the_old_renewer_cannot_be_stopped(self):
        self.refused(lambda: self.env.update(FLIP_WIFI_TEST_FAULT="client-survives"))
        self.assertIn("address client not stopped", (self.root / "kmsg").read_text())
        result = self.run_wifi("down")                                         # off is still off, and the leftover is said
        self.assertEqual(result.returncode, 1); self.assertIn("an address client is still running", result.stdout.decode())
        self.assertIn(["-f", "wpa_supplicant.*wlan0"], [c["argv"] for c in self.calls("pkill")])
        del self.env["FLIP_WIFI_TEST_FAULT"]
        self.assertEqual(self.connect("Second").returncode, 0); self.settle()  # recoverable once it can be stopped
        self.assertEqual(len(self.clients()), 1)

    def test_nothing_changes_when_the_old_watcher_or_request_cannot_be_stopped(self):
        self.refused(lambda: self.env.update(FLIP_WIFI_TEST_FAULT="process-survives"))

    def test_nothing_changes_when_the_new_generation_cannot_be_recorded(self):
        self.legacy_store(); before = self.store.read_bytes()
        (self.root / "run").mkdir(); (self.root / "run/generation").mkdir()    # a rename onto it cannot succeed
        result = self.connect("HomeNet")
        self.assertEqual(result.returncode, 1); self.assertIn("Wi-Fi state not writable", result.stdout.decode())
        self.assertEqual(self.store.read_bytes(), before); self.assertEqual(self.supplicant_starts(), 0)
        self.assertEqual(self.requests(), [])

    def test_a_request_still_holding_the_event_lock_refuses_the_change(self):
        import fcntl
        self.legacy_store(); before = self.store.read_bytes()
        (self.root / "run").mkdir(mode=0o700)
        with open(self.root / "run/event.lock", "w") as held:                  # something unknown is mid-request
            fcntl.flock(held, fcntl.LOCK_EX)
            started = time.monotonic(); result = self.connect("HomeNet")
            self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(result.returncode, 1); self.assertIn("Wi-Fi left as it was", result.stdout.decode())
        self.assertEqual(self.store.read_bytes(), before); self.assertEqual(self.supplicant_starts(), 0)


if __name__ == "__main__":
    unittest.main()
