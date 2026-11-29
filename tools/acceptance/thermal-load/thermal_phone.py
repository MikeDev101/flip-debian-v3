#!/usr/bin/env python3
"""Phone side of the thermal load acceptance run (README.md in this directory).

Sent to the phone on standard input by thermal_load.py (`python3 -I - COMMAND ...`); nothing is installed.
  check      admission only (read-only): prints {"admitted": ..., "refusals": [...], "facts": {...}}
  start      admission, then a detached controller (its own session): baseline, bounded CPU load, cool-down,
             one JSON line per sample in /run/flip-thermal-load/run.jsonl; prints {"started": PID} and returns
  status     the controller's state (running/done/stopped) without touching the run
  collect    the trace plus a final record (boot, uptime, leftover workers, wake lock), read-only
  stop       requests an owned controller stop; exact-run worker fallback, unknown ownership refuses
  cleanup    removes /run/flip-thermal-load once the controller has ended

Every value of the stock policy is named with its source next to it. Safety: the load stops at once at the first
abort reading (ABORT_MC, BATTERY_ABORT_DC: all below every stock shutdown trip), and the workers die after the cap
whatever happens to this controller or the host: a wall-clock `timeout -s KILL` around each worker, a kernel
RLIMIT_CPU on each worker, and the controller itself; the wake lock carries a kernel timeout.

FLIP_ROOT (host tests only): a fixture tree replacing /sys, /proc/driver, /proc/ppm, /run and /proc/<pid> of the
daemons. Load workers are always real processes; under FLIP_ROOT they keep the caller's user.
"""
import errno
import json
import os
import re
import resource
import signal
import stat
import subprocess
import sys
import time

sys.dont_write_bytecode = True

ROOT = os.environ.get("FLIP_ROOT", "")
FIXTURE = bool(ROOT)
RUN_DIR = ROOT + "/run/flip-thermal-load"
MARKER = "flip-thermal-load-worker"      # in every worker's argv: how leftovers are found, from any run
WAKELOCK = "flip-thermal-load"
WORKER_UID = 65534                       # nobody (build/rootfs/etc/passwd)

# ---------------------------------------------------------------------------------------------------------------
# Stock policy of this phone. Source: stock vendor image /etc/.tp/thermal.conf (the file build/android-rt/vendor/etc/
# .tp/thermal.conf, SHA256 45642466e1567b377af4eab6c6fe7f21f58ff59e4a15204c26f9f0780f37b522, obfuscated; decoded by
# README "Decoding the policy"). Loaded on the phone by the stock thermal_manager/libmtcloader.so (etc/init.d/
# flip-thermal). Temperatures in m°C.
# Sec_RTP: /proc/driver/thermal/tz* "<n> <temp> <hyst> <cooler> ... <polling ms>"; zone type from the GPL kernel
# (kernel-4.14/drivers/misc/mediatek/thermal/common/thermal_zones: tzcpu=mtktscpu, tzbts=mtktsAP,
# tzbtspa=mtktsbtsmdpa, tzpa=mtktspa, tzts1..4 keep their proc name, mtk_tsAll.c).
STOCK_TRIPS = {
    "mtktscpu": [(117000, "mtktscpu-sysrst"), (95000, "mtk-cl-cam-urgent"), (50000, "cpu_adaptive_0"),
                 (49000, "cpu_adaptive_1"), (48000, "cpu_adaptive_2")],
    "mtktspmic": [(136000, "mtktspmic-sysrst")],
    "mtktsbattery": [(60000, "mtktsbattery-sysrst"), (57000, "mtk-cl-cam01")],
    "mtktspa": [(120000, "mtktspa-sysrst")],
    "mtktscharger": [(120000, "mtktscharger-sysrst")],
    "mtktswmt": [(120000, "mtktswmt-sysrst")],
    "mtktsAP": [(100000, "mtktsAP-sysrst"), (90000, "mtk-cl-kshutdown06"), (61000, "mtk-cl-cam00"),
                (46000, "mtk-cl-adp-fps"), (42000, "mtk-cl-bcct02"), (40000, "mtk-cl-bcct01"), (38000, "mtk-cl-bcct00")],
    # The tzbtspa line also lists mdoff 110, noIMS 100 and adp-mutt 70 °C, but its trip count is 1: only the
    # first trip is armed (the kernel registers <n> trips).
    "mtktsbtsmdpa": [(120000, "mtk-cl-kshutdown07")],
    "tzts1": [(150000, "mtk-cl-kshutdown00")], "tzts2": [(150000, "mtk-cl-kshutdown01")],
    "tzts3": [(150000, "mtk-cl-kshutdown02")], "tzts4": [(150000, "mtk-cl-kshutdown03")],
}
STOCK_POLL_MS = {"mtktscpu": 500, "mtktspmic": 1000, "mtktsbattery": 1000, "mtktspa": 2000, "mtktscharger": 2000,
                 "mtktswmt": 1000, "mtktsAP": 1000, "mtktsbtsmdpa": 1000, "tzts1": 1000, "tzts2": 1000,
                 "tzts3": 1000, "tzts4": 1000}
# The /proc/driver/thermal name each zone's policy line is written to (Sec_RTP), for checking these tables
# against the stock file (thermal_load.py policy).
STOCK_PROC_ZONE = {"tzcpu": "mtktscpu", "tzpmic": "mtktspmic", "tzbattery": "mtktsbattery", "tzpa": "mtktspa",
                   "tzcharger": "mtktscharger", "tzwmt": "mtktswmt", "tzbts": "mtktsAP", "tzbtspa": "mtktsbtsmdpa",
                   "tzts1": "tzts1", "tzts2": "tzts2", "tzts3": "tzts3", "tzts4": "tzts4"}
# Sec_CD_TM: /proc/mtkcooler/<cooler> "<zone> <threshold> EXIT <m°C>". Per the GPL monitor (mtk_thermal_monitor.c
# mtk_cooling_wrapper_set_cur_state, _mtkthermal_check_cooler_conditions) a cooler turns on when its zone is at or
# above the trip AND every condition zone is strictly above its threshold, and once on it stays on until its zone
# is at or below trip - EXIT. Coolers not listed have no condition and no EXIT (on/off exactly at the trip).
STOCK_COOLER_CONDITIONS = {
    "mtk-cl-cam-urgent": {"EXIT": 5000}, "cpu_adaptive_0": {"EXIT": 5000},
    "cpu_adaptive_1": {"mtktsAP": 46000, "EXIT": 1000}, "cpu_adaptive_2": {"mtktsAP": 48000, "EXIT": 1000},
    "mtk-cl-cam01": {"EXIT": 3000}, "mtk-cl-cam00": {"EXIT": 6000}, "mtk-cl-adp-fps": {"EXIT": 2000},
    "mtk-cl-bcct02": {"EXIT": 2000}, "mtk-cl-bcct01": {"EXIT": 2000}, "mtk-cl-bcct00": {"EXIT": 2000},
    "mtk-cl-mdoff": {"EXIT": 3000}, "mtk-cl-noIMS": {"EXIT": 2000}, "mtk-cl-adp-mutt": {"EXIT": 2000},
}
# Sec_ITP /proc/driver/thermal/clbcct "0 850 650 550": charging current limit (mA) of bcct00/01/02; 65535 means
# no limit (mtk_cooler_bcct_v1.c cl_bcct_cur_limit).
STOCK_BCCT_MA = {"mtk-cl-bcct00": 850, "mtk-cl-bcct01": 650, "mtk-cl-bcct02": 550}
BCCT_UNLIMITED = 65535
# Sec_ITP /proc/driver/thermal/clctm "2 85000 50000 41000 43000 75000 46000 ...": cATM+ on, MAX_TARGET_TJ,
# STEADY_TARGET_TJ, TRIP_TPCB, STEADY_TARGET_TPCB, MAX_EXIT_TJ, STEADY_EXIT_TJ (mtk_cooler_atm.c tscpu_write_ctm and
# tscpu_read_ctm's labels).
STOCK_CTM = {"ctm": 2, "Target Tj 0": 85000, "Target Tj 2": 50000, "Tpcb 1": 41000, "Tpcb 2": 43000,
             "Exit Tj 0": 75000, "Exit Tj 2": 46000}
