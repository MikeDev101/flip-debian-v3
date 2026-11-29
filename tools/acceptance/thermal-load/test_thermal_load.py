#!/usr/bin/env python3
"""Host tests for the thermal load acceptance tool. Each verdict rule is planted broken in a synthetic trace made by a
small model of the stock kernel rules and must FAIL (or be NOT-REACHED / INCOMPLETE / ABORTED, never PASS); a run
that behaves as stock must pass. Admission refusals run against a fixture tree (FLIP_ROOT). The load workers, their
watchdogs and the detached controller run for real on this host (as this user, a few seconds each).
run_mutations.py breaks each rule in a copy of the code and checks that these tests notice.

THERMAL_LOAD_DIR: directory holding the code under test (default: this one; run_mutations.py points it at a copy).
"""
import importlib.util
import json
import os
import resource
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE = Path(os.environ.get("THERMAL_LOAD_DIR", HERE))
REPO = HERE.parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tl = load("thermal_load_under_test", CODE / "thermal_load.py")
tp = tl.tp


# ---------------------------------------------------------------------------------------------------------------
# Fixture tree (FLIP_ROOT): the stock policy loaded, an idle phone

ABSENT = {"mtk-cl-adp-fps", "mtk-cl-kshutdown00", "mtk-cl-kshutdown01", "mtk-cl-kshutdown02", "mtk-cl-kshutdown03"}
PEER, GUARD = 4242, 4343


def stock_topology():
    """Zones bound exactly as stock, minus the coolers docs/platform/thermal-charging.md says are absent."""
    coolers = []
    for zone, trips in tp.STOCK_TRIPS.items():
        for _, cooler in trips:
            if cooler not in ABSENT and cooler not in coolers:
                coolers.append(cooler)
    cdevs = [{"node": "cooling_device%d" % i, "type": name, "max_state": 1} for i, name in enumerate(coolers)]
    zones = []
    for i, (zone, trips) in enumerate(tp.STOCK_TRIPS.items()):
        temps = [t for t, _ in trips] + [0] * (10 - len(trips))
        zones.append({"node": "thermal_zone%d" % i, "type": zone, "trips": temps,
                      "bound": [[t, cl] for t, cl in trips if cl not in ABSENT]})
    return {"zones": zones, "cdevs": cdevs,
            "policies": [{"node": "policy0", "cpus": [0, 1, 2, 3], "cpuinfo_max": 1495000, "cpuinfo_min": 299000}],
            "present": [0, 1, 2, 3]}


CLATM = "".join("cpu_adaptive_%02d\n first_step = 1\n theta rise = 1\n theta fall = 1\n min_budget_change = 1\n"
                " m cpu = %d\n M cpu = 0\n m gpu = 1\n M gpu = 0\n" % (i, mw)
                for i, mw in tp.STOCK_ATM_MIN_CPU_MW.items())
CLCTM = "".join("%s %d\n" % (k, v) for k, v in tp.STOCK_CTM.items()) + "Enter_a 802500\n"


def clbcct(states=None, limit=None):
    states = states or {}
    on = [tp.STOCK_BCCT_MA[k] for k, st in states.items() if st]
    limit = limit if limit is not None else (min(on) if on else tp.BCCT_UNLIMITED)
    return "%d\nklog 0\ncurr_limit %d\n" % (limit, limit) + "".join(
        "%s %d mA, state %d\n" % (k, ma, states.get(k, 0)) for k, ma in sorted(tp.STOCK_BCCT_MA.items()))


def mtkcooler_text(cooler):
    return "".join("%s val=0 threshold=%d %s\n" % (k, v, "error" if k == "EXIT" else "")
                   for k, v in tp.STOCK_COOLER_CONDITIONS.get(cooler, {}).items())


