#!/usr/bin/python3 -B
"""Host tests for flip-hotspotd with real processes and real pollable endpoints: the daemon built from source, the
patched flip-hotspot CLI and every one-shot step as subprocesses, fake hostapd (real control socket, real events)
and fake dnsmasq (real signals), data-context files the daemon watches with inotify, wake-lock files. The network,
radio and firewall are the fake machine of test_flip_hotspot.py kept in a file (harness.py). Unprivileged.

    python3 -B tools/platform/hotspot-native/test_hotspotd.py
HOTSPOTD_BINARY=path runs the suite against a prebuilt binary (the bounds tests still build from source).
HOTSPOTD_SOURCE=path / HOTSPOT_PY=path test other copies of flip-hotspotd.c / the patched flip_hotspot.py
(mutate_native.py)."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness as H  # noqa: E402

SOURCE = Path(os.environ.get("HOTSPOTD_SOURCE", HERE / "flip-hotspotd.c"))
BINARY = os.environ.get("HOTSPOTD_BINARY")
FAST = {"MINUTE_MS": 200, "NO_UPSTREAM_MS": 800, "ENTITLEMENT_RECHECK_S": 1}     # 5 min = 1 s, and so on
RIGS = 0
A, B, C = "02:aa:bb:cc:dd:01", "02:aa:bb:cc:dd:02", "02:aa:bb:cc:dd:03"
MOVED = {"interface": "ccmni3", "table": 30008, "addresses": ["10.1.1.1/32"], "dns": ["10.1.1.53"]}


def setUpModule():
    global WORK, TREE, TESTS, DAEMON, BOUNDS, ATOMIC
    WORK = H.scratch("hd")
    # hostapd's control socket is <rig>/run/hostapd/ap0 and must fit in sun_path (108 bytes)
    if len(WORK.name) + len("/r999/run/hostapd/ap0") >= 108:
        raise RuntimeError("TMPDIR too deep for unix socket paths: %s" % WORK.name)
    TREE = H.make_tree(Path(WORK.name) / "tree").parents[2]
    if os.environ.get("HOTSPOT_PY"):                    # the mutation pass: another copy of the patched tool
        (TREE / "tools/platform/hotspot/flip_hotspot.py").write_text(Path(os.environ["HOTSPOT_PY"]).read_text())
    TESTS = H.load_tests(TREE)
    DAEMON = Path(WORK.name) / "flip-hotspotd"
    if BINARY:                                          # a prebuilt binary, e.g. the ARM build through qemu-user
        DAEMON.write_bytes(Path(BINARY).read_bytes())
        DAEMON.chmod(0o755)
    else:
        H.build_daemon(DAEMON, SOURCE)
    (Path(WORK.name) / "bounds").mkdir()
    BOUNDS = H.build_daemon(Path(WORK.name) / "bounds" / "flip-hotspotd", SOURCE, scale=100)
    ATOMIC = H.build_atomic(Path(WORK.name) / "atomic.so")


def tearDownModule():
    WORK.cleanup()


class Case(unittest.TestCase):
    def rig(self, carrier=None, daemon=None, time_ms=FAST, auto_off=False, **machine):
        """auto_off=False sets "Never", so tests that are not about auto-off are not ended by it."""
        global RIGS
        RIGS += 1                                    # short: hostapd's socket path must fit in sun_path (108)
        directory = Path(WORK.name) / ("r%d" % RIGS)
        rig = H.Rig(TREE, daemon or DAEMON, ATOMIC, directory, carrier or TESTS.TMO, time_ms=time_ms, **machine)
        self.rigs = getattr(self, "rigs", []) + [rig]
        self.addCleanup(rig.kill_everything)
        if not auto_off:
            self.assertEqual(rig.cli("set", "auto-off", "0"), (0, ""))
        return rig

    def start(self, rig):
        self.assertEqual(rig.cli("start"), (0, ""))
        self.assertEqual(rig.status()["state"], "on")
        return rig.daemon_pid()

    def off(self, rig, timeout=5.0):
        self.assertTrue(H.wait(lambda: not rig.alive(), timeout), "still on")
        return rig.status()

    def settled(self, rig):
        """No transition running: every wake_lock write has its wake_unlock (the after-start check is over)."""
        count = lambda name: (rig.dir / "power" / name).read_text().count("flip-hotspotd")  # noqa: E731
        self.assertTrue(H.wait(lambda: count("wake_lock") == count("wake_unlock")))

    def clean(self, rig):
        self.assertEqual(rig.leftovers(), [])


# ---------------------------------------------------------------------------------------------- lifecycle
class Lifecycle(Case):
    def test_start_runs_the_steps_owns_the_processes_and_stop_cleans(self):
        rig = self.rig()
        daemon = self.start(rig)
        hostapd, dnsmasq = rig.fake_pids("hostapd"), rig.fake_pids("dnsmasq")
        self.assertEqual((len(hostapd), len(dnsmasq)), (1, 1))
        for pid in hostapd + dnsmasq:                                      # its children, nobody else's
            self.assertEqual(int(Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[1]), daemon)
        order = [e for e in rig.machine()["log"] if e[0] in ("bearer", "radio") or e[:2] == ("flip-wifi", "down")]
        self.assertEqual(order, [("bearer", "dun", "pcweb.tmobile.com"), ("flip-wifi", "down"), ("radio", "ap")])
        self.assertIn("--interface=ap0", rig.fake_file("dnsmasq.argv"))
        self.assertEqual((rig.dir / "device" / "tether").read_text(), "1\n")
        rig.hostapd("join " + A.upper())
        self.assertEqual(H.wait(lambda: rig.read("devices")), A + "\n")
        self.assertEqual(rig.status()["devices"], "1")
        self.assertEqual(rig.cli("stop"), (0, ""))
        status = rig.status()
        self.assertEqual((status["state"], status["reason"]), ("off", "stopped"))
        self.clean(rig)
        self.assertEqual((rig.dir / "device" / "tether").read_text(), "0\n")
        machine = rig.machine()
        self.assertEqual((machine["wifi_on"], machine["reconnects"]), (True, 1))
        locks, unlocks = ((rig.dir / "power" / n).read_text().count("flip-hotspotd") for n in ("wake_lock", "wake_unlock"))
        self.assertEqual(locks, unlocks)
        self.assertGreaterEqual(locks, 2)                                  # held for the start and for the stop
        self.assertFalse(rig.read("supervisor.pid"))

    def test_a_refused_start_changes_nothing(self):
        rig = self.rig(sim=0)
        self.assertEqual(rig.cli("start"), (1, "no-sim\n"))
        self.assertFalse(rig.alive())
        self.assertEqual(rig.status()["reason"], "no-sim")
        self.clean(rig)
        self.assertEqual(rig.fake_file("procs"), "")                       # hostapd never started
        self.assertNotIn(("flip-wifi", "down"), rig.machine()["log"])

    def test_every_start_failure_unwinds(self):
        cases = (({"hostapd": "fail"}, {}, "access-point"), ({"dnsmasq": "fail"}, {}, "addresses"),
                 ({}, {"faults": {"iptables"}}, "addresses"), ({}, {"faults": {"radio"}}, "radio"),
                 ({}, {"faults": {"bearer-dun"}}, "no-data"),
                 ({}, {"bearers": {"default": TESTS.DEFAULT_V4, "dun": TESTS.V6}}, "ipv6-only"))
        for modes, machine, reason in cases:
            rig = self.rig(**machine)
            for program, mode in modes.items():
                rig.mode(program, mode)
            self.assertEqual(rig.cli("start"), (1, reason + "\n"), (modes, machine))
            self.assertFalse(rig.alive())
            self.clean(rig)
            self.assertTrue(rig.machine()["wifi_on"], reason)

    def test_an_access_point_that_never_comes_up_is_bounded(self):
        rig = self.rig(daemon=BOUNDS)                                       # ready bound 10 s / 100
        rig.mode("hostapd", "never")
        began = time.monotonic()
        self.assertEqual(rig.cli("start"), (1, "access-point\n"))
        self.assertLess(time.monotonic() - began, 5)
        self.clean(rig)

    def test_a_device_that_joined_before_the_attach_is_counted(self):
        rig = self.rig()
        rig.mode("hostapd", "busy")                                           # enabled, one device, nobody attached
        self.start(rig)
        self.assertEqual(rig.read("devices"), "02:aa:bb:cc:dd:99\n")

    def test_a_stale_control_socket_does_not_block_a_start(self):
        import socket
        rig = self.rig()
        (rig.dir / "run" / "hostapd").mkdir(mode=0o700)
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as stale:      # left by a crash
            stale.bind(str(rig.dir / "run" / "hostapd" / "ap0"))
        self.start(rig)

    def test_a_late_control_socket_is_found_by_its_event(self):
        rig = self.rig()
        rig.mode("hostapd", "late")
        self.start(rig)
        rig.hostapd("join " + A)
        self.assertEqual(H.wait(lambda: rig.read("devices")), A + "\n")


# ---------------------------------------------------------------------------------------------- events
class Events(Case):
    def test_auto_off_counts_from_the_last_device_leaving(self):
        rig = self.rig(auto_off=True)                                      # auto-off 5 "minutes" = 1 s
        self.start(rig)
        rig.hostapd("join " + A)
        H.wait(lambda: rig.read("devices"))
        time.sleep(1.4)
        self.assertTrue(rig.alive())                                        # a device: no deadline
        rig.hostapd("join " + B)
        rig.hostapd("leave " + A)
        time.sleep(1.2)
        self.assertTrue(rig.alive())                                        # one device left
        rig.hostapd("leave " + B)
        left = time.monotonic()
        time.sleep(0.5)
        rig.hostapd("leave " + C)                                           # unknown device: moves nothing
        rig.hostapd("leave " + B)                                           # repeated: moves nothing
        status = self.off(rig, 3)
        self.assertLess(time.monotonic() - left, 1.45)
        self.assertGreaterEqual(time.monotonic() - left, 0.95)
        self.assertEqual((status["state"], status["reason"]), ("off", "idle"))
        self.clean(rig)

    def test_never_means_never_and_no_entitlement_means_no_recheck(self):
        rig = self.rig()                                                    # "Never"; T-Mobile: no entitlement
        self.start(rig)
        time.sleep(2)
        self.assertTrue(rig.alive())
        self.assertEqual(rig.machine()["http_calls"], [])

    def test_station_events_are_parsed_strictly_and_bounded(self):
        rig = self.rig()
        daemon = self.start(rig)
        for bad in ("<3>AP-STA-CONNECTED 02:aa:bb", "<3>AP-STA-CONNECTED-X 02:aa:bb:cc:dd:ee",
                    "<3>AP-STA-CONNECTED 02:aa:bb:cc:dd:eeff", "<3>AP-STA-CONNECTED zz:aa:bb:cc:dd:ee",
                    "<3>AP-DISABLEDX", "<3>CTRL-EVENT-TERMINATINGX", "<3>WPS-PBC-ACTIVE", "<2>AP-ENABLEDX"):
            rig.hostapd("raw " + bad)
        rig.hostapd("raw <3>AP-STA-CONNECTED 02:AA:BB:CC:DD:0A p2p_dev_addr=02:aa:bb:cc:dd:0b")
        rig.hostapd("raw <3>AP-STA-CONNECTED 02:aa:bb:cc:dd:0a")                 # the same device again
        self.assertEqual(H.wait(lambda: rig.read("devices")), "02:aa:bb:cc:dd:0a\n")
        time.sleep(0.2)
        self.assertEqual((rig.read("devices"), rig.alive()), ("02:aa:bb:cc:dd:0a\n", True))
        rss = memory(daemon)["VmRSS"]
        for n in range(40):
            rig.hostapd("join 02:00:00:00:00:%02x" % n)
        kept = "".join("02:00:00:00:00:%02x\n" % n for n in range(31)) + "02:aa:bb:cc:dd:0a\n"
        self.assertEqual(H.wait(lambda: rig.read("devices") == kept), True)
        time.sleep(0.3)
        self.assertEqual(rig.read("devices"), kept)                          # bounded: the first 32, never more
        self.assertLessEqual(memory(daemon)["VmRSS"], rss + 8)
        for n in range(40):
            rig.hostapd("leave 02:00:00:00:00:%02x" % n)
        rig.hostapd("leave 02:aa:bb:cc:dd:0a")
        self.assertEqual(H.wait(lambda: rig.read("devices") == ""), True)
        rig.hostapd("join " + A)                                              # still tracking correctly
        self.assertEqual(H.wait(lambda: rig.read("devices")), A + "\n")
        self.assertTrue(rig.alive() and rig.fake_pids("hostapd") and rig.fake_pids("dnsmasq"))

    def test_access_point_failures_take_everything_down(self):
        for trigger in ("exit 3", "disable", "terminate", "dnsmasq"):
            rig = self.rig()
            self.start(rig)
            if trigger == "dnsmasq":
                os.kill(rig.fake_pids("dnsmasq")[0], signal.SIGKILL)
            else:
                rig.hostapd(trigger)
            status = self.off(rig, 3)
            self.assertEqual((status["state"], status["reason"]), ("off", "failed"), trigger)
            self.clean(rig)

    def test_a_settings_change_restarts_hostapd_and_stations_still_arrive(self):
        rig = self.rig()
        self.start(rig)
        old_hostapd, dnsmasq = rig.fake_pids("hostapd"), rig.fake_pids("dnsmasq")
        rig.hostapd("join " + A)
        H.wait(lambda: rig.read("devices"))
        self.assertEqual(rig.cli("set", "name", stdin="Kitchen\n"), (0, ""))
        self.assertTrue(H.wait(lambda: rig.fake_pids("hostapd") and rig.fake_pids("hostapd") != old_hostapd))
        ssid = "ssid2=" + "Kitchen".encode().hex() + "\n"   # the new hostapd writes what it read just after it starts
        self.assertTrue(H.wait(lambda: ssid in rig.fake_file("hostapd.conf.seen")), rig.fake_file("hostapd.conf.seen"))
        self.assertIn("channel=6\n", rig.fake_file("hostapd.conf.seen"))     # same channel as at start
        self.assertEqual(H.wait(lambda: rig.read("devices") == ""), True)   # stock: every device disconnected
        H.wait(lambda: Path(rig.dir / "fake" / "hostapd.cmd").exists())
        time.sleep(0.2)
        rig.hostapd("join " + B)                                            # events from the new hostapd
        self.assertEqual(H.wait(lambda: rig.read("devices")), B + "\n")
        self.assertEqual((rig.status()["state"], rig.fake_pids("dnsmasq")), ("on", dnsmasq))

    def test_a_broken_hand_edited_configuration_changes_nothing(self):
        rig = self.rig()
        daemon = self.start(rig)
        hostapd = rig.fake_pids("hostapd")
        (rig.dir / "etc" / "hotspot.json").write_text('{"ssid": ""}')
        os.kill(daemon, signal.SIGHUP)
        time.sleep(1.5)
        self.assertEqual((rig.alive(), rig.fake_pids("hostapd")), (True, hostapd))

    def test_upstream_change_reroutes_and_dnsmasq_rereads(self):
        rig = self.rig()
        self.start(rig)
        self.settled(rig)
        hups = rig.fake_file("dnsmasq.hup").count("hup")
        rig.bearer("dun", MOVED)
        self.assertTrue(H.wait(lambda: rig.machine()["rules"] == [("pref", "19990", "iif", "ap0", "lookup", "30008")]))
        self.assertEqual(H.wait(lambda: rig.fake_file("dnsmasq.hup").count("hup")), hups + 1)
        self.assertEqual(rig.read("servers"), "server=10.1.1.53@ccmni3\n")
        rig.bearer("dun", MOVED)                                            # rewritten, same content
        time.sleep(1.0)
        self.assertEqual(rig.fake_file("dnsmasq.hup").count("hup"), hups + 1)
        self.assertEqual(len(rig.machine()["jumps"]), 4)
        rig.cli("stop")
        self.clean(rig)                                                      # ip_forward given back too

    def test_upstream_lost_keeps_the_access_point_then_no_internet_ends_it(self):
        rig = self.rig()
        self.start(rig)
        rig.bearer("dun", None)
        self.assertTrue(H.wait(lambda: not rig.machine()["rules"] and not rig.machine()["jumps"]))
        self.assertTrue(rig.alive() and rig.fake_pids("hostapd"))
        self.settled(rig)
        steps = len(rig.machine()["log"])
        H.put_json(rig.dir / "data" / "unrelated.json", {})                # the directory is watched, not this file
        time.sleep(0.4)
        self.assertEqual(len(rig.machine()["log"]), steps)
        rig.bearer("dun", MOVED)                                            # back within 800 ms
        self.assertTrue(H.wait(lambda: rig.machine()["rules"] != []))
        time.sleep(1.2)
        self.assertTrue(rig.alive())                                         # the deadline was cancelled
        rig.bearer("dun", None)
        lost = time.monotonic()
        status = self.off(rig, 4)
        self.assertGreaterEqual(time.monotonic() - lost, 0.75)
        self.assertEqual(status["reason"], "no-internet")
        self.clean(rig)

    def test_a_change_while_starting_is_not_lost(self):
        rig = self.rig()
        rig.env["HS_MOVE_AFTER_PREPARE"] = __import__("json").dumps(MOVED)    # after prepare read it, before the watch
        self.start(rig)
        self.assertTrue(H.wait(lambda: rig.machine()["rules"] == [("pref", "19990", "iif", "ap0", "lookup", "30008")]))

    def test_an_upstream_that_cannot_be_routed_fails_closed(self):
        rig = self.rig()
        self.start(rig)
        self.settled(rig)
        state = rig.machine()
        rig.edit(faults=state["faults"] | {"rule"})
        rig.bearer("dun", MOVED)
        status = self.off(rig, 4)
        self.assertEqual(status["reason"], "failed")
        self.assertIn(("ip", "-4", "rule", "add", "pref", "19990", "iif", "ap0", "lookup", "30008"), rig.machine()["log"])
        self.clean(rig)

    def test_entitlement_is_checked_again_and_a_refusal_ends_it(self):
        rig = self.rig(TESTS.ATT)                                            # re-check every 1 s here
        self.start(rig)
        self.assertTrue(H.wait(lambda: len(rig.machine()["http_calls"]) >= 2, 3))
        rig.edit(http=403)
        status = self.off(rig, 4)
        self.assertEqual(status["reason"], "entitlement")
        self.clean(rig)


# ---------------------------------------------------------------------------------------------- ownership
class Ownership(Case):
    def test_a_second_supervisor_is_refused_and_touches_nothing(self):
        rig = self.rig()
        self.start(rig)
        before = (rig.fake_pids(), rig.machine()["jumps"], rig.read("status.json"))
        read, write = os.pipe()
        done = subprocess.run([str(DAEMON), "--report-fd", str(write)], env=rig.env, pass_fds=(write,), timeout=10,
                              capture_output=True)
        os.close(write)
        self.assertEqual((done.returncode, os.read(read, 64)), (1, b"busy\n"))
        os.close(read)
        self.assertEqual((rig.fake_pids(), rig.machine()["jumps"], rig.read("status.json")), before)

    def test_a_reader_testing_the_lock_does_not_make_a_start_busy(self):
        """flip-hotspot status / flip-settings-info test supervisor.lock without waiting; a start that meets such a
        probe must not be refused as "busy"."""
        import fcntl
        import threading
        rig = self.rig()
        probe = open(rig.dir / "run" / "supervisor.lock", "a")
        fcntl.flock(probe, fcntl.LOCK_SH)                        # as flip-settings-info does, held across the start

        def release_once_the_daemon_tried():
            def started():
                for entry in Path("/proc").glob("[0-9]*"):           # by its command line (also under qemu-user)
                    try:
                        argv = (entry / "cmdline").read_bytes().split(b"\0")
                    except OSError:
                        continue
                    if str(DAEMON).encode() in argv and b"--report-fd" in argv:
                        return True
                return False
            H.wait(started, 20, 0.005)
            time.sleep(0.15)                                     # its first try has met the probe by now
            probe.close()
        releaser = threading.Thread(target=release_once_the_daemon_tried)
        releaser.start()
        try:
            self.assertEqual(rig.cli("start"), (0, ""))
        finally:
            releaser.join()
        self.assertTrue(rig.alive())
        self.assertEqual(rig.cli("stop"), (0, ""))
        self.clean(rig)

    def test_steps_and_recover_are_refused_to_anyone_but_the_supervisor(self):
        rig = self.rig()
        self.start(rig)
        jumps = rig.machine()["jumps"]
        self.assertEqual(rig.cli("stage", "teardown"), (1, "refused\n"))
        self.assertEqual(rig.cli("recover"), (1, "busy\n"))
        self.assertEqual((rig.alive(), rig.machine()["jumps"]), (True, jumps))

    def test_a_run_directory_others_can_write_is_refused(self):
        rig = self.rig()
        (rig.dir / "run").chmod(0o777)
        self.assertEqual(rig.cli("start"), (1, "internal\n"))
        self.assertEqual(rig.fake_file("procs"), "")
        self.assertNotIn("bearer", [e[0] for e in rig.machine()["log"]])

    def test_a_stale_pid_file_never_kills_a_stranger(self):
        rig = self.rig()
        stranger = subprocess.Popen(["sleep", "30"])
        self.addCleanup(stranger.kill)
        for name in ("hostapd.pid", "dnsmasq.pid", "supervisor.pid"):
            (rig.dir / "run" / name).write_text("%d\n" % stranger.pid)
        self.start(rig)
        self.assertEqual(rig.cli("stop"), (0, ""))
        self.assertIsNone(stranger.poll())
        self.clean(rig)

    def test_a_step_cannot_make_it_run_another_program(self):
        rig = self.rig()
        marker = rig.dir / "fake" / "touched"
        rig.env["HS_EVIL_SERVICES"] = str(marker)
        self.assertEqual(rig.cli("start"), (1, "internal\n"))
        self.assertFalse(marker.exists())
        self.clean(rig)

    def test_stop_never_touches_what_a_supervisor_is_still_tearing_down(self):
        rig = self.rig(time_ms=dict(FAST, STOP_WAIT_S=1))
        rig.mode("hostapd", "ignore-term")                                   # its stop takes the 3 s grace
        self.start(rig)
        self.assertEqual(rig.cli("stop"), (1, "busy\n"))
        self.assertTrue(rig.machine()["jumps"])                              # still its own, untouched
        self.off(rig, 8)
        self.clean(rig)


# ---------------------------------------------------------------------------------------------- crashes
class Crashes(Case):
    def test_a_killed_supervisor_takes_its_children_and_recover_replays_the_rest(self):
        rig = self.rig()
        daemon = self.start(rig)
        rig.hostapd("join " + A)
        os.kill(daemon, signal.SIGKILL)
        self.assertTrue(H.wait(lambda: not rig.fake_pids(), 2))              # PR_SET_PDEATHSIG
        self.assertEqual(rig.status()["state"], "off")
        self.assertTrue([item for item in rig.leftovers() if item[0] == "firewall"])
        self.assertEqual(rig.cli("recover"), (0, ""))
        self.clean(rig)
        self.assertTrue(rig.machine()["wifi_on"])

    def test_stop_after_a_crash_replays_the_teardown(self):
        rig = self.rig()
        daemon = self.start(rig)
        os.kill(daemon, signal.SIGKILL)
        H.wait(lambda: not rig.alive())
        self.assertEqual(rig.cli("stop"), (0, ""))
        self.clean(rig)

    def test_a_supervisor_killed_while_starting_is_replayed_by_start(self):
        """The step's own command (sleep, in the step's group) is ended by the start's recover, with KILL after
        the 3 s grace when it ignores TERM, and also when the supervisor dies before any journal exists (prepare);
        before, it outlived the supervisor (only its direct child died)."""
        for stage, mode in (("services", ""), ("services", "ignore-term"), ("prepare", "")):
            with self.subTest(stage=stage, mode=mode):
                rig = self.rig()
                rig.env.update(HS_STAGE_HANG=stage, HS_STAGE_HANG_MODE=mode)     # services: hangs with hostapd up
                starter = subprocess.Popen([sys.executable, "-B", str(rig.driver), "start"], env=rig.env,
                                           stdout=subprocess.PIPE, text=True)
                self.assertTrue(H.wait(lambda: rig.step_commands() and (stage == "prepare" or rig.fake_pids("hostapd")), 10))
                os.kill(rig.daemon_pid(), signal.SIGKILL)
                out, _ = starter.communicate(timeout=20)
                self.assertEqual((starter.returncode, out), (1, "internal\n"))
                self.assertTrue(H.wait(lambda: not rig.fake_pids(), 2))
                self.clean(rig)

    def test_a_refused_release_is_kept_and_given_back_by_the_next_recover(self):
        rig = self.rig()
        self.start(rig)
        rig.edit(faults={"bearer-down"})                                     # flip-data refuses, for a while
        self.assertEqual(rig.cli("stop"), (1, "busy\n"))
        self.assertEqual(rig.status()["state"], "off")
        self.assertEqual((rig.leftovers(), rig.read("journal")), ([("file", "journal"), ("context", "dun")],
                                                                  '{"bearer_dun": "ours"}'))
        rig.edit(faults=set())
        self.assertEqual(rig.cli("recover"), (0, ""))
        self.clean(rig)


# ---------------------------------------------------------------------------------------------- bounds
class Bounds(Case):
    def test_a_child_that_ignores_terminate_is_killed_within_the_bound(self):
        rig = self.rig(daemon=BOUNDS)                                         # grace 30 ms here (3 s in the product)
        rig.mode("hostapd", "ignore-term")
        rig.mode("dnsmasq", "ignore-term")
        self.start(rig)
        began = time.monotonic()
        self.assertEqual(rig.cli("stop"), (0, ""))
        self.assertLess(time.monotonic() - began, 5)
        self.clean(rig)

    def test_the_product_grace_is_three_seconds(self):
        rig = self.rig()
        rig.mode("hostapd", "ignore-term")
        self.start(rig)
        began = time.monotonic()
        self.assertEqual(rig.cli("stop"), (0, ""))
        self.assertGreaterEqual(time.monotonic() - began, 2.9)
        self.assertLess(time.monotonic() - began, 8)
        self.clean(rig)

    def test_a_stop_ends_a_running_steps_commands_at_once(self):
        """At the stop, not only later by the teardown's recover: hostapd here takes the 3 s grace before the
        teardown can start, and the step's command must be gone well before that."""
        rig = self.rig()
        rig.mode("hostapd", "ignore-term")
        rig.env["HS_STAGE_HANG"] = "upstream"
        self.assertEqual(rig.cli("start"), (0, ""))                           # on; its first upstream check hangs
        self.assertTrue(H.wait(rig.step_commands, 10))
        stopper = subprocess.Popen([sys.executable, "-B", str(rig.driver), "stop"], env=rig.env,
                                   stdout=subprocess.DEVNULL)
        self.addCleanup(stopper.wait)
        self.assertTrue(H.wait(lambda: not rig.step_commands(), 1.5))
        self.assertTrue(rig.alive())                                          # still in hostapd's grace
        self.assertEqual(stopper.wait(timeout=20), 0)
        self.clean(rig)

    def test_a_hanging_step_is_bounded_and_ends_closed(self):
        """Its own command goes too (Rig.leftovers lists step commands); one that ignores TERM outlives the step
        itself and is ended by the teardown's recover (the group's record is kept for a stopped step)."""
        for mode in ("", "ignore-term"):
            with self.subTest(mode=mode):
                rig = self.rig(daemon=BOUNDS)                                 # upstream step bound 600 ms here
                rig.env.update(HS_STAGE_HANG="upstream", HS_STAGE_HANG_MODE=mode)
                self.assertEqual(rig.cli("start"), (0, ""))                   # on; its first upstream check hangs
                status = self.off(rig, 15)
                self.assertEqual(status["reason"], "failed")
                self.clean(rig)