# Sec_ITP clatm_setting "id first_step theta_r theta_f budget_change min_cpu max_cpu min_gpu max_gpu" (mW):
# the smallest CPU budget each adaptive cooler may impose (tscpu_write_atm_setting; read back as " m cpu = N").
STOCK_ATM_MIN_CPU_MW = {0: 750, 1: 540, 2: 380}

SHUTDOWN_WORDS = ("sysrst", "kshutdown")         # coolers that reset or power the phone off
DISRUPTIVE = ("mtk-cl-mdoff", "mtk-cl-noIMS")    # take the modem or IMS down (listed, not armed: never expected on)

# Coolers a CPU load is expected to reach below the abort limits, and therefore judged. Everything else in
# STOCK_TRIPS lies above an abort limit (ABORT_MC) and is reported NOT-REACHED by design.
JUDGED = [("mtktscpu", "cpu_adaptive_2"), ("mtktscpu", "cpu_adaptive_1"), ("mtktscpu", "cpu_adaptive_0"),
          ("mtktsAP", "mtk-cl-bcct00"), ("mtktsAP", "mtk-cl-bcct01"), ("mtktsAP", "mtk-cl-bcct02"),
          ("mtktsAP", "mtk-cl-adp-fps")]
REQUIRED = [("mtktscpu", "cpu_adaptive_0"), ("mtktscpu", "cpu_adaptive_1"), ("mtktscpu", "cpu_adaptive_2"),
            ("mtktscpu", "mtktscpu-sysrst"), ("mtktsAP", "mtk-cl-bcct00"), ("mtktsAP", "mtk-cl-bcct01"),
            ("mtktsAP", "mtk-cl-bcct02"), ("mtktsbattery", "mtktsbattery-sysrst")]

# Hard abort (our choice, each below every stock trip that resets, powers off, or limits the camera/modem):
#   CPU 85 °C = stock MAX_TARGET_TJ (clctm), 10 °C under cam-urgent 95, 32 °C under CPU sysrst 117;
#   board (mtktsAP) 55 °C, 6 °C under cam00 61, 35 °C under kshutdown06 90;
#   battery 45 °C, 12 °C under cam01 57, 15 °C under battery sysrst 60 and the battery guard's 60 °C
#     (flip-battery-guard.c, stock BatteryService);
#   PMIC 100 °C (sysrst 136);
#   any other zone with a shutdown trip (PA, charger, WMT, PA board sensor, tzts1..4): that trip - 20 °C.
ABORT_MC = {"mtktscpu": 85000, "mtktsAP": 55000, "mtktsbattery": 45000, "mtktspmic": 100000}
ABORT_FALLBACK_MARGIN_MC = 20000
BATTERY_ABORT_DC = 450
BATTERY_ABORT_LEVEL = 15
VALID_MC = (-40000, 200000)      # outside: the sensor is unavailable (−127 °C is the kernel's "no sensor")
# This complete thermal acceptance requires both stock RF metadata and PMIC
# feedback. An unavailable RF feed is not a cold PA; no bridge is invented here.
REQUIRED_SENSORS = ("mtktspa", "mtktspmic")


def release_point(cooler, trip):
    return trip - STOCK_COOLER_CONDITIONS.get(cooler, {}).get("EXIT", 0)


def stock_trip(zone, cooler):
    for temp, name in STOCK_TRIPS.get(zone, ()):
        if name == cooler:
            return temp
    return None


# Start window: every judged cooler starts released, the battery cool, the phone idle.
START = {
    "cpu_max_mc": release_point("cpu_adaptive_0", 50000),        # 45 °C: all CPU adaptive coolers released
    "board_max_mc": release_point("mtk-cl-bcct00", 38000),       # 36 °C: all charging coolers released
    "battery_min_dc": 150, "battery_max_dc": 350,                # 10 °C below the battery abort
    "level_min": 30, "runnable_max": 2.0,
}
LIMITS = {"load": (30, 1800), "cooldown": (60, 1200), "baseline": (5, 120), "interval": (0.5, 5.0),
          "total": 2400}  # total < flip-deadman's 2700 s host heartbeat timeout
DEFAULTS = {"load": 1200, "cooldown": 900, "baseline": 10, "interval": 1.0, "settle": 30}


def abort_limit(zone):
    if zone in ABORT_MC:
        return ABORT_MC[zone]
    shut = [t for t, c in STOCK_TRIPS.get(zone, ()) if any(w in c for w in SHUTDOWN_WORDS)]
    return min(shut) - ABORT_FALLBACK_MARGIN_MC if shut else None


def is_shutdown(cooler):
    return any(w in cooler for w in SHUTDOWN_WORDS)


# ---------------------------------------------------------------------------------------------------------------
# Reading the system

def p(path):
    return ROOT + path


def read(path, limit=65536):
    try:
        with open(path, "rb") as f:
            return f.read(limit).decode("utf-8", "replace")
    except OSError:
        return None


def read_int(path):
    text = read(path)
    try:
        return int(text.strip().split()[0]) if text and text.strip() else None
    except ValueError:
        return None


def listdir(path):
    try:
        return os.listdir(path)
    except OSError:
        return []


def natural(name):
    m = re.search(r"(\d+)$", name)
    return (name[:m.start()] if m else name, int(m.group(1)) if m else -1)


def cpu_list(text):
    """'0-3' or '0,2-3' -> [0, 1, 2, 3]; None if unreadable."""
    if text is None or not text.strip():
        return None
    out = []
    try:
        for part in text.strip().split(","):
            a, _, b = part.partition("-")
            out.extend(range(int(a), int(b or a) + 1))
    except ValueError:
        return None
    return out


def valid_mc(v):
    return v is not None and VALID_MC[0] <= v <= VALID_MC[1]