class Fixture:
    TEMPS = {"mtktscpu": 40000, "mtktsAP": 32000, "mtktsbattery": 30000, "mtktspmic": 41000}

    def __init__(self, root):
        self.root = Path(root)
        self.topo = stock_topology()
        for i, cd in enumerate(self.topo["cdevs"]):
            d = "sys/class/thermal/" + cd["node"]
            self.put(d + "/type", cd["type"])
            self.put(d + "/cur_state", "0")
            self.put(d + "/max_state", "1")
        node = {cd["type"]: cd["node"] for cd in self.topo["cdevs"]}
        for z in self.topo["zones"]:
            d = "sys/class/thermal/" + z["node"]
            self.put(d + "/type", z["type"])
            self.put(d + "/temp", str(self.TEMPS.get(z["type"], 30000)))
            for k, t in enumerate(z["trips"]):
                self.put(d + "/trip_point_%d_temp" % k, str(t))
            for j, (t, cooler) in enumerate(z["bound"]):
                os.symlink("../" + node[cooler], self.root / d / ("cdev%d" % j))
                self.put(d + "/cdev%d_trip_point" % j, str(z["trips"].index(t)))
        cpu = "sys/devices/system/cpu/"
        self.put(cpu + "present", "0-3")
        self.put(cpu + "online", "0-3")
        for k, v in (("related_cpus", "0 1 2 3"), ("cpuinfo_max_freq", "1495000"), ("cpuinfo_min_freq", "299000"),
                     ("scaling_cur_freq", "299000"), ("scaling_min_freq", "299000"), ("scaling_max_freq", "1495000")):
            self.put(cpu + "cpufreq/policy0/" + k, v)
        self.put(cpu + "cpufreq/policy0/related_cpus", "0-3")
        bat = "sys/class/power_supply/battery/"
        for k, v in (("temp", "300"), ("capacity", "80"), ("status", "Charging"), ("current_now", "4000"),
                     ("voltage_now", "4000000"), ("present", "1")):
            self.put(bat + k, v)
        self.put("sys/class/power_supply/usb/online", "1")
        self.put("sys/class/leds/lcd-backlight/brightness", "120")
        self.put("sys/power/wake_lock", "")
        self.put("sys/power/wake_unlock", "")
        self.put("run/flip-thermal-policy.ready", "")
        self.put("run/flip-modem.sock.calls", "+FLIPCALL: idle\n")
        self.put("run/flip-battery-guard.status", json.dumps({"valid": True, "shutdown_requested": False,
                                                              "reason": "normal"}))
        self.put("run/flip-device/display", "1")
        self.daemon(PEER, "thermalloadalgo", 1000)
        self.daemon(GUARD, "flip-batt-guard", 0)
        for _, cooler in tp.JUDGED:
            self.put("proc/mtkcooler/" + cooler, mtkcooler_text(cooler))
        self.put("proc/driver/thermal/clctm", CLCTM)
        self.put("proc/driver/thermal/clatm_setting", CLATM)
        self.put("proc/driver/thermal/clbcct", clbcct())
        self.put("proc/ppm/policy/thermal_limit", "limited power = 0\nPPM thermal activate = 0\n")
        self.put("proc/ppm/policy/thermal_cur_power", "current power = 300\nmin power = 90\nmax power = 1190\n")
        self.boot_mode(0)
        self.put("proc/sys/kernel/random/boot_id", "abcd1234-0000-4000-8000-000000000000\n")   # a real boot id's form
        self.put("proc/uptime", "1000.00 3000.00\n")
        self.put("proc/loadavg", "21.30 21.40 21.50 1/200 999\n")        # this kernel idles at about 21
        self.put("proc/stat", "cpu  1 2 3 4\nprocs_running 1\nprocs_blocked 0\n")

    def put(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def daemon(self, pid, comm, uid):
        self.put("proc/%d/comm" % pid, comm + "\n")
        self.put("proc/%d/status" % pid, "Name:\t%s\nUid:\t%d\t%d\t%d\t%d\n" % (comm, uid, uid, uid, uid))

    def boot_mode(self, mode):
        self.put("proc/device-tree/chosen/atag,boot", "")
        (self.root / "proc/device-tree/chosen/atag,boot").write_bytes(struct.pack("<III", 3, 0x41000802, mode))

    def zone(self, zone, mc):
        z = next(z for z in self.topo["zones"] if z["type"] == zone)
        self.put("sys/class/thermal/%s/temp" % z["node"], str(mc))

    def cooler(self, cooler, state):
        cd = next(cd for cd in self.topo["cdevs"] if cd["type"] == cooler)
        self.put("sys/class/thermal/%s/cur_state" % cd["node"], str(state))


def run_token():
    """The workers' argv token of the run in RUN_DIR: the marker and the run's own nonce (its status record), the only
    token its workers carry (a pid-based token matches nothing and would let a "no workers left" check pass vacuously)."""
    status = json.loads(Path(tp.RUN_DIR + "/status.json").read_text())
    return "%s-%s" % (tp.MARKER, status["nonce"])


class FixtureCase(unittest.TestCase):
    """A fixture tree; the kernel's wake lock list is emulated (a plain file cannot drop a name on unlock): the
    real writes are checked by Wakelock below."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fx = Fixture(self.tmp.name)
        self.saved = (tp.ROOT, tp.FIXTURE, tp.RUN_DIR, dict(tp.LIMITS), tp.wakelock, tp.uptime)
        tp.ROOT, tp.FIXTURE, tp.RUN_DIR = self.tmp.name, True, self.tmp.name + "/run/flip-thermal-load"
        real, fx = tp.wakelock, self.fx

        def emulated(hold, seconds=0):
            ok = real(hold, seconds)
            if not hold:
                fx.put("sys/power/wake_lock", "")
            return ok
        tp.wakelock = emulated
        began = time.monotonic()
        tp.uptime = lambda: round(1000.0 + time.monotonic() - began, 2)   # a fixture file cannot advance

    def tearDown(self):
        tp.ROOT, tp.FIXTURE, tp.RUN_DIR, limits, tp.wakelock, tp.uptime = self.saved
        tp.LIMITS.clear()
        tp.LIMITS.update(limits)
        for pid in tp.workers_alive():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        self.tmp.cleanup()

    def cfg(self, **kw):
        cfg = dict(tp.DEFAULTS, workers=0)
        cfg.update(kw)
        return cfg


# ---------------------------------------------------------------------------------------------------------------
# Admission

class Admission(FixtureCase):
    def refused(self, needle, **cfg):
        refusals, _, _ = tp.admission(self.cfg(**cfg))
        self.assertTrue(any(needle in r for r in refusals), "%r not in %s" % (needle, refusals))

    def test_idle_phone_with_stock_policy_is_admitted(self):
        refusals, facts, topo = tp.admission(self.cfg())
        self.assertEqual(refusals, [])
        self.assertEqual(sorted(facts["policy_absent"]), sorted(
            "%s:%s" % (z, c) for z, trips in tp.STOCK_TRIPS.items() for _, c in trips if c in ABSENT))
        self.assertEqual(facts["policy_other_mismatches"], [])
        self.assertEqual(len(topo["zones"]), len(tp.STOCK_TRIPS))

    def test_call_in_progress(self):
        self.fx.put("run/flip-modem.sock.calls", "+FLIPCALL: active 1\n")
        self.refused("call is in progress")

    def test_call_state_unreadable(self):
        os.unlink(self.fx.root / "run/flip-modem.sock.calls")
        self.refused("call state unreadable")

    def test_battery_too_hot_and_too_cold(self):
        self.fx.put("sys/class/power_supply/battery/temp", "351")
        self.refused("battery temperature 351")
        self.fx.put("sys/class/power_supply/battery/temp", "149")
        self.refused("battery temperature 149")

    def test_battery_low(self):
        self.fx.put("sys/class/power_supply/battery/capacity", "29")
        self.refused("battery level 29%")

    def test_cpu_or_board_already_warm(self):
        self.fx.zone("mtktscpu", 45001)
        self.refused("CPU 45001")
        self.fx.zone("mtktscpu", 40000)
        self.fx.zone("mtktsAP", 36001)
        self.refused("board 36001")

    def test_unavailable_cpu_sensor(self):
        self.fx.zone("mtktscpu", -127000)
        self.refused("CPU -127000")

    def test_cooler_already_engaged(self):
        self.fx.cooler("cpu_adaptive_0", 1)
        self.refused("cpu_adaptive_0 already engaged")

    def test_policy_binding_differs(self):
        z = next(z for z in self.fx.topo["zones"] if z["type"] == "mtktsAP")
        k = z["trips"].index(38000)
        self.fx.put("sys/class/thermal/%s/trip_point_%d_temp" % (z["node"], k), "39000")
        self.refused("mtktsAP:mtk-cl-bcct00 bound at [39000], stock 38000")

    def test_exit_not_loaded(self):
        self.fx.put("proc/mtkcooler/cpu_adaptive_0", "")
        self.refused("cpu_adaptive_0 conditions {}")

    def test_ctm_and_charging_limits_not_loaded(self):
        self.fx.put("proc/driver/thermal/clctm", CLCTM.replace("Target Tj 0 85000", "Target Tj 0 117000"))
        self.refused("clctm Target Tj 0=117000")
        self.fx.put("proc/driver/thermal/clctm", CLCTM)
        self.fx.put("proc/driver/thermal/clbcct", clbcct().replace("850 mA", "1000 mA"))
        self.refused("clbcct mtk-cl-bcct00 1000 mA")

    def test_policy_not_marked_loaded(self):
        os.unlink(self.fx.root / "run/flip-thermal-policy.ready")
        self.refused("not marked loaded")

    def test_peer_missing_or_wrong_user(self):
        self.fx.put("proc/%d/comm" % PEER, "other\n")
        self.refused("thermalloadalgod: 0 processes")
        self.fx.daemon(PEER, "thermalloadalgo", 0)
        self.refused("not running as UID 1000")

    def test_battery_guard_not_ready(self):
        self.fx.put("run/flip-battery-guard.status", json.dumps({"valid": True, "shutdown_requested": True,
                                                                  "reason": "hot"}))
        self.refused("battery guard status")

    def test_power_off_charging_boot(self):
        self.fx.boot_mode(8)
        self.refused("power-off charging boot")

    def test_already_capped_or_cores_offline(self):
        self.fx.put("sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq", "1196000")
        self.refused("already capped")
        self.fx.put("sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq", "1495000")
        self.fx.put("sys/devices/system/cpu/online", "0-2")
        self.refused("CPUs online [0, 1, 2]")

    def test_busy_phone(self):
        self.fx.put("proc/stat", "cpu  1 2 3 4\nprocs_running 4\nprocs_blocked 0\n")
        self.refused("runnable tasks 3.0 above 2.0")
        self.fx.put("proc/stat", "cpu  1 2 3 4\nprocs_blocked 0\n")
        self.refused("runnable tasks None")

    def test_screen_state_unknown(self):
        os.unlink(self.fx.root / "run/flip-device/display")
        self.refused("screen state not published")

    def test_earlier_run_not_cleaned(self):
        os.makedirs(tp.RUN_DIR)
        self.refused("exists: an earlier run")

    def test_run_longer_than_the_deadman_allows(self):
        self.refused("above 2400", load=1800, cooldown=900)
        self.refused("load 10 outside", load=10)


# ---------------------------------------------------------------------------------------------------------------
# Safety tables

class Safety(unittest.TestCase):
    def test_every_abort_is_below_every_unjudged_trip_of_its_zone(self):
        judged = {c for _, c in tp.JUDGED}
        for zone, trips in tp.STOCK_TRIPS.items():
            lim = tp.abort_limit(zone)
            self.assertIsNotNone(lim, zone)
            for trip, cooler in trips:
                if cooler not in judged:
                    self.assertLess(lim, trip, "%s abort %d not below %s %d" % (zone, lim, cooler, trip))
                else:
                    self.assertLess(trip, lim, "judged %s trip %d above the abort" % (cooler, trip))

    def test_battery_abort_below_battery_trips_and_guard(self):
        for trip, _ in tp.STOCK_TRIPS["mtktsbattery"]:
            self.assertLess(tp.BATTERY_ABORT_DC * 100, trip)
        self.assertLess(tp.BATTERY_ABORT_DC, 600)       # flip-battery-guard / stock BatteryService: 60 °C
        self.assertLess(tp.START["battery_max_dc"], tp.BATTERY_ABORT_DC)

    def test_start_window_releases_every_judged_cooler(self):
        for zone, cooler in tp.JUDGED:
            key = "cpu_max_mc" if zone == "mtktscpu" else "board_max_mc"
            self.assertLessEqual(tp.START[key], tp.release_point(cooler, tp.stock_trip(zone, cooler)), cooler)

    def test_run_fits_under_the_deadman(self):
        self.assertLess(tp.LIMITS["total"] + 120, 2700)
        self.assertLessEqual(tp.LIMITS["load"][1] + tp.LIMITS["cooldown"][0] + tp.LIMITS["baseline"][0],
                             tp.LIMITS["total"])


# ---------------------------------------------------------------------------------------------------------------
# The stock file

class StockFile(unittest.TestCase):
    def encode(self, text):
        out = []
        for line in text.split("\n"):
            enc = []
            for i, ch in enumerate(line):
                v = ord(ch) + i % 10
                enc.append(chr(v - 91 if v > 0x7a else v))
            out.append("".join(enc))
        return "\r\n".join(out).encode("latin-1")

    def test_decoder_inverts_the_obfuscation(self):
        # the file's alphabet ends at 'z'; 'y' and 'z' at shifts 6..9 wrap below 0x7b
        text = "Sec_RTP\n/proc/driver/thermal/tzcpu\n5 117000 0 mtktscpu-sysrst yyyyzzzzuvwxyz\nSec_End"
        self.assertEqual(tl.decode_policy(self.encode(text)), text.split("\n"))

    def test_tables_match_the_stock_file(self):
        conf = REPO / "build/android-rt/vendor/etc/.tp/thermal.conf"
        if not conf.is_file():
            self.skipTest("build input missing: %s (build/extract-android-rt.sh)" % conf)
        self.assertEqual(tl.compare_policy(tl.parse_policy(tl.decode_policy(conf.read_bytes()))), [])

    def test_trip_count_limits_the_armed_trips(self):
        lines = ["Sec_RTP", "/proc/driver/thermal/tzbtspa",
                 "1 120000 0 mtk-cl-kshutdown07 110000 0 mtk-cl-mdoff 0 0 no-cooler 1000", "Sec_End"]
        self.assertEqual(tl.parse_policy(lines)["trips"], {"mtktsbtsmdpa": [(120000, "mtk-cl-kshutdown07")]})


# ---------------------------------------------------------------------------------------------------------------
# Synthetic traces from a model of the stock kernel rules

def profile(peak_cpu=72000, peak_board=44000, load_s=300, cool_s=400, baseline_s=10):
    """Per-second CPU/board/battery temperatures: rise under load, fall after."""
    cpu, board, bat = [], [], []
    for t in range(baseline_s + load_s + cool_s):
        if t < baseline_s:
            x, y = 0.0, 0.0
        elif t < baseline_s + load_s:
            x = min(1.0, (t - baseline_s) / 60.0)
            y = (t - baseline_s) / float(load_s)
        else:
            k = (t - baseline_s - load_s)
            x = 0.97 ** k
            y = 0.99 ** k
        cpu.append(int(40000 + (peak_cpu - 40000) * x))
        board.append(int(32000 + (peak_board - 32000) * y))
        bat.append(int(300 + 40 * y))
    return cpu, board, bat


def model(cpu, board, delay=0, exits=None, stuck=(), never=(), spurious=(), conds=True):
    """Cooler states by the stock rules: on at trip (with conditions), off at or below trip - EXIT."""
    zones = {"mtktscpu": cpu, "mtktsAP": board}
    states = {}
    for zone, cooler in tp.JUDGED:
        trip = tp.stock_trip(zone, cooler)
        ex = (exits or {}).get(cooler, tp.STOCK_COOLER_CONDITIONS.get(cooler, {}).get("EXIT", 0))
        cond = {k: v for k, v in tp.STOCK_COOLER_CONDITIONS.get(cooler, {}).items() if k != "EXIT"} if conds else {}
        st, due, out = 0, 0, []
        for i, z in enumerate(zones[zone]):
            want = z >= trip and all(zones[k][i] > v for k, v in cond.items())
            if not st:
                due = due + 1 if want else 0
                if want and due > delay and cooler not in never:
                    st = 1
                if i in spurious and cooler == "cpu_adaptive_0":
                    st = 1
            elif cooler not in stuck and z <= trip - ex and i not in spurious:
                st = 0
            out.append(st)
        states[cooler] = out
    return states


def trace(cpu=None, board=None, bat=None, states=None, budget_at=60000, cap=True, cap_stuck=False,
          bcct_limit=None, abort_at=None, cut=None, footer=True, edit=None, load_s=300, baseline_s=10, **kw):
    if cpu is None:
        cpu, board, bat = profile(load_s=load_s, baseline_s=baseline_s)
    states = states or model(cpu, board, **kw)
    topo = stock_topology()
    cfg = dict(tp.DEFAULTS, workers=0, load=load_s, baseline=baseline_s, interval=1.0)
    n = len(cpu) if cut is None else cut
    samples, events = [], [{"kind": "event", "t": float(baseline_s), "what": "load-start", "workers": 4,
                            "cpus": [0, 1, 2, 3], "procs": [{"pid": 900 + i, "uid": 65534, "nice": 19, "cpus": [i]}
                                                            for i in range(4)]}]
    load_end = baseline_s + load_s
    if abort_at is not None:
        load_end = abort_at
        events.append({"kind": "event", "t": float(abort_at), "what": "abort",
                       "reason": "mtktscpu 85100 m°C at or above the abort limit 85000", "left": []})
    else:
        events.append({"kind": "event", "t": float(load_end), "what": "load-stop", "reason": None, "left": []})
    capped_since = None
    for t in range(n):
        phase = "baseline" if t < baseline_s else "load" if t < load_end else "cooldown"
        adaptive = any(states[k][t] for k in ("cpu_adaptive_0", "cpu_adaptive_1", "cpu_adaptive_2"))
        limiting = adaptive and cpu[t] > budget_at
        capped_since = t if limiting and cap and capped_since is None else capped_since
        capped = (limiting and cap) or (cap_stuck and capped_since is not None)
        zt = {"mtktscpu": cpu[t], "mtktsAP": board[t], "mtktsbattery": bat[t] * 100, "mtktspmic": cpu[t] - 2000}
        bstates = {k: states[k][t] for k in tp.STOCK_BCCT_MA}
        on = [tp.STOCK_BCCT_MA[k] for k, v in bstates.items() if v]
        s = {"kind": "sample", "t": float(t), "phase": phase, "workers": 4 if phase == "load" else 0,
             "z": [zt.get(z["type"], 30000) for z in topo["zones"]],
             "c": [states.get(cd["type"], [0] * n)[t] if cd["type"] in states else 0 for cd in topo["cdevs"]],
             "f": [[1495000, 299000, 1196000 if capped else 1495000]], "online": [0, 1, 2, 3],
             "bat": {"temp": bat[t], "level": 80, "status": "Charging", "current": 500, "voltage": 4100000,
                     "present": 1, "online": {"usb": 1}},
             "ppm": {"limit": 1000 if limiting else 0, "active": 1 if limiting else 0, "cur": 900, "max": 1190},
             "bcct": {"limit": bcct_limit if bcct_limit is not None else (min(on) if on else 65535),
                      "states": bstates},
             "peer": [PEER], "guard": [GUARD], "guard_ok": True, "guard_shutdown": False, "calls_idle": True,
             "display": 1}
        samples.append(s)
    header = {"kind": "header", "version": 1, "config": cfg, "topology": topo, "facts": {},
              "start": dict(samples[0], t=0.0), "boot_id": "abcd1234", "uptime": 1000.0, "wall_utc": "x",
              "abort_mc": {z["type"]: tp.abort_limit(z["type"]) for z in topo["zones"]},
              "battery_abort_dc": tp.BATTERY_ABORT_DC, "start_window": tp.START,
              "proc": {"clctm": CLCTM, "clatm_setting": CLATM, "clbcct": clbcct()},
              "conditions": {c: {k: v for k, v in tp.STOCK_COOLER_CONDITIONS.get(c, {}).items()}
                             for _, c in tp.JUDGED}}
    foot = {"kind": "footer", "t": float(n), "stopped": None, "abort": events[-1].get("reason"),
            "back_near_start": cut is None, "workers_left": [], "cleanup_complete": True, "wakelock_taken": True, "wakelock_released": True,
            "wakelock_held": False, "boot_id": "abcd1234", "uptime": 1000.0 + n, "peer": [PEER], "guard": [GUARD],
            "peer_uids": [[1000] * 4]}
    rec = {"header": header, "samples": samples, "events": events, "footer": foot if footer else None}
    if edit:
        edit(rec)
    lines = [rec["header"]] + rec["events"][:1] + rec["samples"] + rec["events"][1:] + (
        [rec["footer"]] if rec["footer"] else [])
    return "\n".join(json.dumps(x) for x in lines) + "\n"


def verdict(text):
    results = tl.judge(tl.parse_trace(text))
    return {item: (status, detail) for status, item, detail in results}, tl.overall(results)


class Verdict(unittest.TestCase):
    def status(self, text, item):
        return verdict(text)[0][item][0]

    def test_stock_behaviour_passes(self):
        got, (overall, code) = verdict(trace())
        bad = {k: v for k, v in got.items() if v[0] in ("FAIL", "INCOMPLETE", "ABORTED")}
        self.assertEqual(bad, {})
        for item in ("cpu_adaptive_0", "mtk-cl-bcct00", "mtk-cl-bcct01", "mtk-cl-bcct02",
                     "cap-engaged", "cap-released", "bcct-limit", "no-shutdown", "daemons", "load-gone",
                     "load-ran", "policy-loaded", "temperatures-back", "throttling-gate"):
            self.assertEqual(got[item][0], "PASS", (item, got[item]))
        self.assertEqual((overall, code), ("PASS", 0))

    def test_unreached_trips_are_never_passed(self):
        got, _ = verdict(trace())
        # board peaks at 44 °C: cpu_adaptive_1/2 need it above 46/48 °C
        self.assertEqual(got["cpu_adaptive_1"][0], "NOT-REACHED")
        self.assertEqual(got["cpu_adaptive_2"][0], "NOT-REACHED")
        self.assertEqual(got["beyond-abort"][0], "NOT-REACHED")

    def test_nothing_reached_is_not_proven(self):
        cpu, board, bat = profile(peak_cpu=47000, peak_board=36500)
        got, (overall, code) = verdict(trace(cpu, board, bat))
        for item in ("cpu_adaptive_0", "cpu_adaptive_1", "cpu_adaptive_2", "mtk-cl-bcct00", "cap-engaged",
                     "cap-released", "bcct-limit"):
            self.assertEqual(got[item][0], "NOT-REACHED", item)
        self.assertEqual(got["throttling-gate"][0], "TODO")
        self.assertEqual((overall, code), ("NOT-PROVEN", 102))

    def test_never_engaged(self):
        got, _ = verdict(trace(never=("cpu_adaptive_0",)))
        self.assertEqual(got["cpu_adaptive_0"][0], "FAIL")
        self.assertIn("never engaged", got["cpu_adaptive_0"][1])
        self.assertEqual(got["throttling-gate"][0], "FAIL")

    def test_engaged_late(self):
        got, _ = verdict(trace(delay=10))
        self.assertEqual(got["cpu_adaptive_0"][0], "FAIL")
        self.assertIn("engaged late", got["cpu_adaptive_0"][1])

    def test_kernel_polling_delay_is_tolerated(self):
        self.assertEqual(self.status(trace(delay=2), "cpu_adaptive_0"), "PASS")

    def test_never_released(self):
        got, _ = verdict(trace(stuck=("cpu_adaptive_0",)))
        self.assertEqual(got["cpu_adaptive_0"][0], "FAIL")
        self.assertIn("not released", got["cpu_adaptive_0"][1])

    def test_released_early_ignoring_exit(self):
        got, _ = verdict(trace(exits={"mtk-cl-bcct00": 0}))
        self.assertEqual(got["mtk-cl-bcct00"][0], "FAIL")
        self.assertIn("released early", got["mtk-cl-bcct00"][1])

    def test_engaged_without_cause(self):
        got, _ = verdict(trace(spurious=(3,)))
        self.assertEqual(got["cpu_adaptive_0"][0], "FAIL")
        self.assertIn("without cause", got["cpu_adaptive_0"][1])

    def test_condition_ignored(self):
        # cpu_adaptive_2 needs the board above 48 °C; turning on with the board at 44 °C is wrong
        got, _ = verdict(trace(conds=False))
        self.assertEqual(got["cpu_adaptive_2"][0], "FAIL")

    def test_cooldown_too_short(self):
        got, (overall, _) = verdict(trace(cut=330))
        self.assertEqual(got["cpu_adaptive_0"][0], "INCOMPLETE")
        self.assertEqual(got["temperatures-back"][0], "INCOMPLETE")
        self.assertEqual(overall, "INCOMPLETE")

    def test_budget_without_cap(self):
        got, _ = verdict(trace(cap=False))
        self.assertEqual(got["cap-engaged"][0], "FAIL")
        self.assertEqual(got["throttling-gate"][0], "FAIL")

    def test_cap_never_released(self):
        got, _ = verdict(trace(cap_stuck=True))
        self.assertEqual(got["cap-released"][0], "FAIL")

    def test_cap_without_a_thermal_budget_is_not_credited(self):
        def edit(rec):
            for s in rec["samples"][100:150]:
                s["f"][0][2] = 1196000
        got, _ = verdict(trace(budget_at=10 ** 6, edit=edit))     # adaptive coolers on, budget never limits
        self.assertEqual(got["cap-engaged"][0], "NOT-REACHED")
        self.assertEqual(got["cap-other"][0], "INFO")
        self.assertEqual(got["throttling-gate"][0], "TODO")

    def test_cap_credited_to_adaptive_cooler_when_budget_unreadable(self):
        def edit(rec):
            for s in rec["samples"]:
                s["ppm"] = None
        got, _ = verdict(trace(edit=edit))
        self.assertEqual(got["cap-engaged"][0], "PASS")
        self.assertIn("unreadable", got["cap-engaged"][1])
        self.assertEqual(got["cap-released"][0], "PASS")

    def test_abort_path(self):
        got, (overall, code) = verdict(trace(abort_at=120))
        self.assertEqual(got["safety-stop"][0], "ABORTED")
        self.assertIn("stopped early", got["load-ran"][1])
        self.assertEqual((overall, code), ("ABORTED", 100))

    def test_charging_limit_not_applied(self):
        self.assertEqual(self.status(trace(bcct_limit=65535), "bcct-limit"), "FAIL")

    def test_shutdown_cooler_engaged(self):
        def edit(rec):
            i = next(i for i, cd in enumerate(rec["header"]["topology"]["cdevs"]) if cd["type"] == "mtktscpu-sysrst")
            rec["samples"][200]["c"][i] = 1
        got, _ = verdict(trace(edit=edit))
        self.assertEqual(got["no-shutdown"][0], "FAIL")
        self.assertEqual(got["mtktscpu-sysrst"][0], "FAIL")

    def test_reboot_detected(self):
        def edit(rec):
            rec["footer"]["boot_id"] = "ffff0000"
        self.assertEqual(self.status(trace(edit=edit), "no-shutdown"), "FAIL")

    def test_guard_shutdown_request(self):
        def edit(rec):
            rec["samples"][100]["guard_shutdown"] = True
        self.assertEqual(self.status(trace(edit=edit), "no-shutdown"), "FAIL")

    def test_peer_restarted(self):
        def edit(rec):
            for s in rec["samples"][150:]:
                s["peer"] = [5555]
        self.assertEqual(self.status(trace(edit=edit), "daemons"), "FAIL")

    def test_load_left_behind(self):
        def edit(rec):
            rec["footer"]["workers_left"] = [777]
        self.assertEqual(self.status(trace(edit=edit), "load-gone"), "FAIL")

    def test_wakelock_left_behind(self):
        def edit(rec):
            rec["footer"]["wakelock_held"] = True
        self.assertEqual(self.status(trace(edit=edit), "load-gone"), "FAIL")

    def test_missing_footer(self):
        got, (overall, _) = verdict(trace(footer=False))
        self.assertEqual(got["trace"][0], "FAIL")
        self.assertEqual(overall, "FAIL")

    def test_workers_died_early(self):
        def edit(rec):
            for s in rec["samples"][50:250]:
                s["workers"] = 2
        self.assertEqual(self.status(trace(edit=edit), "load-ran"), "FAIL")

    def test_worker_as_root_or_not_niced(self):
        for field, value in (("uid", 0), ("nice", 0), ("cpus", [0, 1, 2, 3])):
            def edit(rec):
                rec["events"][0]["procs"][1][field] = value
            with self.subTest(field):
                self.assertEqual(self.status(trace(edit=edit), "load-ran"), "FAIL")

    def test_policy_differs_in_the_trace(self):
        def edit(rec):
            z = next(z for z in rec["header"]["topology"]["zones"] if z["type"] == "mtktscpu")
            z["bound"] = [[51000, c] if c == "cpu_adaptive_0" else [t, c] for t, c in z["bound"]]
        self.assertEqual(self.status(trace(edit=edit), "policy-loaded"), "FAIL")

    def test_empty_trace(self):
        got, (overall, _) = verdict("")
        self.assertEqual(overall, "FAIL")

    def test_report_names_reached_and_unreached(self):
        import io
        buf = io.StringIO()
        code = tl.report(tl.judge(tl.parse_trace(trace())), buf)
        last = buf.getvalue().splitlines()[-1]
        self.assertTrue(last.startswith("VERDICT PASS"), last)
        self.assertIn("cpu_adaptive_1", last.split("not reached:")[1])
        self.assertEqual(code, 0)


class Transport(unittest.TestCase):
    def test_phone_call_sends_the_script_and_a_heartbeat(self):
        seen = {}

        class R:
            returncode, stdout, stderr = 0, b'{"ok": 1}\n', b""

        def run(argv, input=None, capture_output=None, timeout=None):
            seen.update(argv=argv, input=input)
            return R()
        real = tl.subprocess.run
        tl.subprocess.run = run
        try:
            r, _ = tl.phone("start", ["--load-seconds", "600"])
        finally:
            tl.subprocess.run = real
        self.assertEqual(seen["argv"][:2], [str(tl.ROOT / "tools/flip"), "ssh"])
        self.assertEqual(seen["argv"][2], "touch /run/flip-heartbeat 2>/dev/null; python3 -I - start --load-seconds 600")
        self.assertEqual(seen["input"], (CODE / "thermal_phone.py").read_bytes())
        self.assertEqual(tl.last_json(r.stdout.decode()), {"ok": 1})

    def test_options(self):
        self.assertEqual(tl.split_args(["--load-seconds", "600", "--interval", "2", "--out", "x", "--keep"]),
                         (["--load-seconds", "600", "--interval", "2.0"], "x", True))
        with self.assertRaises(SystemExit):
            tl.split_args(["--load-seconds", "ten"])
        cfg = tp.parse_args(["--load-seconds", "600", "--interval", "2.0"])
        self.assertEqual((cfg["load"], cfg["interval"], cfg["cooldown"]), (600, 2.0, tp.DEFAULTS["cooldown"]))


# ---------------------------------------------------------------------------------------------------------------
# Load workers, watchdogs, the controller (real processes on this host)

def alive(pid):
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return False


def wait_gone(pids, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not any(alive(p) for p in pids):
            return True
        time.sleep(0.05)
    return False


class Workers(FixtureCase):
    def token(self):
        return "%s-test%d-%d" % (tp.MARKER, os.getpid(), int(time.monotonic() * 1000))

    def test_workers_are_niced_pinned_and_cpu_limited(self):
        token = self.token()
        procs = tp.start_workers([0], 5, token)
        try:
            pids = self.started(token, 2)
            self.assertEqual(len(pids), 2)                    # timeout and its shell
            for pid in pids:
                with open("/proc/%d/limits" % pid) as f:
                    cpu = next(line for line in f if line.startswith("Max cpu time")).split()
                self.assertEqual(cpu[3:5], ["10", "11"])      # cap (5 + 3) + 2, hard +1
                with open("/proc/%d/stat" % pid) as f:
                    self.assertEqual(int(f.read().split(")")[-1].split()[16]), 19)   # nice
                self.assertEqual(os.sched_getaffinity(pid), {0})
        finally:
            self.assertEqual(tp.stop_workers(procs, token), [])

    def started(self, token, count):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and len(tp.workers_alive(token)) < count:
            time.sleep(0.02)
        return tp.workers_alive(token)

    def test_wall_clock_watchdog_ends_workers_without_the_controller(self):
        token = self.token()
        tp.start_workers([0, 0], 1, token)                    # nobody stops them: timeout at 1 + 3 s
        pids = self.started(token, 4)
        self.assertEqual(len(pids), 4)
        time.sleep(2.0)
        self.assertTrue(all(alive(p) for p in pids), "ended before the cap")
        self.assertTrue(wait_gone(pids, 4.0), "workers outlived the wall-clock cap")

    def test_kernel_cpu_limit_ends_a_busy_worker_on_its_own(self):
        # The same limits a worker gets, without the timeout wrapper: the kernel alone must end it.
        pr = subprocess.Popen(["sh", "-c", "while :; do :; done"], preexec_fn=tp.worker_preexec(0, 2, None))
        try:
            pr.wait(timeout=8)
        except subprocess.TimeoutExpired:
            pr.kill()
            pr.wait()
            self.fail("busy worker outlived RLIMIT_CPU (2 s)")
        self.assertIn(pr.returncode, (-signal.SIGXCPU, -signal.SIGKILL))

    def test_worker_dies_with_its_watchdog(self):
        # coreutils timeout (GNU 9.7 on the phone) gives its child a parent-death signal: killing the wrapper
        # ends the busy loop too
        token = self.token()
        procs = tp.start_workers([0], 30, token)
        shells = [p for p in self.started(token, 2) if p != procs[0].pid]
        self.assertEqual(len(shells), 1)
        os.kill(procs[0].pid, signal.SIGKILL)
        procs[0].wait()
        self.assertTrue(wait_gone(shells, 2.0), "worker survived its timeout wrapper")

    def test_stop_never_signals_a_reaped_worker_group(self):
        pr = subprocess.Popen(["true"])
        while pr.poll() is None:                              # reaped here, as workers_running() does
            time.sleep(0.01)
        sent = []
        real = tp.os.killpg
        tp.os.killpg = lambda pid, sig: sent.append(pid)
        try:
            self.assertEqual(tp.stop_workers([pr], self.token(), wait_s=0.1), [])
        finally:
            tp.os.killpg = real
        self.assertEqual(sent, [])

    def test_workers_drop_to_nobody_on_the_phone(self):
        r, w = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(r)
            calls = []
            tp.os.setgroups = lambda g: calls.append(("setgroups", list(g)))
            tp.os.setgid = lambda g: calls.append(("setgid", g))
            tp.os.setuid = lambda u: calls.append(("setuid", u))
            try:
                tp.worker_preexec(None, 30, tp.WORKER_UID)()
            finally:
                os.write(w, json.dumps(calls).encode())
                os._exit(0)
        os.close(w)
        data = b""
        while True:
            chunk = os.read(r, 4096)
            if not chunk:
                break
            data += chunk
        os.waitpid(pid, 0)
        self.assertEqual(json.loads(data), [["setgroups", []], ["setgid", 65534], ["setuid", 65534]])
        self.assertEqual(tp.WORKER_UID, 65534)

    def test_phone_mode_asks_for_nobody(self):
        seen = []
        real = tp.worker_preexec
        tp.worker_preexec = lambda cpu, secs, uid: seen.append(uid) or (lambda: None)
        tp.FIXTURE = False
        try:
            procs = tp.start_workers([0], 1, self.token())
        finally:
            tp.worker_preexec, tp.FIXTURE = real, True
        for pr in procs:
            pr.kill()
            pr.wait()
        self.assertEqual(seen, [65534])


class Wakelock(FixtureCase):
    def test_kernel_wakelock_writes(self):
        real = self.saved[4]
        self.assertTrue(real(True, 2.5))
        self.assertEqual((self.fx.root / "sys/power/wake_lock").read_text(), "flip-thermal-load 2500000000")
        self.assertTrue(tp.wakelock_held())
        self.assertTrue(real(False))
        self.assertEqual((self.fx.root / "sys/power/wake_unlock").read_text(), "flip-thermal-load")

    def test_uptime_and_boot_readers(self):
        self.assertEqual(self.saved[5](), 1000.0)
        self.assertEqual(tp.boot_id(), "abcd1234")
        self.assertEqual(tp.boot_mode(), 0)


class Controller(FixtureCase):
    def run_control(self, cfg, sleep=None):
        topo = tp.discover()
        out = open(self.tmp.name + "/run.jsonl", "w")
        os.makedirs(tp.RUN_DIR, mode=0o700, exist_ok=True)   # as the tool makes it (an owned private run)
        kw = {"sleep": sleep} if sleep else {}
        tp.control(cfg, topo, {}, out, tp.RUN_DIR + "/status.json", **kw)
        out.close()
        return Path(self.tmp.name + "/run.jsonl").read_text()

    def test_full_cycle_leaves_nothing(self):
        text = self.run_control(self.cfg(baseline=0.4, load=1.5, cooldown=3, interval=0.2, settle=0.4, workers=2))
        tr = tl.parse_trace(text)
        self.assertEqual(tp.workers_alive(run_token()), [])   # checked here, not trusted
        self.assertEqual(tr["footer"]["workers_left"], [])
        self.assertTrue(tr["footer"]["back_near_start"])
        load = [s for s in tr["samples"] if s["phase"] == "load"]
        self.assertTrue(load and all(s["workers"] == 2 for s in load), [s["workers"] for s in load])
        procs = tr["events"][0]["procs"]
        self.assertEqual([(w["uid"], w["nice"], w["cpus"]) for w in procs], [(os.getuid(), 19, [0]), (os.getuid(), 19, [1])])
        self.assertEqual((self.fx.root / "sys/power/wake_unlock").read_text(), tp.WAKELOCK)
        self.assertTrue(tr["footer"]["wakelock_taken"] and tr["footer"]["wakelock_released"])
        self.assertFalse(tr["footer"]["wakelock_held"])
        got, _ = verdict(text)
        for item in ("load-ran", "load-gone", "no-shutdown", "daemons", "policy-loaded", "temperatures-back"):
            self.assertEqual(got[item][0], "PASS", (item, got[item]))
        self.assertEqual(json.loads(Path(tp.RUN_DIR + "/status.json").read_text())["state"], "done")

    def test_abort_stops_the_load_at_once(self):
        calls = {"n": 0}

        def sleep(s):
            calls["n"] += 1
            if calls["n"] == 6:                                 # during the load
                self.fx.zone("mtktscpu", 85000)
            time.sleep(s)
        text = self.run_control(self.cfg(baseline=0.4, load=30, cooldown=1, interval=0.2, settle=0.4, workers=1),
                                sleep=sleep)
        tr = tl.parse_trace(text)
        ab = [e for e in tr["events"] if e["what"] == "abort"]
        self.assertEqual(len(ab), 1)
        self.assertIn("mtktscpu 85000", ab[0]["reason"])
        self.assertEqual(ab[0]["left"], [])
        hot = next(s for s in tr["samples"] if tl.Series(tr["header"], [s]).temp(s, "mtktscpu") == 85000)
        self.assertEqual(hot["phase"], "load")
        self.assertLess(ab[0]["t"] - hot["t"], 0.5)
        self.assertTrue(all(s["phase"] != "load" for s in tr["samples"] if s["t"] > ab[0]["t"]))
        self.assertEqual(tp.workers_alive(run_token()), [])
        got, (overall, _) = verdict(text)
        self.assertEqual(overall, "ABORTED", {k: v for k, v in got.items() if v[0] == "FAIL"})

    def test_each_safety_reason_aborts(self):
        topo = tp.discover()
        start = tp.sample(topo)
        self.assertIsNone(tp.abort_reason(topo, tp.sample(topo), start))
        cases = [
            (lambda: self.fx.zone("mtktsAP", 55000), "mtktsAP 55000"),
            (lambda: self.fx.zone("mtktsbattery", 45000), "mtktsbattery 45000"),
            (lambda: self.fx.put("sys/class/power_supply/battery/temp", "450"), "battery 450"),
            (lambda: self.fx.zone("mtktscpu", -127000), "mtktscpu sensor lost"),
            (lambda: self.fx.cooler("mtktsAP-sysrst", 1), "mtktsAP-sysrst engaged"),
            (lambda: self.fx.put("run/flip-modem.sock.calls", "+FLIPCALL: ringing\n"), "call in progress"),
            (lambda: self.fx.put("run/flip-battery-guard.status", json.dumps({"valid": True,
                                                                              "shutdown_requested": True})),
             "guard requested"),
            (lambda: self.fx.put("proc/%d/comm" % PEER, "gone\n"), "thermalloadalgod changed"),
            (lambda: self.fx.put("sys/class/power_supply/battery/capacity", "14"), "battery level 14%"),
        ]
        for make, needle in cases:
            with self.subTest(needle):
                self.tearDown()
                self.setUp()
                topo = tp.discover()
                start = tp.sample(topo)
                make()
                why = tp.abort_reason(topo, tp.sample(topo, {"peer": start["peer"], "guard": start["guard"]}), start)
                self.assertIsNotNone(why)
                self.assertIn(needle, why)


class Ended(unittest.TestCase):
    def test_a_zombie_with_the_records_start_is_the_controller_ended(self):
        # stop and cleanup read a killed or finished controller that is not yet reaped as dead, not unknown
        pid = os.fork()
        if pid == 0:
            os._exit(0)
        try:
            stat_path = "/proc/%d/stat" % pid
            deadline = time.monotonic() + 5
            while Path(stat_path).read_text().rpartition(")")[2].split()[0] != "Z" and time.monotonic() < deadline:
                time.sleep(0.01)
            fields = Path(stat_path).read_text().rpartition(")")[2].split()
            self.assertEqual(fields[0], "Z")
            boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            self.assertTrue(tp.ended(pid, {"start": int(fields[19]), "boot": boot}))
            self.assertFalse(tp.ended(pid, {"start": int(fields[19]) + 1, "boot": boot}))    # another process
            self.assertFalse(tp.ended(pid, {"start": int(fields[19]), "boot": "0" * 8 + boot[8:]}))
            me = Path("/proc/self/stat").read_text().rpartition(")")[2].split()[19]
            self.assertFalse(tp.ended(os.getpid(), {"start": int(me), "boot": boot}))           # alive
        finally:
            os.waitpid(pid, 0)

    def test_a_long_command_line_neither_hides_a_worker_nor_stops_the_scan(self):
        # A compiler's argv on a busy host passed 4096 bytes and made every strict scan "incomplete" (load-gone
        # FAIL in full-suite runs); a worker's token past the first page must still be found.
        token = tp.MARKER + "-" + os.urandom(4).hex()
        unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "x" * 6000])
        worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "y" * 6000, token])
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and token.encode() not in Path(
                    "/proc/%d/cmdline" % worker.pid).read_bytes():
                time.sleep(0.01)
            self.assertEqual(tp.workers_alive(token, strict=True), [worker.pid])
        finally:
            for p in (unrelated, worker):
                p.kill()
                p.wait()
        self.assertEqual(tp.workers_alive(token, strict=True), [])


class Detached(FixtureCase):
    def setUp(self):
        super().setUp()
        tp.LIMITS.update(load=(1, 1800), cooldown=(1, 1200), baseline=(0, 120), interval=(0.1, 5.0))

    def call(self, fn, *args):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = fn(*args)
        return code, buf.getvalue()

    def status(self):
        return json.loads(self.call(tp.cmd_status)[1])

    def test_detached_run_completes_and_cleans_up(self):
        code, out = self.call(tp.cmd_start, self.cfg(baseline=0.3, load=1, cooldown=2, interval=0.2, settle=0.4,
                                                     workers=1))
        self.assertEqual(code, 0, out)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and self.status()["alive"]:
            time.sleep(0.2)
        st = self.status()
        self.assertFalse(st["alive"])
        self.assertEqual(st["status"]["state"], "done")
        code, text = self.call(tp.cmd_collect)
        tr = tl.parse_trace(text)
        self.assertEqual(tr["collect"]["workers_left"], [])
        got, _ = verdict(text)
        self.assertEqual(got["load-gone"][0], "PASS")
        self.assertEqual(got["load-ran"][0], "PASS")
        self.assertEqual(self.call(tp.cmd_cleanup)[0], 0)
        self.assertFalse(os.path.exists(tp.RUN_DIR))

    def test_refused_start_leaves_nothing(self):
        self.fx.put("run/flip-modem.sock.calls", "+FLIPCALL: active\n")
        code, out = self.call(tp.cmd_start, self.cfg(load=1, cooldown=1))
        self.assertEqual(code, 3)
        self.assertFalse(json.loads(out)["admitted"])
        self.assertFalse(os.path.exists(tp.RUN_DIR))

    def test_killed_controller_still_ends_the_load(self):
        code, out = self.call(tp.cmd_start, self.cfg(baseline=0.2, load=2, cooldown=5, interval=0.2, settle=5,
                                                     workers=2))
        self.assertEqual(code, 0, out)
        pid = json.loads(out)["started"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and "load-start" not in Path(tp.RUN_DIR + "/run.jsonl").read_text():
            time.sleep(0.05)
        workers = tp.workers_alive(run_token())
        self.assertEqual(len(workers), 4)
        os.kill(pid, signal.SIGKILL)                           # the controller dies without cleaning up
        self.assertTrue(wait_gone(workers, 2 + 3 + 2), "load outlived its cap after the controller died")
        code, out = self.call(tp.cmd_stop)
        res = json.loads(out)
        self.assertEqual(res["workers_left"], [])
        self.assertTrue(res["wakelock_released"])
        self.assertEqual(self.call(tp.cmd_cleanup)[0], 0)

    def test_stop_ends_a_running_controller(self):
        code, out = self.call(tp.cmd_start, self.cfg(baseline=0.2, load=60, cooldown=60, interval=0.2, settle=60,
                                                     workers=1))
        self.assertEqual(code, 0, out)
        pid = json.loads(out)["started"]
        time.sleep(1.0)
        self.assertTrue(tp.workers_alive(run_token()))
        code, out = self.call(tp.cmd_stop)
        self.assertEqual(json.loads(out)["workers_left"], [])
        self.assertFalse(self.status()["alive"])
        tr = tl.parse_trace(Path(tp.RUN_DIR + "/run.jsonl").read_text())
        self.assertEqual(tr["footer"]["stopped"], "stop request")      # revision3: a published stop request, not a signal
        self.assertEqual(verdict(Path(tp.RUN_DIR + "/run.jsonl").read_text())[0]["safety-stop"][0], "ABORTED")


if __name__ == "__main__":
    unittest.main()