# ---------------------------------------------------------------------------------------------- cost
def memory(pid):
    fields = {}
    for line in Path("/proc/%d/status" % pid).read_text().splitlines():
        key, _, value = line.partition(":")
        if key in ("VmRSS", "VmHWM", "RssAnon", "voluntary_ctxt_switches", "nonvoluntary_ctxt_switches"):
            fields[key] = int(value.split()[0])
    return fields


class Cost(Case):
    @unittest.skipIf(BINARY, "an emulated binary: the numbers would be qemu's")
    def test_idle_while_on_wakes_nothing_and_stays_small(self):
        rig = self.rig()
        daemon = self.start(rig)
        rig.hostapd("join " + A)
        H.wait(lambda: rig.read("devices"))
        self.settled(rig)
        time.sleep(0.2)
        before = memory(daemon)
        time.sleep(5.0)
        after = memory(daemon)
        switches = (after["voluntary_ctxt_switches"] + after["nonvoluntary_ctxt_switches"] -
                    before["voluntary_ctxt_switches"] - before["nonvoluntary_ctxt_switches"])
        self.assertEqual(switches, 0)
        self.assertLessEqual(after["RssAnon"], 512)                          # kB private; the rest is shared libc
        self.assertLessEqual(after["VmHWM"], 4096)
        fds = os.listdir("/proc/%d/fd" % daemon)
        self.assertLessEqual(len(fds), 12)
        clocks = [line for fd in fds for line in Path("/proc/%d/fdinfo/%s" % (daemon, fd)).read_text().splitlines()
                  if line.startswith("clockid:")]
        self.assertIn(clocks, (["clockid: 7"], ["clockid: 9"]))               # BOOTTIME, or BOOTTIME_ALARM as root
        print("\n  idle on, 5 s: %d wakeups, RssAnon %d kB, VmRSS %d kB, VmHWM %d kB, %d fds" % (
            switches, after["RssAnon"], after["VmRSS"], after["VmHWM"], len(fds)), file=sys.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=1)