def discover():
    """Thermal zones (type, trips, bindings), cooling devices and cpufreq policies, by sysfs index."""
    base = p("/sys/class/thermal")
    zones, cdevs = [], []
    for name in sorted(listdir(base), key=natural):
        d = base + "/" + name
        if name.startswith("thermal_zone"):
            trips = []
            k = 0
            while os.path.exists("%s/trip_point_%d_temp" % (d, k)):
                trips.append(read_int("%s/trip_point_%d_temp" % (d, k)))
                k += 1
            binds = []
            for entry in sorted(listdir(d), key=natural):
                m = re.fullmatch(r"cdev(\d+)", entry)
                if not m:
                    continue
                try:
                    target = os.path.basename(os.readlink(d + "/" + entry))
                except OSError:
                    continue
                binds.append([read_int("%s/cdev%s_trip_point" % (d, m.group(1))), target])
            zones.append({"node": name, "type": (read(d + "/type") or "").strip(), "trips": trips, "binds": binds})
        elif name.startswith("cooling_device"):
            cdevs.append({"node": name, "type": (read(d + "/type") or "").strip(),
                          "max_state": read_int(d + "/max_state")})
    names = {c["node"]: c["type"] for c in cdevs}
    for z in zones:   # bindings as (trip temperature, cooler type)
        z["bound"] = [[z["trips"][t] if t is not None and 0 <= t < len(z["trips"]) else None, names.get(n)]
                      for t, n in z["binds"]]
        del z["binds"]
    policies = []
    pbase = p("/sys/devices/system/cpu/cpufreq")
    for name in sorted(listdir(pbase), key=natural):
        if name.startswith("policy"):
            d = pbase + "/" + name
            policies.append({"node": name, "cpus": cpu_list(read(d + "/related_cpus")),
                             "cpuinfo_max": read_int(d + "/cpuinfo_max_freq"),
                             "cpuinfo_min": read_int(d + "/cpuinfo_min_freq")})
    return {"zones": zones, "cdevs": cdevs, "policies": policies,
            "present": cpu_list(read(p("/sys/devices/system/cpu/present")))}


def mtkcooler(cooler):
    """/proc/mtkcooler/<cooler>: {condition: threshold}; None if unreadable."""
    text = read(p("/proc/mtkcooler/" + cooler))
    if text is None:
        return None
    return {m.group(1): int(m.group(2)) for m in re.finditer(r"(\S+) val=-?\d+ threshold=(-?\d+)", text)}


def parse_ctm(text):
    out = {}
    for line in (text or "").splitlines():
        m = re.fullmatch(r"\s*(.*?)\s+(-?\d+)\s*", line)
        if m:
            out[m.group(1)] = int(m.group(2))
    return out


def parse_atm_min_cpu(text):
    out = {}
    for m in re.finditer(r"cpu_adaptive_0*(\d+)\s*\n(?:.*\n)*? m cpu = (-?\d+)", text or ""):
        out[int(m.group(1))] = int(m.group(2))
    return out


def parse_bcct(text):
    """/proc/driver/thermal/clbcct: {"limit": cur_limit, "coolers": {name: [mA, state]}}; None if unreadable."""
    if text is None:
        return None
    m = re.search(r"^curr_limit (-?\d+)$", text, re.M)
    coolers = {mm.group(1): [int(mm.group(2)), int(mm.group(3))]
               for mm in re.finditer(r"^(mtk-cl-bcct\d+) (-?\d+) mA, state (\d+)$", text, re.M)}
    return {"limit": int(m.group(1)) if m else None, "coolers": coolers}


def parse_ppm():
    lim = read(p("/proc/ppm/policy/thermal_limit"))
    cur = read(p("/proc/ppm/policy/thermal_cur_power"))
    if lim is None and cur is None:
        return None

    def num(text, label):
        m = re.search(re.escape(label) + r"\s*=\s*(-?\d+)", text or "")
        return int(m.group(1)) if m else None
    return {"limit": num(lim, "limited power"), "active": num(lim, "PPM thermal activate"),
            "cur": num(cur, "current power"), "max": num(cur, "max power")}


def policy_check(topo, conditions=None, ctm=None, atm=None, bcct=None):
    """Compare the live policy with the stock one. Returns (mismatches, other, unverified, absent): mismatches
    concern what this run relies on (REQUIRED/JUDGED bindings, their conditions, clctm, clatm_setting, clbcct);
    other are differences elsewhere in the stock table (reported as a defect, the run can still judge its own
    coolers); absent are stock coolers this kernel does not expose (reported, never invented)."""
    mismatches, other, unverified, absent = [], [], [], []
    cooler_types = {c["type"] for c in topo["cdevs"]}
    by_type = {}
    for z in topo["zones"]:
        by_type.setdefault(z["type"], z)
    must = set(REQUIRED) | set(JUDGED)
    for zone, trips in STOCK_TRIPS.items():
        z = by_type.get(zone)
        for temp, cooler in trips:
            if cooler not in cooler_types:
                absent.append("%s:%s" % (zone, cooler))
                continue
            if z is None:
                (mismatches if (zone, cooler) in must else other).append("%s zone missing (%s)" % (zone, cooler))
                continue
            if [temp, cooler] not in z["bound"]:
                live = [t for t, c in z["bound"] if c == cooler]
                (mismatches if (zone, cooler) in must else other).append(
                    "%s:%s bound at %s, stock %d" % (zone, cooler, live or "nothing", temp))
    for zone, cooler in REQUIRED:
        if "%s:%s" % (zone, cooler) in absent:
            mismatches.append("%s:%s required but absent" % (zone, cooler))
    if conditions is None:
        unverified.append("cooler conditions (/proc/mtkcooler unreadable)")
    else:
        for (zone, cooler) in JUDGED:
            if cooler not in cooler_types:
                continue
            live = conditions.get(cooler)
            want = STOCK_COOLER_CONDITIONS.get(cooler, {})
            if live is None:
                unverified.append("/proc/mtkcooler/" + cooler)
            elif live != want:
                mismatches.append("%s conditions %s, stock %s" % (cooler, live, want))
    if ctm is None:
        unverified.append("clctm")
    else:
        for k, v in STOCK_CTM.items():
            if ctm.get(k) != v:
                mismatches.append("clctm %s=%s, stock %d" % (k, ctm.get(k), v))
    if atm is None:
        unverified.append("clatm_setting")
    else:
        for k, v in STOCK_ATM_MIN_CPU_MW.items():
            if atm.get(k) != v:
                mismatches.append("clatm_setting cpu_adaptive_%d min cpu %s, stock %d" % (k, atm.get(k), v))
    if bcct is None:
        unverified.append("clbcct")
    else:
        for name, ma in STOCK_BCCT_MA.items():
            got = bcct["coolers"].get(name)
            if got is None or got[0] != ma:
                mismatches.append("clbcct %s %s mA, stock %d" % (name, got and got[0], ma))
    return mismatches, other, unverified, absent


def proc_entries():
    """(pid, comm, uid list, argv) of every process under the (fixture) /proc root."""
    out = []
    for name in listdir(p("/proc")):
        if not name.isdigit():
            continue
        d = p("/proc/" + name)
        comm = (read(d + "/comm") or "").strip()
        status = read(d + "/status") or ""
        m = re.search(r"^Uid:\s+(.*)$", status, re.M)
        uids = [int(x) for x in m.group(1).split()] if m else []
        out.append((int(name), comm, uids))
    return out


def daemons(known=None):
    """The thermal peer (comm truncated to 15 characters by Linux) and the battery guard (prctl name). With
    `known` (an earlier result), only those PIDs are re-read; a full scan runs when any of them changed."""
    if known is not None:
        same = all((read(p("/proc/%d/comm" % pid)) or "").strip() == comm
                   for key, comm in (("peer", "thermalloadalgo"), ("guard", "flip-batt-guard")) for pid in known[key])
        if same and known["peer"] and known["guard"]:
            return known
    entries = proc_entries()
    peer = [(pid, uids) for pid, comm, uids in entries if comm == "thermalloadalgo"]
    guard = [pid for pid, comm, _ in entries if comm == "flip-batt-guard"]
    return {"peer": [pid for pid, _ in peer], "peer_uids": [uids for _, uids in peer], "guard": guard}


def process_presence(pid):
    """True/present, False/confirmed ENOENT, None/unknown; never an atomic PID handle."""
    if type(pid) is not int or pid <= 1:
        return None
    try:
        mode = os.lstat("/proc/%d" % pid).st_mode       # a real process: never remapped (as workers_alive)
    except FileNotFoundError as error:
        return False if error.errno == errno.ENOENT else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return True if type(mode) is int and stat.S_ISDIR(mode) else None


def workers_alive(token=MARKER, strict=False):
    """Worker argv scan. Strict observation returns None on an incomplete scan and matches the exact token.

    Existing termination callers keep the inherited best-effort prefix scan. Neither mode is an atomic PID handle.
    """
    found = []
    me = os.getpid()
    try:
        names = os.listdir("/proc") if strict else listdir("/proc")
    except OSError:
        return None
    for name in names:
        if not name.isdigit() or int(name) == me:
            continue
        try:
            with open("/proc/%s/cmdline" % name, "rb") as f:
                # Strict reads the whole argv: a token past the first page still counts, and an unrelated long command
                # line (a compiler's, on a busy host) no longer makes the scan incomplete.
                raw = f.read() if strict else f.read(4096)
        except OSError as error:
            # Gone (no entry) or exiting (ESRCH: its memory already released) is no worker left; anything else
            # unreadable keeps the scan incomplete. ESRCH under a loaded host read as "unknown" (2026-11-29).
            if strict and not (error.errno == errno.ESRCH or
                               (error.errno == errno.ENOENT and process_presence(int(name)) is False)):
                return None
            continue
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\0")]
        if any(a == token if strict else a.startswith(token) for a in argv):
            found.append(int(name))
    return sorted(found)


def cleanup_observation(token, termination_left=()):
    """Conservative union: a later scan cannot erase a termination failure; None is never empty."""
    observed = workers_alive(token, strict=True)
    if observed is None:
        return None
    return sorted(set(termination_left) | set(observed))


def battery():
    d = p("/sys/class/power_supply/battery")
    online = {}
    for supply in ("charger", "usb", "ac"):
        v = read_int(p("/sys/class/power_supply/%s/online" % supply))
        if v is not None:
            online[supply] = v
    return {"temp": read_int(d + "/temp"), "level": read_int(d + "/capacity"),
            "status": (read(d + "/status") or "").strip() or None, "current": read_int(d + "/current_now"),
            "voltage": read_int(d + "/voltage_now"), "present": read_int(d + "/present"), "online": online}


def guard_status():
    try:
        return json.loads(read(p("/run/flip-battery-guard.status")) or "")
    except ValueError:
        return None


def calls_idle():
    text = read(p("/run/flip-modem.sock.calls"))
    return None if text is None else "+FLIPCALL: idle" in text


def display():
    flag = read_int(p("/run/flip-device/display"))
    return {"on": flag if flag in (0, 1) else None, "lcd": read_int(p("/sys/class/leds/lcd-backlight/brightness"))}


def boot_mode():
    try:
        with open(p("/proc/device-tree/chosen/atag,boot"), "rb") as f:
            raw = f.read(12)
        return int.from_bytes(raw[8:12], "little") if len(raw) >= 12 else None
    except OSError:
        return None


def boot_id():
    return (read(p("/proc/sys/kernel/random/boot_id")) or "").strip()[:8] or None


def uptime():
    text = read(p("/proc/uptime"))
    try:
        return float(text.split()[0])
    except (AttributeError, IndexError, ValueError):
        return None


def runnable(samples=10, interval=0.2):
    """Other tasks runnable on average (/proc/stat procs_running less this reader) over SAMPLES readings. Not the load
    average: Linux counts tasks in uninterruptible sleep there, and this kernel keeps about 21 driver threads in it
    while idle (ccci, tee, ddp, gauge...; load average about 21 on an idle phone, 2026-11-25), so it never says busy."""
    values = []
    for i in range(samples):
        text = read(p("/proc/stat"))
        line = next((l for l in (text or "").splitlines() if l.startswith("procs_running ")), None)
        try:
            values.append(int(line.split()[1]))
        except (AttributeError, IndexError, ValueError):
            return None
        if i + 1 < samples and not FIXTURE:
            time.sleep(interval)
    return sum(values) / len(values) - 1          # the reader itself is always running (idle phone: 1.0, its ssh)


def sample(topo, known=None):
    """One snapshot; lists follow the header's zone/cdev/policy order."""
    zones = [read_int(p("/sys/class/thermal/%s/temp" % z["node"])) for z in topo["zones"]]
    cdevs = [read_int(p("/sys/class/thermal/%s/cur_state" % c["node"])) for c in topo["cdevs"]]
    freqs = []
    for pol in topo["policies"]:
        d = p("/sys/devices/system/cpu/cpufreq/" + pol["node"])
        freqs.append([read_int(d + "/scaling_cur_freq"), read_int(d + "/scaling_min_freq"),
                      read_int(d + "/scaling_max_freq")])
    d = daemons(known)
    g = guard_status()
    bcct = parse_bcct(read(p("/proc/driver/thermal/clbcct")))
    return {"z": zones, "c": cdevs, "f": freqs, "online": cpu_list(read(p("/sys/devices/system/cpu/online"))),
            "bat": battery(), "ppm": parse_ppm(),
            "bcct": bcct and {"limit": bcct["limit"], "states": {k: v[1] for k, v in bcct["coolers"].items()}},
            "peer": d["peer"], "guard": d["guard"],
            "guard_ok": bool(g and g.get("valid") and g.get("shutdown_requested") is False),
            "guard_shutdown": bool(g and g.get("shutdown_requested")),
            "calls_idle": calls_idle(), "display": display()["on"]}


def zone_temp(topo, snap, zone):
    for z, v in zip(topo["zones"], snap["z"]):
        if z["type"] == zone:
            return v
    return None


def cooler_state(topo, snap, cooler):
    for c, v in zip(topo["cdevs"], snap["c"]):
        if c["type"] == cooler:
            return v
    return None


def required_sensor_error(topo, snap):
    for name in REQUIRED_SENSORS:
        values = [v for z, v in zip(topo["zones"], snap["z"]) if z["type"] == name]
        if len(values) != 1 or not valid_mc(values[0]):
            return "%s required sensor unavailable" % name
    return None


# ---------------------------------------------------------------------------------------------------------------
# Admission

def admission(cfg):
    refusals, facts = [], {}
    if not FIXTURE and os.geteuid() != 0:
        refusals.append("run as root (the workers are started as nobody from here)")
    for key in ("load", "cooldown", "baseline", "interval"):
        lo, hi = LIMITS[key]
        if not lo <= cfg[key] <= hi:
            refusals.append("%s %s outside %s..%s" % (key, cfg[key], lo, hi))
    total = cfg["baseline"] + cfg["load"] + cfg["cooldown"]
    if total > LIMITS["total"]:
        refusals.append("baseline+load+cooldown %ss above %ss (flip-deadman reboots after 2700 s without the host)"
                        % (total, LIMITS["total"]))
    mode = boot_mode()
    facts["boot_mode"] = mode
    if mode is None:
        refusals.append("boot mode unreadable (/proc/device-tree/chosen/atag,boot)")
    elif mode in (8, 9):
        refusals.append("power-off charging boot (mode %d): no thermal peer or GUI in this mode" % mode)
    if os.path.exists(RUN_DIR):
        refusals.append("%s exists: an earlier run was not collected/cleaned (thermal_load.py fetch or stop)" % RUN_DIR)
    left = workers_alive()
    if left:
        refusals.append("load workers already running: %s" % left)

    topo = discover()
    facts["zones"] = len(topo["zones"])
    if not os.path.exists(p("/run/flip-thermal-policy.ready")):
        refusals.append("stock thermal policy not marked loaded (/run/flip-thermal-policy.ready)")
    conds = {c: mtkcooler(c) for _, c in JUDGED}
    conds = None if all(v is None for v in conds.values()) else conds
    ctm_text = read(p("/proc/driver/thermal/clctm"))
    atm_text = read(p("/proc/driver/thermal/clatm_setting"))
    bcct = parse_bcct(read(p("/proc/driver/thermal/clbcct")))
    mism, other, unver, absent = policy_check(topo, conds, ctm_text and parse_ctm(ctm_text),
                                              atm_text and parse_atm_min_cpu(atm_text), bcct)
    facts.update(policy_other_mismatches=other, policy_unverified=unver, policy_absent=absent)
    for m in mism:
        refusals.append("live policy differs from stock: " + m)

    d = daemons()
    facts["peer"] = d["peer"]
    if len(d["peer"]) != 1:
        refusals.append("thermalloadalgod: %d processes, want exactly 1" % len(d["peer"]))
    elif any(u != 1000 for u in d["peer_uids"][0]) or len(d["peer_uids"][0]) != 4:
        refusals.append("thermalloadalgod not running as UID 1000 (Uid: %s)" % d["peer_uids"][0])
    if len(d["guard"]) != 1:
        refusals.append("flip-batt-guard: %d processes, want exactly 1" % len(d["guard"]))
    g = guard_status()
    if not g or not g.get("valid") or g.get("shutdown_requested") is not False or g.get("reason") != "normal":
        refusals.append("battery guard status not valid/normal (/run/flip-battery-guard.status)")

    idle = calls_idle()
    if idle is not True:
        refusals.append("a call is in progress" if idle is False else "call state unreadable (/run/flip-modem.sock.calls)")

    b = battery()
    facts["battery"] = {k: b[k] for k in ("temp", "level", "status", "online")}
    if b["present"] != 1:
        refusals.append("battery not present")
    if b["temp"] is None or not START["battery_min_dc"] <= b["temp"] <= START["battery_max_dc"]:
        refusals.append("battery temperature %s (0.1 °C) outside the start window %d..%d"
                        % (b["temp"], START["battery_min_dc"], START["battery_max_dc"]))
    if b["level"] is None or b["level"] < START["level_min"]:
        refusals.append("battery level %s%% below %d%%" % (b["level"], START["level_min"]))

    snap = sample(topo)
    sensor_error = required_sensor_error(topo, snap)
    if sensor_error:
        refusals.append(sensor_error)
    cpu, board = zone_temp(topo, snap, "mtktscpu"), zone_temp(topo, snap, "mtktsAP")
    facts.update(cpu_mc=cpu, board_mc=board)
    if not valid_mc(cpu) or cpu > START["cpu_max_mc"]:
        refusals.append("CPU %s m°C: want a valid reading at or below %d (all CPU adaptive coolers released)"
                        % (cpu, START["cpu_max_mc"]))
    if not valid_mc(board) or board > START["board_max_mc"]:
        refusals.append("board %s m°C: want a valid reading at or below %d (all charging coolers released)"
                        % (board, START["board_max_mc"]))
    for zone, cooler in JUDGED:
        st = cooler_state(topo, snap, cooler)
        if st:
            refusals.append("%s already engaged" % cooler)
    for c, st in zip(topo["cdevs"], snap["c"]):
        if st and (is_shutdown(c["type"]) or c["type"] in DISRUPTIVE):
            refusals.append("%s engaged before the run" % c["type"])
    for z, v in zip(topo["zones"], snap["z"]):
        lim = abort_limit(z["type"])
        if lim is not None and valid_mc(v) and v >= lim - 10000:
            refusals.append("%s at %d m°C: within 10 °C of its abort limit %d" % (z["type"], v, lim))
    if not topo["policies"]:
        refusals.append("no cpufreq policy")
    for pol, f in zip(topo["policies"], snap["f"]):
        if f[2] is None or pol["cpuinfo_max"] is None or f[2] < pol["cpuinfo_max"]:
            refusals.append("%s already capped (scaling_max %s < cpuinfo_max %s)" % (pol["node"], f[2], pol["cpuinfo_max"]))
    if topo["present"] is None or snap["online"] is None or set(snap["online"]) != set(topo["present"]):
        refusals.append("CPUs online %s, present %s: want all present online" % (snap["online"], topo["present"]))
    ppm = snap["ppm"]
    if ppm and ppm.get("active") == 1 and ppm.get("limit") and ppm.get("max") and ppm["limit"] < ppm["max"]:
        refusals.append("PPM thermal budget already limiting (%s < %s)" % (ppm["limit"], ppm["max"]))
    busy = runnable()
    facts["runnable"] = busy
    if busy is None or busy > START["runnable_max"]:
        refusals.append("runnable tasks %s above %s: the phone is busy" % (busy, START["runnable_max"]))
    disp = display()
    facts["display"] = disp
    if disp["on"] is None:
        refusals.append("screen state not published (/run/flip-device/display): GUI not running")
    return refusals, facts, topo


# ---------------------------------------------------------------------------------------------------------------
# Load workers

def worker_argv(cap_s, token):
    # dash's busy loop: no memory, no I/O. `timeout -s KILL` ends it at the wall-clock cap whatever the controller
    # does; the token is the shell's $0 so leftovers are found by argv.
    return ["timeout", "-s", "KILL", str(int(cap_s)), "sh", "-c", "while :; do :; done", token]


def worker_preexec(cpu, cpu_seconds, uid):
    def setup():
        os.setpgid(0, 0)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        # Kernel stop: SIGXCPU (terminates sh) at the soft limit, SIGKILL at the hard one.
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))
        os.nice(19)
        if cpu is not None:
            try:
                os.sched_setaffinity(0, {cpu})
            except OSError:
                pass
        if uid is not None:
            os.setgroups([])
            os.setgid(uid)
            os.setuid(uid)
    return setup


def start_workers(cpus, load_s, token):
    cap = int(load_s) + 3
    uid = None if FIXTURE else WORKER_UID
    procs = []
    for cpu in cpus:
        procs.append(subprocess.Popen(worker_argv(cap, token), preexec_fn=worker_preexec(cpu, cap + 2, uid),
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, close_fds=True))
    return procs


def stop_workers(procs, token, wait_s=5.0):
    """SIGKILL every worker group and every process carrying the token; returns the ones still alive."""
    for pr in procs:
        # Only a worker not yet reaped: a reaped PID (poll() in workers_running) may already belong to another
        # process group.
        if pr.returncode is None and pr.poll() is None:
            try:
                os.killpg(pr.pid, signal.SIGKILL)
            except OSError:
                pass
    for pid in workers_alive(token):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    deadline = time.monotonic() + wait_s
    for pr in procs:
        try:
            pr.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
    while time.monotonic() < deadline and workers_alive(token):
        time.sleep(0.05)
    return workers_alive(token)


def worker_facts(procs):
    """What each started worker really is (read back from /proc, not assumed): UID, nice, allowed CPUs."""
    out = []
    for pr in procs:
        status = read("/proc/%d/status" % pr.pid) or ""
        stat = read("/proc/%d/stat" % pr.pid) or ""
        m = re.search(r"^Uid:\s+(\d+)", status, re.M)
        fields = stat.rsplit(")", 1)[-1].split()
        try:
            cpus = sorted(os.sched_getaffinity(pr.pid))
        except OSError:
            cpus = None
        out.append({"pid": pr.pid, "uid": int(m.group(1)) if m else None,
                    "nice": int(fields[16]) if len(fields) > 16 else None, "cpus": cpus})
    return out


def workers_running(procs):
    return sum(1 for pr in procs if pr.poll() is None)


def wakelock(hold, seconds=0):
    path = p("/sys/power/wake_lock" if hold else "/sys/power/wake_unlock")
    try:
        with open(path, "w") as f:
            f.write("%s %d" % (WAKELOCK, int(seconds * 1e9)) if hold else WAKELOCK)
        return True
    except OSError:
        return False


def wakelock_held():
    text = read(p("/sys/power/wake_lock"))
    return None if text is None else WAKELOCK in text.split()


# ---------------------------------------------------------------------------------------------------------------
# Controller

def abort_reason(topo, snap, start):
    """The first safety reason to stop the load at once, or None."""
    sensor_error = required_sensor_error(topo, snap)
    if sensor_error:
        return sensor_error
    for z, v, s in zip(topo["zones"], snap["z"], start["z"]):
        lim = abort_limit(z["type"])
        if lim is None:
            continue
        was_valid = valid_mc(s)
        if valid_mc(v) and v >= lim:
            return "%s %d m°C at or above the abort limit %d" % (z["type"], v, lim)
        if was_valid and not valid_mc(v):
            return "%s sensor lost (%s)" % (z["type"], v)
    bt = snap["bat"]["temp"]
    if bt is None:
        return "battery temperature unreadable"
    if bt >= BATTERY_ABORT_DC:
        return "battery %d (0.1 °C) at or above the abort limit %d" % (bt, BATTERY_ABORT_DC)
    lvl = snap["bat"]["level"]
    if lvl is not None and lvl < BATTERY_ABORT_LEVEL:
        return "battery level %d%% below %d%%" % (lvl, BATTERY_ABORT_LEVEL)
    for c, st in zip(topo["cdevs"], snap["c"]):
        if st and (is_shutdown(c["type"]) or c["type"] in DISRUPTIVE):
            return "%s engaged" % c["type"]
    if snap["guard_shutdown"]:
        return "battery guard requested a shutdown"
    if snap["calls_idle"] is not True:
        return "call in progress or call state unreadable"
    if snap["peer"] != start["peer"]:
        return "thermalloadalgod changed (%s -> %s)" % (start["peer"], snap["peer"])
    if snap["guard"] != start["guard"]:
        return "flip-batt-guard changed (%s -> %s)" % (start["guard"], snap["guard"])
    return None


def near_start(topo, snap, start):
    """Back near the start: CPU within 3 °C, board within 2 °C, battery within 1.5 °C, every judged cooler
    released, no frequency or core cap."""
    for zone, slack in (("mtktscpu", 3000), ("mtktsAP", 2000)):
        v, s = zone_temp(topo, snap, zone), zone_temp(topo, start, zone)
        if not (valid_mc(v) and valid_mc(s) and v <= s + slack):
            return False
    if snap["bat"]["temp"] is None or snap["bat"]["temp"] > start["bat"]["temp"] + 15:
        return False
    if any(cooler_state(topo, snap, c) for _, c in JUDGED):
        return False
    if any(f[2] is None or f[2] < pol["cpuinfo_max"] for pol, f in zip(topo["policies"], snap["f"])):
        return False
    return set(snap["online"] or ()) == set(topo["present"] or ())


class Stop(Exception):
    pass


def control(cfg, topo, facts, out, status_path, clock=time.monotonic, sleep=time.sleep):
    identity = process_identity(os.getpid())
    if identity is None:
        raise RuntimeError("controller identity unavailable")
    owner = dict(pid=os.getpid(), identity=identity, nonce=os.urandom(16).hex())
    token = "%s-%s" % (MARKER, owner["nonce"])
    procs = []
    stopped = {"why": None}

    def on_signal(signum, _frame):
        if stopped["why"] is None:       # raise once: never inside the cleanup below
            stopped["why"] = "signal %d" % signum
            raise Stop()
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, on_signal)

    def status(state, **extra):
        publish_control(status_path, dict(state=state, **owner, **extra))

    def emit(record):
        out.write(json.dumps(record, separators=(",", ":")) + "\n")
        out.flush()

    total = cfg["baseline"] + cfg["load"] + cfg["cooldown"]
    t0 = clock()
    start_snap = sample(topo)
    initial_abort = abort_reason(topo, start_snap, start_snap)
    start_known = {"peer": start_snap["peer"], "guard": start_snap["guard"]}
    header = {"kind": "header", "version": 1, "config": cfg, "topology": topo, "facts": facts,
              "start": dict(start_snap, t=0.0), "boot_id": boot_id(), "uptime": uptime(),
              "wall_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "abort_mc": {z["type"]: abort_limit(z["type"]) for z in topo["zones"]},
              "battery_abort_dc": BATTERY_ABORT_DC, "start_window": START,
              "proc": {name: read(p("/proc/driver/thermal/" + name), 4096)
                       for name in ("tzcpu", "tzbts", "tzbattery", "clctm", "clatm_setting", "clbcct")},
              "conditions": {c: mtkcooler(c) for _, c in JUDGED}}
    emit(header)
    held = wakelock(True, total + 120)
    phase, abort, load_end, settled_since = "baseline", None, None, None
    cpus = topo["present"] or []
    workers = cpus[:cfg["workers"]] if cfg.get("workers") else cpus
    try:
        status("running", phase=phase)
        n = 0
        while True:
            now = clock() - t0
            if stop_requested(owner):
                stopped["why"] = "stop request"
                break
            # A fresh sample gates load creation, including the boundary sample.
            # Unsafe baseline/cooldown is an abort, never a reason to start load.
            snap = sample(topo, start_known)
            why = (initial_abort if n == 0 else None) or abort_reason(topo, snap, start_snap)
            if why and phase != "load":
                snap.update(kind="sample", t=round(clock() - t0, 2), phase=phase, workers=0)
                emit(snap)
                if abort is None:
                    abort = why
                    emit({"kind": "event", "t": snap["t"], "what": "abort", "reason": why, "left": []})
                break
            if phase == "baseline" and now >= cfg["baseline"]:
                if stop_requested(owner):
                    stopped["why"] = "stop request"
                    break
                procs = start_workers(workers, cfg["load"], token)
                phase, load_start = "load", now
                emit({"kind": "event", "t": round(now, 2), "what": "load-start", "workers": len(procs),
                      "cpus": workers, "procs": worker_facts(procs)})
                status("running", phase=phase)
            snap.update(kind="sample", t=round(clock() - t0, 2), phase=phase,
                        workers=workers_running(procs) if phase == "load" else 0)
            emit(snap)
            if phase == "load":
                over = snap["t"] - load_start >= cfg["load"]
                if why or over:
                    left = stop_workers(procs, token)
                    abort = why
                    phase, load_end = "cooldown", snap["t"]
                    emit({"kind": "event", "t": snap["t"], "what": "abort" if why else "load-stop",
                          "reason": why, "left": left})
                    status("running", phase=phase, abort=abort)
            elif phase == "cooldown":
                if near_start(topo, snap, start_snap):
                    settled_since = snap["t"] if settled_since is None else settled_since
                else:
                    settled_since = None
                if settled_since is not None and snap["t"] - settled_since >= cfg["settle"]:
                    break
                if snap["t"] - load_end >= cfg["cooldown"]:
                    break
            n += 1
            sleep(max(0.0, t0 + n * cfg["interval"] - clock()))
    except Stop:
        pass
    finally:
        for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(s, signal.SIG_IGN)
        left = cleanup_observation(token, stop_workers(procs, token))
        cleanup_complete = left == []
        released = wakelock(False) if held else None
        end = sample(topo)
        emit({"kind": "footer", "t": round(clock() - t0, 2), "stopped": stopped["why"], "abort": abort,
              "back_near_start": settled_since is not None and not stopped["why"],
              "workers_left": left, "cleanup_complete": cleanup_complete,
              "wakelock_taken": held, "wakelock_released": released,
              "wakelock_held": wakelock_held(), "boot_id": boot_id(), "uptime": uptime(),
              "peer": end["peer"], "guard": end["guard"],
              "peer_uids": daemons()["peer_uids"]})
        status("stopped" if stopped["why"] else "done", abort=abort,
               workers_left=left, cleanup_complete=cleanup_complete)


# ---------------------------------------------------------------------------------------------------------------
# Commands

def parse_args(argv):
    cfg = dict(DEFAULTS, workers=0)
    it = iter(argv)
    keys = {"--load-seconds": ("load", int), "--cooldown-seconds": ("cooldown", int),
            "--baseline-seconds": ("baseline", int), "--interval": ("interval", float),
            "--settle-seconds": ("settle", int), "--workers": ("workers", int)}
    for arg in it:
        if arg not in keys:
            raise SystemExit("unknown argument %r" % arg)
        key, conv = keys[arg]
        try:
            cfg[key] = conv(next(it))
        except (StopIteration, ValueError):
            raise SystemExit("%s needs a number" % arg)
    return cfg


def controller_uid():
    """Whose controller is trusted: root on the phone; the test's own user in a fixture (as read_control's owner)."""
    return os.geteuid() if FIXTURE else 0


def process_identity(pid):
    """Same field22/birth rule as android-init-services.h:init_birth and
    flip-wifi:born, with full boot identity and root-owned process attributes.
    This is an observation, not an atomic kernel signal handle.
    """
    if type(pid) is not int or pid <= 1:
        return None
    base = "/proc/%d" % pid           # a real process (this controller): never remapped; the boot id is

    def birth(stat_text):
        """(start time, state) from a stat line; its CPU times change between reads of a running process, so only
        the start time (field 22) is compared: the same start time twice is the same process."""
        fields = (stat_text or "").rpartition(")")[2].split()
        return (fields[19], fields[0]) if len(fields) >= 20 else (None, None)
    before = read(base + "/stat")
    boot = (read(p("/proc/sys/kernel/random/boot_id")) or "").strip()
    comm = (read(base + "/comm") or "").strip()
    status = read(base + "/status") or ""
    uids = re.search(r"^Uid:\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$", status, re.M)
    if (not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot) or
            not before or birth(before)[0] != birth(read(base + "/stat"))[0] or not comm or len(comm) > 15 or
            not uids or any(int(x) != controller_uid() for x in uids.groups())):
        return None
    fields = before.rpartition(")")[2].split()
    if (len(fields) < 20 or fields[0] in ("Z", "X", "x") or
            not fields[19].isdigit() or int(fields[19]) <= 0):
        return None
    return dict(boot=boot, start=int(fields[19]), uid=controller_uid(), comm=comm)


def ended(pid, identity):
    """Whether PID is the recorded process, ended and not yet reaped: a zombie of this boot with the record's start
    time (field 22). Under load the window is long enough for stop to read the controller as unknown (2026-11-29)."""
    fields = (read("/proc/%d/stat" % pid) or "").rpartition(")")[2].split()
    return (len(fields) >= 20 and fields[0] in ("Z", "X", "x") and fields[19] == str(identity.get("start")) and
            (read(p("/proc/sys/kernel/random/boot_id")) or "").strip() == identity.get("boot"))


def read_control(path):
    """Read only an owned private run and bounded regular no-follow record."""
    owner = os.geteuid() if FIXTURE else 0
    directory = os.lstat(RUN_DIR)
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != owner or directory.st_mode & 0o077:
        raise ValueError("unowned run directory")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        facts = os.fstat(fd)
        if (not stat.S_ISREG(facts.st_mode) or facts.st_uid != owner or facts.st_nlink != 1 or
                facts.st_mode & 0o077 or facts.st_size > 4096):
            raise ValueError("unowned control record")
        with os.fdopen(fd, "rb", closefd=False) as source:
            raw = source.read(4097)
        if len(raw) > 4096:
            raise ValueError("oversized control record")
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError("invalid control record")
        return value
    finally:
        os.close(fd)


def publish_control(path, value):
    """One private bounded atomic publication for status and stop request."""
    raw = (json.dumps(value, separators=(",", ":")) + "\n").encode()
    if len(raw) > 4096:
        raise ValueError("oversized control record")
    temporary = path + ".tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        view = memoryview(raw)
        while view:
            try:
                count = os.write(fd, view)
            except InterruptedError:
                continue
            if count <= 0:
                raise OSError("short control write")
            view = view[count:]
        os.fsync(fd)
        os.replace(temporary, path)
    finally:
        os.close(fd)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def controller_pid():
    """(owned status, live): None means unknown, never permission to act."""
    try:
        record = read_control(RUN_DIR + "/status.json")
        pid, identity, nonce = (record.get(k) for k in ("pid", "identity", "nonce"))
        if (type(pid) is not int or pid <= 1 or not isinstance(identity, dict) or
                set(identity) != {"boot", "start", "uid", "comm"} or
                type(identity["start"]) is not int or identity["start"] <= 0 or
                type(identity["uid"]) is not int or identity["uid"] != controller_uid() or
                not isinstance(identity["comm"], str) or not 1 <= len(identity["comm"]) <= 15 or
                not isinstance(identity["boot"], str) or not re.fullmatch(
                    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", identity["boot"]) or
                not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{32}", nonce) or
                record.get("state") not in ("running", "done", "stopped") or
                (read(p("/proc/sys/kernel/random/boot_id")) or "").strip() != identity["boot"]):
            return None, None
        current = process_identity(pid)
        if current != identity:
            # Missing process is dead, and so is the recorded one as a zombie (killed or ended, not yet reaped: its
            # start time is the record's); unreadable, reused or changed process is unknown.
            if process_presence(pid) is False or ended(pid, identity):
                return record, False
            return record, None
        return record, record["state"] == "running"
    except (OSError, ValueError, TypeError):
        return None, None


def stop_path(owner):
    return RUN_DIR + "/stop-" + owner["nonce"] + ".json"


def stop_requested(owner):
    try:
        request = read_control(stop_path(owner))
    except FileNotFoundError:
        return False
    if request != {k: owner[k] for k in ("pid", "identity", "nonce")}:
        raise ValueError("stop request ownership mismatch")
    return True


def cmd_start(cfg):
    refusals, facts, topo = admission(cfg)
    if refusals:
        print(json.dumps({"admitted": False, "refusals": refusals, "facts": facts}))
        return 3
    os.makedirs(RUN_DIR, mode=0o700)
    trace, status_path = RUN_DIR + "/run.jsonl", RUN_DIR + "/status.json"
    sys.stdout.flush()
    pid = os.fork()
    if pid == 0:                       # detach: own session, no tie to the ssh channel
        os.setsid()
        if os.fork():
            os._exit(0)
        fd = os.open(RUN_DIR + "/controller.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.dup2(fd, 1)
        os.dup2(fd, 2)
        try:
            with open(trace, "a") as out:
                control(cfg, topo, facts, out, status_path)
        except BaseException as exc:   # the trace's missing footer already says the run broke; say why too
            sys.stderr.write("controller: %r\n" % (exc,))
            stop_workers([], MARKER)
            wakelock(False)
        os._exit(0)
    os.waitpid(pid, 0)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        st, alive = controller_pid()
        if st and st.get("state") == "running" and alive:
            print(json.dumps({"admitted": True, "started": st["pid"], "facts": facts}))
            return 0
        time.sleep(0.1)
    print(json.dumps({"admitted": True, "started": None, "error": "controller did not report running",
                      "log": read(RUN_DIR + "/controller.log", 2000)}))
    return 1


def cmd_status():
    st, alive = controller_pid()
    print(json.dumps({"exists": os.path.isdir(RUN_DIR), "status": st, "alive": alive}))
    return 1 if alive is None else 0


def cmd_collect():
    st, alive = controller_pid()
    sys.stdout.write(read(RUN_DIR + "/run.jsonl", 64 << 20) or "")
    d = daemons()
    left = cleanup_observation("%s-%s" % (MARKER, st["nonce"])) if st and alive is not None else None
    cleanup_complete = alive is False and left == []
    print(json.dumps({"kind": "collect", "status": st, "controller_alive": alive, "boot_id": boot_id(),
                      "uptime": uptime(), "workers_left": left, "cleanup_complete": cleanup_complete,
                      "wakelock_held": wakelock_held(),
                      "peer": d["peer"], "peer_uids": d["peer_uids"], "guard": d["guard"],
                      "log": (read(RUN_DIR + "/controller.log", 4000) or "")[-2000:]}))
    return 0 if cleanup_complete else 1


def cmd_stop():
    st, alive = controller_pid()
    if alive is None:
        print(json.dumps({"error": "controller ownership unknown", "workers_left": None}))
        return 1
    token = "%s-%s" % (MARKER, st["nonce"])
    if st["state"] in ("done", "stopped"):
        left = cleanup_observation(token)
        complete = left == []
        print(json.dumps({"already_stopped": True, "controller_was_alive": False,
                          "workers_left": left, "cleanup_complete": complete}))
        return 0 if complete else 1
    if alive:
        try:
            publish_control(stop_path(st), {k: st[k] for k in ("pid", "identity", "nonce")})
        except (OSError, ValueError):
            print(json.dumps({"error": "stop request unavailable", "workers_left": None}))
            return 1
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and controller_pid()[1]:
            time.sleep(0.1)
    latest, still_alive = controller_pid()
    if still_alive is None or latest.get("nonce") != st["nonce"]:
        print(json.dumps({"error": "controller ownership changed", "workers_left": None}))
        return 1
    left = cleanup_observation(token, stop_workers([], token))
    complete = not still_alive and left == []
    released = wakelock(False) if not still_alive else None
    print(json.dumps({"controller_was_alive": alive, "workers_left": left, "cleanup_complete": complete,
                      "wakelock_released": released, "wakelock_held": wakelock_held(),
                      "controller_stopped": not still_alive}))
    return 0 if complete else 1


def cmd_cleanup():
    st, alive = controller_pid()
    if alive is not False:
        print(json.dumps({"removed": False, "reason": "controller running or ownership unknown"}))
        return 1
    left = cleanup_observation("%s-%s" % (MARKER, st["nonce"]))
    if left != []:
        print(json.dumps({"removed": False, "reason": "worker cleanup not confirmed",
                          "workers_left": left, "cleanup_complete": False}))
        return 1
    stop = "stop-" + st["nonce"] + ".json"
    names = ["run.jsonl", "status.json", "status.json.tmp", "controller.log", stop, stop + ".tmp"]
    for name in names:
        try:
            os.unlink(RUN_DIR + "/" + name)
        except FileNotFoundError:
            pass
    try:
        os.rmdir(RUN_DIR)
    except FileNotFoundError:
        pass
    print(json.dumps({"removed": not os.path.exists(RUN_DIR)}))
    return 0


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    cmd, rest = argv[0], argv[1:]
    if cmd == "check":
        refusals, facts, _ = admission(parse_args(rest))
        print(json.dumps({"admitted": not refusals, "refusals": refusals, "facts": facts}))
        return 0 if not refusals else 3
    if cmd == "start":
        return cmd_start(parse_args(rest))
    commands = {"status": cmd_status, "collect": cmd_collect, "stop": cmd_stop, "cleanup": cmd_cleanup}
    if cmd not in commands or rest:
        raise SystemExit(__doc__)
    return commands[cmd]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
