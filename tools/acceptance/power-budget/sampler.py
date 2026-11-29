#!/usr/bin/env python3
"""Read-only screen-off wakeup and standby battery drain sampler.

Measures whole-phone wakeups, system suspend residency/resumes, wakeup sources,
and battery drain over a single blocking interval with no periodic timer.

Budgets (README):
  - Screen-off wakeups: < 5 /s over >= 600 s (10 min)
  - Standby battery drain: <= 1 %/h over >= 28800 s (8 h overnight, unplugged)

Output follows tools/acceptance/regress/checklib.sh:
  PASS|FAIL|INFO|TODO  <item>  <detail>
Exit code is the number of FAIL lines (capped at 125), or 2 on usage error.
"""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

sys.dont_write_bytecode = True

# --- Budgets and window bounds (README) ---
DEFAULT_DURATION = 600          # 10 min wakeup gate
MIN_DURATION = 60               # reject intervals too short for meaningful rate sampling
MIN_WAKE_PASS_SECONDS = 600     # 10 min required to PASS wakeup-rate
MIN_DRAIN_PASS_SECONDS = 28800  # 8 h required to PASS standby-drain
WAKE_BUDGET_PER_SEC = 5.0       # strictly < 5 wakeups/s
DRAIN_BUDGET_PCT_PER_H = 1.0    # <= 1 %/h
JITTER_TOLERANCE_SEC = 1.0      # allow minor clock rounding at exact boundary durations

# --- Confirmed kernel and runtime paths in this repository ---
# Boot identity: docs/telephony/D-emergency-alerts.md:161,
# tools/acceptance/regress/test_regress_checks.py:123.
PATH_BOOT_ID = "proc/sys/kernel/random/boot_id"

# Boot-time uptime (get_monotonic_boottime, includes suspend):
# kernel-4.14/fs/proc/uptime.c:22, tools/acceptance/regress/checks/60-budgets.silent:17,
# build/rootfs-overlay/usr/local/sbin/flip-deadman:8.
PATH_UPTIME = "proc/uptime"

# Per-CPU hardware IRQ and IPI counters (unsigned int per CPU on CONFIG_ARM=y):
# docs/platform/wakeups.md:30,
# kernel-4.14/arch/arm/kernel/irq.c:50-60.
PATH_INTERRUPTS = "proc/interrupts"

# Inner/outer display and keypad backlight state:
# build/gui/platform.c:344-349,381,389, build/tools/rild-device-state.h:40,
# tools/acceptance/regress/checks/20-display.silent:10-12,
# docs/platform/gui-wake-sources.md:10-21.
PATH_RUN_DISPLAY = "run/flip-device/display"
PATH_LCD_BACKLIGHT = "sys/class/leds/lcd-backlight/brightness"
PATH_BTN_BACKLIGHT = "sys/class/leds/button-backlight/brightness"
PATH_SUB_BACKLIGHT = "sys/class/leds/subbacklight/brightness"

# External power supply online flags and published charge state:
# build/gui/platform.c:434 (charger/online),
# build/initramfs/init:106 (usb/online),
# tools/acceptance/regress/checks/25-battery.silent:51 (/run/flip-device/charge).
PATH_CHARGER_ONLINE = "sys/class/power_supply/charger/online"
PATH_USB_ONLINE = "sys/class/power_supply/usb/online"
PATH_AC_ONLINE = "sys/class/power_supply/ac/online"
PATH_RUN_CHARGE = "run/flip-device/charge"

# Battery telemetry (MTK gauge v30):
# build/tools/flip-battery-guard.c:29,114-126, build/gui/platform.c:413,424,
# tools/acceptance/regress/checks/25-battery.silent:10-39,
# kernel-4.14/drivers/power/supply/mediatek/battery/mtk_battery.c:86-100,395-465.
# Note: mtk_battery.c registers capacity, status, present, voltage_now, temp,
# current_now, current_avg, charge_counter, charge_full, charge_full_design;
# it does NOT register energy_now or charge_now, and charge_counter/charge_full
# scale factors are unverified on the handset (reported raw, never used to guess %).
PATH_BATTERY_DIR = "sys/class/power_supply/battery"

# Global wakeup counter (16-bit upper half of combined_event_count, wraps at 65536;
# wakeup_count_show calls pm_get_wakeup_count(&val, true) which blocks in
# TASK_INTERRUPTIBLE while any wakeup source is active):
# build/rootfs-overlay/usr/local/sbin/flip-suspendd:5,13,
# kernel-4.14/kernel/power/main.c:630-669,
# kernel-4.14/drivers/base/power/wakeup.c:47-58,1003-1025.
PATH_WAKEUP_COUNT = "sys/power/wakeup_count"

# Active userspace wakelocks (non-blocking space-separated list; CONFIG_PM_WAKELOCKS=y):
# build/gui/platform.c:347 ("flip-ui"), build/tools/flip-battery-guard.c:41,
# build/tools/flip-audiod.c:121, build/tools/propshim.c:188,
# kernel-4.14/kernel/power/main.c:715-730, kernel-4.14/kernel/power/wakelock.c:38-59.
PATH_WAKE_LOCK = "sys/power/wake_lock"

# System suspend statistics (sysfs group under CONFIG_PM_SLEEP=y; debugfs fallback
# if mounted, though CONFIG_DEBUG_FS is unset in kbuild/.config):
# kernel-4.14/kernel/power/main.c:236-398,
# kbuild/.config:498,4724.
PATH_SUSPEND_STATS_DIR = "sys/power/suspend_stats"
PATH_DBG_SUSPEND_STATS = "sys/kernel/debug/suspend_stats"

# Per-source wakeup statistics:
# /sys/class/wakeup/wakeup*/* is compiled unconditionally under CONFIG_PM_SLEEP=y
# (kernel-4.14/drivers/base/power/Makefile:3, wakeup_stats.c:23-126,208-214).
# /sys/kernel/debug/wakeup_sources (kernel-4.14/drivers/base/power/wakeup.c:1136-1175,
# cited in docs/platform/wakeups.md:31) requires CONFIG_DEBUG_FS (unset in kbuild/.config),
# kept only as a fallback when /sys/class/wakeup has no entries.
PATH_SYS_CLASS_WAKEUP = "sys/class/wakeup"
PATH_DBG_WAKEUP_SOURCES = "sys/kernel/debug/wakeup_sources"

# Last resume IRQ / abort reason and last suspend sleep time (CONFIG_SUSPEND=y):
# kernel-4.14/kernel/power/Makefile:19, kernel-4.14/kernel/power/wakeup_reason.c:298-436.
PATH_WAKEUP_REASONS_DIR = "sys/kernel/wakeup_reasons"

# Opportunistic suspend gate and development watchdog indicators:
# build/rootfs-overlay/usr/local/sbin/flip-suspendd:11-12,
# build/rootfs-overlay/etc/init.d/flip-hw:75,
# build/rootfs-overlay/usr/local/sbin/flip-deadman:2,9.
PATH_ETC_AUTOSUSPEND = "etc/flip/autosuspend"
PATH_RUN_NOSUSPEND = "run/flip-nosuspend"
PATH_STATE_DEVMODE = "state/devmode"

# Process comm and context-switch attribution for flip-ui:
# tools/acceptance/regress/checklib.sh:18-24, docs/platform/gui-wake-sources.md:161-163.
PATH_PROC_DIR = "proc"

U16_MOD = 1 << 16
U16_HALF = 1 << 15
U32_MOD = 1 << 32
U32_HALF = 1 << 31


class _WakeupCountBlocked(Exception):
    """Raised by SIGALRM when /sys/power/wakeup_count blocks on an active source."""


class _Terminated(Exception):
    """Raised when SIGTERM arrives during sampling."""


class Reporter:
    def __init__(self):
        self.fails = 0

    def say(self, status, item, detail):
        sys.stdout.write("%-5s %-24s %s\n" % (status, item, detail))
        if status == "FAIL":
            self.fails += 1

    def detail_line(self, text):
        sys.stdout.write("      %s\n" % text)


def root_path(root_prefix, rel):
    if not root_prefix:
        return Path("/" + rel)
    return Path(root_prefix) / rel


def read_text(path):
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        chunks = []
        total = 0
        while total < 262144:
            chunk = os.read(fd, 16384)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        return b"".join(chunks).decode("utf-8", errors="replace")
    except OSError:
        return None
    finally:
        os.close(fd)


def read_first_line(path):
    text = read_text(path)
    if text is None:
        return None
    lines = text.splitlines()
    return lines[0].strip() if lines else ""


def read_int(path, minimum=None, maximum=None):
    line = read_first_line(path)
    if line is None or line == "":
        return None
    try:
        val = int(line, 10)
    except ValueError:
        return None
    if minimum is not None and val < minimum:
        return None
    if maximum is not None and val > maximum:
        return None
    return val


def read_wakeup_count_bounded(path, timeout_sec=0.2):
    """Read /sys/power/wakeup_count without hanging when a wakeup source is active.

    Returns dict: state in ('ok', 'blocked', 'missing', 'malformed'), value (int|None).
    """
    p = str(path)
    if not os.path.lexists(p):
        return {"state": "missing", "value": None}

    def _on_alarm(_signum, _frame):
        raise _WakeupCountBlocked()

    old_handler = signal.signal(signal.SIGALRM, _on_alarm)
    fd = -1
    try:
        signal.setitimer(signal.ITIMER_REAL, timeout_sec, 0.0)
        fd = os.open(p, os.O_RDONLY | os.O_CLOEXEC)
        raw = os.read(fd, 64)
        signal.setitimer(signal.ITIMER_REAL, 0.0, 0.0)
    except _WakeupCountBlocked:
        return {"state": "blocked", "value": None}
    except OSError:
        return {"state": "missing", "value": None}
    finally:
        signal.signal(signal.SIGALRM, signal.SIG_IGN)
        signal.setitimer(signal.ITIMER_REAL, 0.0, 0.0)
        signal.signal(signal.SIGALRM, old_handler)
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass

    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return {"state": "malformed", "value": None}
    try:
        val = int(text.splitlines()[0].strip(), 10)
    except ValueError:
        return {"state": "malformed", "value": None}
    if val < 0:
        return {"state": "malformed", "value": None}
    return {"state": "ok", "value": val}


def read_clocks(root_prefix):
    """Return (boottime_sec, monotonic_sec) or (None, None).

    On the handset (root_prefix == ""), reads kernel CLOCK_BOOTTIME and
    CLOCK_MONOTONIC directly. Under FLIP_ROOT (host tests), honors
    FLIP_SAMPLER_CLOCK_FILE ("<boottime> <monotonic>") if set, else reads
    boottime from FLIP_ROOT/proc/uptime (get_monotonic_boottime).
    """
    if root_prefix:
        clock_file = os.environ.get("FLIP_SAMPLER_CLOCK_FILE", "")
        if clock_file:
            line = read_first_line(clock_file)
            if line:
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        return (float(parts[0]), float(parts[1]))
                    except ValueError:
                        return (None, None)
            return (None, None)
        uptime_line = read_first_line(root_path(root_prefix, PATH_UPTIME))
        if uptime_line:
            parts = uptime_line.split()
            if parts:
                try:
                    bt = float(parts[0])
                    return (bt, bt)
                except ValueError:
                    return (None, None)
        return (None, None)

    return (
        time.clock_gettime(time.CLOCK_BOOTTIME),
        time.clock_gettime(time.CLOCK_MONOTONIC),
    )


def read_interrupts(root_prefix):
    """Read and parse /proc/interrupts.

    Returns dict: state in ('ok', 'missing', 'malformed'), irqs (dict|None), err (int|None).
    """
    ipath = root_path(root_prefix, PATH_INTERRUPTS)
    if not os.path.lexists(str(ipath)):
        return {"state": "missing", "irqs": None, "err": None}
    text = read_text(ipath)
    if text is None:
        return {"state": "missing", "irqs": None, "err": None}

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return {"state": "malformed", "irqs": None, "err": None}

    cpu_tokens = lines[0].split()
    if not cpu_tokens or not all(tok.startswith("CPU") for tok in cpu_tokens):
        return {"state": "malformed", "irqs": None, "err": None}
    ncpus = len(cpu_tokens)

    irqs = {}
    err_count = None
    for line in lines[1:]:
        parts = line.split()
        if not parts or not parts[0].endswith(":"):
            return {"state": "malformed", "irqs": None, "err": None}
        irq_id = parts[0][:-1]
        if not irq_id:
            return {"state": "malformed", "irqs": None, "err": None}
        if irq_id in ("Err", "MIS"):
            if len(parts) >= 2 and parts[1].isdigit():
                err_count = (err_count or 0) + int(parts[1], 10)
                continue
            return {"state": "malformed", "irqs": None, "err": None}
        if len(parts) < 1 + ncpus:
            return {"state": "malformed", "irqs": None, "err": None}
        cpu_counts = {}
        for idx, cpu_name in enumerate(cpu_tokens):
            tok = parts[1 + idx]
            if not tok.isdigit():
                return {"state": "malformed", "irqs": None, "err": None}
            cpu_counts[cpu_name] = int(tok, 10)
        label = " ".join(parts[1 + ncpus:])
        irqs[irq_id] = {
            "cpus": cpu_counts,
            "label": label,
            "is_ipi": irq_id.startswith("IPI"),
        }

    if not irqs:
        return {"state": "malformed", "irqs": None, "err": None}
    return {"state": "ok", "irqs": irqs, "err": err_count}


def read_suspend_stats(root_prefix):
    """Read /sys/power/suspend_stats/* (or debugfs fallback).

    Returns dict: state in ('ok', 'missing', 'malformed'), plus counters when 'ok'.
    """
    sdir = root_path(root_prefix, PATH_SUSPEND_STATS_DIR)
    if sdir.is_dir():
        succ = read_int(sdir / "success", minimum=0)
        fail = read_int(sdir / "fail", minimum=0)
        if succ is None or fail is None:
            return {"state": "malformed"}
        return {
            "state": "ok",
            "success": succ,
            "fail": fail,
            "last_failed_dev": read_first_line(sdir / "last_failed_dev") or "",
            "last_failed_step": read_first_line(sdir / "last_failed_step") or "",
            "source": "/sys/power/suspend_stats",
        }
    if os.path.lexists(str(sdir)):
        # Single-file format or broken node at /sys/power/suspend_stats.
        txt = read_text(sdir)
        if txt:
            parsed = _parse_suspend_stats_text(txt, "/sys/power/suspend_stats")
            return parsed if parsed else {"state": "malformed"}
        return {"state": "malformed"}

    dbg_path = root_path(root_prefix, PATH_DBG_SUSPEND_STATS)
    if os.path.lexists(str(dbg_path)):
        dbg = read_text(dbg_path)
        if dbg:
            parsed = _parse_suspend_stats_text(dbg, "/sys/kernel/debug/suspend_stats")
            return parsed if parsed else {"state": "malformed"}
        return {"state": "malformed"}

    return {"state": "missing"}


def _parse_suspend_stats_text(text, source_name):
    vals = {}
    for ln in text.splitlines():
        if ":" in ln and not ln.startswith((" ", "\t")):
            k, v = ln.split(":", 1)
            vals[k.strip()] = v.strip()
    if "success" in vals and "fail" in vals:
        try:
            succ = int(vals["success"], 10)
            fail = int(vals["fail"], 10)
            if succ >= 0 and fail >= 0:
                return {
                    "state": "ok",
                    "success": succ,
                    "fail": fail,
                    "last_failed_dev": "",
                    "last_failed_step": "",
                    "source": source_name,
                }
        except ValueError:
            return None
    return None


def read_wakeup_sources(root_prefix):
    """Read per-source wakeup counters from /sys/class/wakeup/wakeup* or debugfs fallback.

    Returns dict: state in ('ok', 'missing', 'malformed'), kind (str|None), entries (dict).
    """
    wdir = root_path(root_prefix, PATH_SYS_CLASS_WAKEUP)
    if wdir.is_dir():
        try:
            children = sorted(
                [p for p in wdir.iterdir() if p.name.startswith("wakeup")],
                key=lambda p: p.name,
            )
        except OSError:
            children = []
        if children:
            entries = {}
            for child in children:
                name = read_first_line(child / "name")
                active_count = read_int(child / "active_count", minimum=0)
                event_count = read_int(child / "event_count", minimum=0)
                wakeup_count = read_int(child / "wakeup_count", minimum=0)
                expire_count = read_int(child / "expire_count", minimum=0)
                active_time_ms = read_int(child / "active_time_ms", minimum=0)
                total_time_ms = read_int(child / "total_time_ms", minimum=0)
                if (not name or active_count is None or event_count is None
                        or wakeup_count is None or total_time_ms is None):
                    return {"state": "malformed", "kind": "/sys/class/wakeup", "entries": {}}
                key = "%s:%s" % (child.name, name)
                entries[key] = {
                    "name": name,
                    "active_count": active_count,
                    "event_count": event_count,
                    "wakeup_count": wakeup_count,
                    "expire_count": expire_count or 0,
                    "active_time_ms": active_time_ms or 0,
                    "total_time_ms": total_time_ms,
                }
            return {"state": "ok", "kind": "/sys/class/wakeup", "entries": entries}

    dbg_path = root_path(root_prefix, PATH_DBG_WAKEUP_SOURCES)
    if os.path.lexists(str(dbg_path)):
        dbg_text = read_text(dbg_path)
        if not dbg_text:
            return {"state": "malformed", "kind": "/sys/kernel/debug/wakeup_sources", "entries": {}}
        lines = [ln for ln in dbg_text.splitlines() if ln.strip()]
        if len(lines) < 2 or "active_count" not in lines[0] or "wakeup_count" not in lines[0]:
            return {"state": "malformed", "kind": "/sys/kernel/debug/wakeup_sources", "entries": {}}
        entries = {}
        for idx, ln in enumerate(lines[1:]):
            # wakeup.c:1120 prints ws->name followed by 9 integer columns.
            tokens = ln.split()
            if len(tokens) < 10:
                return {"state": "malformed", "kind": "/sys/kernel/debug/wakeup_sources", "entries": {}}
            try:
                nums = [int(t, 10) for t in tokens[-9:]]
            except ValueError:
                return {"state": "malformed", "kind": "/sys/kernel/debug/wakeup_sources", "entries": {}}
            if any(n < 0 for n in nums[:7]):
                return {"state": "malformed", "kind": "/sys/kernel/debug/wakeup_sources", "entries": {}}
            name = " ".join(tokens[:-9]).strip()
            if not name:
                return {"state": "malformed", "kind": "/sys/kernel/debug/wakeup_sources", "entries": {}}
            key = "%s#%d" % (name, idx) if name in entries else name
            entries[key] = {
                "name": name,
                "active_count": nums[0],
                "event_count": nums[1],
                "wakeup_count": nums[2],
                "expire_count": nums[3],
                "active_time_ms": nums[4],
                "total_time_ms": nums[5],
            }
        return {"state": "ok", "kind": "/sys/kernel/debug/wakeup_sources", "entries": entries}

    return {"state": "missing", "kind": None, "entries": {}}


def read_battery(root_prefix):
    """Read battery telemetry from /sys/class/power_supply/battery."""
    bdir = root_path(root_prefix, PATH_BATTERY_DIR)
    uevent_text = read_text(bdir / "uevent")
    uevent = {}
    if uevent_text:
        for ln in uevent_text.splitlines():
            if ln.startswith("POWER_SUPPLY_") and "=" in ln:
                k, v = ln[len("POWER_SUPPLY_"):].split("=", 1)
                uevent[k] = v.strip()

    cap = read_int(bdir / "capacity")
    if cap is None and "CAPACITY" in uevent:
        try:
            cap = int(uevent["CAPACITY"], 10)
        except ValueError:
            cap = None
    cap_valid = cap is not None and 0 <= cap <= 100

    present = read_int(bdir / "present")
    if present is None and "PRESENT" in uevent:
        try:
            present = int(uevent["PRESENT"], 10)
        except ValueError:
            present = None
    present_ok = (present is None) or (present == 1)

    status = read_first_line(bdir / "status") or uevent.get("STATUS")
    voltage_uv = read_int(bdir / "voltage_now", minimum=1000000, maximum=6000000)
    if voltage_uv is None and "VOLTAGE_NOW" in uevent:
        try:
            v = int(uevent["VOLTAGE_NOW"], 10)
            if 1000000 <= v <= 6000000:
                voltage_uv = v
        except ValueError:
            pass

    temp_dc = read_int(bdir / "temp", minimum=-1000, maximum=1500)
    if temp_dc is None and "TEMP" in uevent:
        try:
            t = int(uevent["TEMP"], 10)
            if -1000 <= t <= 1500:
                temp_dc = t
        except ValueError:
            pass

    return {
        "capacity": cap,
        "capacity_valid": cap_valid and present_ok,
        "present": present,
        "status": status,
        "voltage_uv": voltage_uv,
        "temp_dc": temp_dc,
        "charge_counter": read_int(bdir / "charge_counter"),
        "charge_full": read_int(bdir / "charge_full", minimum=1),
        "charge_full_design": read_int(bdir / "charge_full_design", minimum=1),
        "current_now": read_int(bdir / "current_now"),
        "current_avg": read_int(bdir / "current_avg"),
        "charge_now": read_int(bdir / "charge_now"),
        "energy_now": read_int(bdir / "energy_now"),
    }


def read_external_power(root_prefix, battery_status):
    """Check charger/usb/ac online flags and battery status."""
    charger = read_int(root_path(root_prefix, PATH_CHARGER_ONLINE), minimum=0, maximum=1)
    usb = read_int(root_path(root_prefix, PATH_USB_ONLINE), minimum=0, maximum=1)
    ac = read_int(root_path(root_prefix, PATH_AC_ONLINE), minimum=0, maximum=1)
    run_charge = read_int(root_path(root_prefix, PATH_RUN_CHARGE), minimum=0, maximum=1)

    parts = []
    if charger is not None:
        parts.append("charger=%d" % charger)
    if usb is not None:
        parts.append("usb=%d" % usb)
    if ac is not None:
        parts.append("ac=%d" % ac)
    if battery_status:
        parts.append("status=%s" % battery_status)
    if run_charge is not None:
        parts.append("charge_flag=%d" % run_charge)

    any_online = (charger == 1) or (usb == 1) or (ac == 1)
    charging_status = (battery_status == "Charging")
    any_sensor_known = (charger is not None) or (usb is not None) or (ac is not None)
    flag_only_connected = (not any_sensor_known) and (run_charge == 1)

    connected = any_online or charging_status or flag_only_connected
    known = any_sensor_known or connected
    return {
        "connected": connected,
        "known": known,
        "summary": " ".join(parts) if parts else "no power_supply online nodes readable",
    }


def read_screen_state(root_prefix):
    """Read inner/outer backlight, GUI display flag, and active userspace wakelocks."""
    display_raw = read_first_line(root_path(root_prefix, PATH_RUN_DISPLAY))
    lcd = read_int(root_path(root_prefix, PATH_LCD_BACKLIGHT), minimum=0)
    btn = read_int(root_path(root_prefix, PATH_BTN_BACKLIGHT), minimum=0)
    sub = read_int(root_path(root_prefix, PATH_SUB_BACKLIGHT), minimum=0)
    wl_line = read_first_line(root_path(root_prefix, PATH_WAKE_LOCK))
    wakelocks = wl_line.split() if wl_line else []

    reasons_on = []
    if display_raw == "1":
        reasons_on.append("display=1")
    elif display_raw not in (None, "", "0"):
        reasons_on.append("display=%r(invalid)" % display_raw)
    if lcd is not None and lcd > 0:
        reasons_on.append("lcd_backlight=%d" % lcd)
    if btn is not None and btn > 0:
        reasons_on.append("button_backlight=%d" % btn)
    if "flip-ui" in wakelocks:
        reasons_on.append("wake_lock=flip-ui")

    known_off = (lcd == 0) and not reasons_on
    return {
        "display": display_raw,
        "lcd_backlight": lcd,
        "btn_backlight": btn,
        "sub_backlight": sub,
        "wakelocks": wakelocks,
        "reasons_on": reasons_on,
        "known_off": known_off,
    }


def read_gui_switches(root_prefix):
    """Read voluntary/nonvoluntary_ctxt_switches for flip-ui from /proc/<pid>/status."""
    pdir = root_path(root_prefix, PATH_PROC_DIR)
    if not pdir.is_dir():
        return None
    try:
        entries = list(pdir.iterdir())
    except OSError:
        return None
    for entry in entries:
        if not entry.name.isdigit():
            continue
        comm = read_first_line(entry / "comm")
        if comm != "flip-ui":
            continue
        status_text = read_text(entry / "status")
        if not status_text:
            return None
        vol = None
        nonvol = None
        for ln in status_text.splitlines():
            if ln.startswith("voluntary_ctxt_switches:"):
                try:
                    vol = int(ln.split(":", 1)[1].strip(), 10)
                except ValueError:
                    pass
            elif ln.startswith("nonvoluntary_ctxt_switches:"):
                try:
                    nonvol = int(ln.split(":", 1)[1].strip(), 10)
                except ValueError:
                    pass
        if vol is not None:
            return {"pid": int(entry.name, 10), "voluntary": vol, "nonvoluntary": nonvol or 0}
    return None


def take_snapshot(root_prefix):
    boottime, monotonic = read_clocks(root_prefix)
    boot_id = read_first_line(root_path(root_prefix, PATH_BOOT_ID))
    screen = read_screen_state(root_prefix)
    battery = read_battery(root_prefix)
    ext_power = read_external_power(root_prefix, battery["status"])
    wc = read_wakeup_count_bounded(root_path(root_prefix, PATH_WAKEUP_COUNT))
    suspend_stats = read_suspend_stats(root_prefix)
    ws = read_wakeup_sources(root_prefix)
    irqs = read_interrupts(root_prefix)

    wreasons_dir = root_path(root_prefix, PATH_WAKEUP_REASONS_DIR)
    last_resume_reason = read_text(wreasons_dir / "last_resume_reason")
    if last_resume_reason is not None:
        last_resume_reason = "; ".join(
            ln.strip() for ln in last_resume_reason.splitlines() if ln.strip()
        )
    last_suspend_time = read_first_line(wreasons_dir / "last_suspend_time")

    return {
        "boottime": boottime,
        "monotonic": monotonic,
        "boot_id": boot_id,
        "screen": screen,
        "battery": battery,
        "ext_power": ext_power,
        "wc": wc,
        "suspend_stats": suspend_stats,
        "ws": ws,
        "irqs": irqs,
        "last_resume_reason": last_resume_reason,
        "last_suspend_time": last_suspend_time,
        "autosuspend": root_path(root_prefix, PATH_ETC_AUTOSUSPEND).exists(),
        "nosuspend": root_path(root_prefix, PATH_RUN_NOSUSPEND).exists(),
        "devmode": root_path(root_prefix, PATH_STATE_DEVMODE).exists(),
        "gui": read_gui_switches(root_prefix),
    }


def delta_u32(start, end):
    """Compute (delta, wrapped, backwards) for a 32-bit unsigned kernel counter."""
    if end >= start:
        return (end - start, False, False)
    if 0 <= start < U32_MOD and 0 <= end < U32_MOD:
        wrapped = (end + U32_MOD) - start
        if wrapped <= U32_HALF:
            return (wrapped, True, False)
    return (end - start, False, True)


def delta_u16(start, end):
    """Compute (delta, wrapped, backwards) for /sys/power/wakeup_count (16-bit in wakeup.c:49-58)."""
    if 0 <= start < U16_MOD and 0 <= end < U16_MOD:
        if end >= start:
            return (end - start, False, False)
        wrapped = (end + U16_MOD) - start
        if wrapped <= U16_HALF:
            return (wrapped, True, False)
        return (end - start, False, True)
    return delta_u32(start, end)


def wait_single_interval(duration, root_prefix, use_alarm=True):
    """Sleep once for duration seconds with zero periodic timers during the interval."""
    if root_prefix:
        sleep_cmd = os.environ.get("FLIP_SAMPLER_SLEEP_CMD", "")
        if sleep_cmd:
            subprocess.run(["/bin/sh", "-c", sleep_cmd], check=True)
            return "test-hook"
        subprocess.run(["sleep", str(duration)], check=True)
        return "sleep"

    clock_candidates = []
    if use_alarm and hasattr(time, "CLOCK_BOOTTIME_ALARM"):
        clock_candidates.append(("timerfd-boottime-alarm", time.CLOCK_BOOTTIME_ALARM))
    if hasattr(time, "CLOCK_BOOTTIME"):
        clock_candidates.append(("timerfd-boottime", time.CLOCK_BOOTTIME))

    if hasattr(os, "timerfd_create") and hasattr(os, "timerfd_settime"):
        for label, clk in clock_candidates:
            fd = -1
            try:
                fd = os.timerfd_create(clk, flags=os.TFD_CLOEXEC)
                os.timerfd_settime(fd, flags=0, initial=float(duration), interval=0.0)
                os.read(fd, 8)
                return label
            except OSError:
                continue
            finally:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass

    time.sleep(duration)
    return "monotonic-sleep"


def parse_args(argv):
    use_alarm = True
    pos = []
    for arg in argv:
        if arg == "--no-alarm":
            use_alarm = False
        elif arg in ("-h", "--help"):
            sys.stdout.write("usage: sampler.sh [--no-alarm] [DURATION_SECONDS]\n")
            sys.exit(0)
        elif arg.startswith("-") and arg[1:].isdigit():
            sys.stderr.write(
                "FATAL: duration must be >= %d seconds (got: %s)\n"
                % (MIN_DURATION, arg)
            )
            sys.exit(2)
        elif arg.startswith("-"):
            sys.stderr.write("FATAL: unknown option: %s\n" % arg)
            sys.exit(2)
        else:
            pos.append(arg)

    if len(pos) > 1:
        sys.stderr.write("FATAL: usage: sampler.sh [--no-alarm] [DURATION_SECONDS]\n")
        sys.exit(2)

    if not pos:
        duration = DEFAULT_DURATION
    else:
        raw = pos[0]
        if not raw.isdigit():
            sys.stderr.write(
                "FATAL: duration must be an integer >= %d seconds (got: %s)\n"
                % (MIN_DURATION, raw)
            )
            sys.exit(2)
        duration = int(raw, 10)
        if duration < MIN_DURATION:
            sys.stderr.write(
                "FATAL: duration must be >= %d seconds (got: %d)\n"
                % (MIN_DURATION, duration)
            )
            sys.exit(2)

    return (duration, use_alarm)


def run_sampler(duration, use_alarm, root_prefix):
    rep = Reporter()
    start = take_snapshot(root_prefix)

    # Pre-flight 1: screen must be confirmed off at start.
    sc_start = start["screen"]
    if sc_start["reasons_on"]:
        rep.say(
            "FAIL",
            "screen-off",
            "screen is on at start (%s); blank the display and retry"
            % ", ".join(sc_start["reasons_on"]),
        )
        rep.say("TODO", "wakeup-rate", "not measured: screen is on at start")
        rep.say("TODO", "suspend-wakes", "not measured: screen is on at start")
        rep.say("TODO", "standby-drain", "not measured: screen is on at start")
        return min(rep.fails, 125)
    if not sc_start["known_off"]:
        rep.say(
            "FAIL",
            "screen-off",
            "/sys/class/leds/lcd-backlight/brightness missing or unreadable; cannot confirm screen off",
        )
        rep.say("TODO", "wakeup-rate", "not measured: screen state unreadable")
        rep.say("TODO", "suspend-wakes", "not measured: screen state unreadable")
        rep.say("TODO", "standby-drain", "not measured: screen state unreadable")
        return min(rep.fails, 125)
    rep.say(
        "PASS",
        "screen-off",
        "lcd_backlight=0 display=%s"
        % (sc_start["display"] if sc_start["display"] not in (None, "") else "absent"),
    )

    # Pre-flight 2: external USB / charger power must not be connected at start.
    ep_start = start["ext_power"]
    if ep_start["connected"]:
        rep.say(
            "FAIL",
            "usb-disconnected",
            "external power connected (%s); unplug USB/charger before measuring"
            % ep_start["summary"],
        )
        rep.say("TODO", "wakeup-rate", "not measured: USB connected holds gadget/CPU boost")
        rep.say("TODO", "suspend-wakes", "not measured: USB gadget blocks suspend")
        rep.say("TODO", "standby-drain", "invalidated: external power connected at start")
        return min(rep.fails, 125)
    if not ep_start["known"]:
        rep.say(
            "TODO",
            "usb-disconnected",
            "cannot confirm cable unplugged (%s); drain cannot PASS" % ep_start["summary"],
        )
        usb_confirmed_out = False
    else:
        rep.say("PASS", "usb-disconnected", ep_start["summary"])
        usb_confirmed_out = True

    # Single blocking sleep for the entire interval — zero periodic timers.
    try:
        wait_mechanism = wait_single_interval(duration, root_prefix, use_alarm=use_alarm)
    except (OSError, subprocess.SubprocessError) as exc:
        rep.say("FAIL", "clock-elapsed", "interval wait failed: %s" % exc)
        rep.say("TODO", "wakeup-rate", "not measured: interval interrupted")
        rep.say("TODO", "standby-drain", "not measured: interval interrupted")
        return min(rep.fails, 125)

    end = take_snapshot(root_prefix)

    # Post-check 1: same boot_id across the interval.
    same_boot = True
    if start["boot_id"] and end["boot_id"]:
        if start["boot_id"] != end["boot_id"]:
            rep.say("FAIL", "same-boot", "boot_id changed during interval (handset rebooted)")
            same_boot = False
        else:
            rep.say("PASS", "same-boot", "boot_id unchanged across interval")
    else:
        rep.say("TODO", "same-boot", "/proc/sys/kernel/random/boot_id not readable")

    # Post-check 2: clocks must advance monotonically and cover the requested interval.
    bt_start, mono_start = start["boottime"], start["monotonic"]
    bt_end, mono_end = end["boottime"], end["monotonic"]
    clocks_valid = False
    boottime_delta = 0.0
    awake_s = 0.0
    suspended_s = 0.0
    if None in (bt_start, mono_start, bt_end, mono_end):
        rep.say("FAIL", "clock-elapsed", "boot-time/monotonic clock unreadable")
    else:
        boottime_delta = bt_end - bt_start
        awake_s = mono_end - mono_start
        if boottime_delta <= 0.0 or awake_s < 0.0:
            rep.say(
                "FAIL",
                "clock-elapsed",
                "clock went backwards or stalled (boottime=%+.2fs monotonic=%+.2fs)"
                % (boottime_delta, awake_s),
            )
        elif awake_s > boottime_delta + JITTER_TOLERANCE_SEC:
            rep.say(
                "FAIL",
                "clock-elapsed",
                "monotonic awake delta (%.2fs) exceeded boottime delta (%.2fs)"
                % (awake_s, boottime_delta),
            )
        elif boottime_delta + JITTER_TOLERANCE_SEC < float(duration):
            rep.say(
                "FAIL",
                "clock-elapsed",
                "interval ended early (%.2fs elapsed < %ds requested)"
                % (boottime_delta, duration),
            )
        else:
            clocks_valid = same_boot
            if awake_s > boottime_delta:
                awake_s = boottime_delta
            suspended_s = max(0.0, boottime_delta - awake_s)
            rep.say(
                "PASS",
                "clock-elapsed",
                "%.2fs boottime elapsed (requested %ds, wait=%s)"
                % (boottime_delta, duration, wait_mechanism),
            )

    # Check whether flip-ui wakelock activated mid-interval via wakeup_sources.
    flip_ui_woke_mid = False
    ws_s, ws_e = start["ws"], end["ws"]
    if ws_s["state"] == "ok" and ws_e["state"] == "ok" and ws_s["kind"] == ws_e["kind"]:
        for key, e_ws in ws_e["entries"].items():
            if e_ws["name"] == "flip-ui" and key in ws_s["entries"]:
                d_act, _, back = delta_u32(
                    ws_s["entries"][key]["active_count"], e_ws["active_count"]
                )
                if not back and d_act > 0:
                    flip_ui_woke_mid = True

    # Post-check 3: screen remained off.
    sc_end = end["screen"]
    screen_stayed_off = False
    if sc_end["reasons_on"]:
        rep.say(
            "FAIL",
            "screen-stayed-off",
            "screen was on at end (%s)" % ", ".join(sc_end["reasons_on"]),
        )
    elif not sc_end["known_off"]:
        rep.say(
            "FAIL",
            "screen-stayed-off",
            "/sys/class/leds/lcd-backlight/brightness unreadable at end",
        )
    elif flip_ui_woke_mid:
        rep.say(
            "FAIL",
            "screen-stayed-off",
            "flip-ui wakelock activated during the interval (screen woke mid-sample)",
        )
    else:
        screen_stayed_off = True
        rep.say("PASS", "screen-stayed-off", "inner display remained off throughout")

    # Post-check 4: USB / charger remained disconnected.
    ep_end = end["ext_power"]
    if ep_end["connected"]:
        rep.say(
            "FAIL",
            "usb-stayed-disconnected",
            "external power connected at end (%s)" % ep_end["summary"],
        )
        usb_confirmed_out = False
    elif not ep_end["known"]:
        rep.say(
            "TODO",
            "usb-stayed-disconnected",
            "cannot confirm cable unplugged at end (%s)" % ep_end["summary"],
        )
        usb_confirmed_out = False
    elif usb_confirmed_out:
        rep.say("PASS", "usb-stayed-disconnected", ep_end["summary"])
    else:
        rep.say("TODO", "usb-stayed-disconnected", "cable state unconfirmed at start")

    # Outer display state (State A: both dark vs State B: lid closed, outer lit).
    sub_s, sub_e = sc_start["sub_backlight"], sc_end["sub_backlight"]
    if sub_s is not None and sub_e is not None:
        state_desc = (
            "both screens dark (State A)"
            if (sub_s == 0 and sub_e == 0)
            else "outer display lit (State B: %d -> %d)" % (sub_s, sub_e)
        )
        rep.say("INFO", "outer-backlight", state_desc)
    else:
        rep.say("TODO", "outer-backlight", "/sys/class/leds/subbacklight/brightness not readable")

    # Suspend policy & active wakelock context.
    wl_union = sorted(set(sc_start["wakelocks"]) | set(sc_end["wakelocks"]))
    rep.say(
        "INFO",
        "suspend-policy",
        "autosuspend=%s nosuspend=%s devmode=%s active_wakelocks=%s"
        % (
            "enabled" if end["autosuspend"] else "absent(flip-suspendd idle)",
            "present" if end["nosuspend"] else "absent",
            "present(flip-deadman)" if end["devmode"] else "absent",
            ",".join(wl_union) if wl_union else "none",
        ),
    )

    # Time spent suspended (CLOCK_BOOTTIME - CLOCK_MONOTONIC).
    if clocks_valid and boottime_delta > 0:
        susp_pct = (100.0 * suspended_s) / boottime_delta
        rep.say(
            "INFO",
            "time-suspended",
            "%.2fs of %.2fs (%.1f%%) suspended, %.2fs awake"
            % (suspended_s, boottime_delta, susp_pct, awake_s),
        )
    else:
        rep.say("TODO", "time-suspended", "not computed: invalid elapsed clocks")

    # System suspend/resume counts (/sys/power/suspend_stats).
    resumes = None
    failed_suspends = None
    ss_start, ss_end = start["suspend_stats"], end["suspend_stats"]
    if not same_boot:
        rep.say("TODO", "suspend-wakes", "not computed: handset rebooted")
    elif ss_start["state"] == "malformed" or ss_end["state"] == "malformed":
        rep.say("FAIL", "suspend-wakes", "suspend_stats malformed or unreadable")
    elif ss_start["state"] == "ok" and ss_end["state"] == "ok":
        res_d = ss_end["success"] - ss_start["success"]
        fail_d = ss_end["fail"] - ss_start["fail"]
        if res_d < 0 or fail_d < 0:
            rep.say(
                "FAIL",
                "suspend-wakes",
                "suspend_stats went backwards (success %d->%d, fail %d->%d)"
                % (ss_start["success"], ss_end["success"], ss_start["fail"], ss_end["fail"]),
            )
        else:
            resumes = res_d
            failed_suspends = fail_d
            rate_str = (
                "%.3f resumes/s" % (resumes / boottime_delta)
                if (clocks_valid and boottime_delta > 0)
                else "n/a"
            )
            extra = []
            if failed_suspends > 0 and (ss_end["last_failed_dev"] or ss_end["last_failed_step"]):
                extra.append(
                    "last_fail=%s/%s" % (ss_end["last_failed_step"], ss_end["last_failed_dev"])
                )
            if resumes > 0 and end["last_resume_reason"]:
                extra.append("last_resume=%s" % end["last_resume_reason"])
            extra_str = (" (%s)" % ", ".join(extra)) if extra else ""
            rep.say(
                "INFO",
                "suspend-wakes",
                "%d system resumes (%s), %d failed suspends%s"
                % (resumes, rate_str, failed_suspends, extra_str),
            )
    else:
        rep.say(
            "TODO",
            "suspend-wakes",
            "/sys/power/suspend_stats not readable; cannot count actual system resumes",
        )

    # Per-source wakeup sources (/sys/class/wakeup/wakeup* or debugfs wakeup_sources).
    ws_deltas = []
    ws_total_events = None
    ws_total_suspend_wakes = None
    ws_total_active = None
    if not same_boot:
        rep.say("TODO", "wakeup-sources", "not computed: handset rebooted")
    elif ws_s["state"] == "malformed" or ws_e["state"] == "malformed":
        rep.say("FAIL", "wakeup-sources", "wakeup source interface malformed or corrupted")
    elif ws_s["state"] == "ok" and ws_e["state"] == "ok" and ws_s["kind"] == ws_e["kind"]:
        ws_backwards = False
        ev_sum = 0
        wk_sum = 0
        act_sum = 0
        bad_names = []
        any_wrap = False
        for key, e_ws in ws_e["entries"].items():
            s_ws = ws_s["entries"].get(key)
            if s_ws is None:
                d_act, w1, b1 = e_ws["active_count"], False, False
                d_ev, w2, b2 = e_ws["event_count"], False, False
                d_wk, w3, b3 = e_ws["wakeup_count"], False, False
                d_ms = e_ws["total_time_ms"]
                b_ms = d_ms < 0
            else:
                d_act, w1, b1 = delta_u32(s_ws["active_count"], e_ws["active_count"])
                d_ev, w2, b2 = delta_u32(s_ws["event_count"], e_ws["event_count"])
                d_wk, w3, b3 = delta_u32(s_ws["wakeup_count"], e_ws["wakeup_count"])
                d_ms = e_ws["total_time_ms"] - s_ws["total_time_ms"]
                b_ms = d_ms < 0
            if b1 or b2 or b3 or b_ms:
                ws_backwards = True
                bad_names.append(e_ws["name"])
                continue
            any_wrap = any_wrap or w1 or w2 or w3
            ev_sum += d_ev
            wk_sum += d_wk
            act_sum += d_act
            if d_ev > 0 or d_wk > 0 or d_act > 0 or d_ms > 0 or e_ws["active_time_ms"] > 0:
                ws_deltas.append({
                    "name": e_ws["name"],
                    "events": d_ev,
                    "suspend_wakes": d_wk,
                    "active": d_act,
                    "held_ms": d_ms,
                    "active_now_ms": e_ws["active_time_ms"],
                    "wrapped": w1 or w2 or w3,
                })

        if ws_backwards:
            rep.say(
                "FAIL",
                "wakeup-sources",
                "wakeup source counter went backwards (%s)" % ", ".join(sorted(set(bad_names))[:5]),
            )
        else:
            ws_total_events = ev_sum
            ws_total_suspend_wakes = wk_sum
            ws_total_active = act_sum
            ws_deltas.sort(
                key=lambda x: (x["suspend_wakes"], x["events"], x["held_ms"], x["active"]),
                reverse=True,
            )
            wrap_note = " [32-bit wrap unwrapped]" if any_wrap else ""
            rep.say(
                "INFO",
                "wakeup-sources",
                "%s: +%d events, +%d suspend-abort/wakes across %d active sources%s"
                % (ws_s["kind"], ev_sum, wk_sum, len(ws_deltas), wrap_note),
            )
            for row in ws_deltas[:5]:
                now_tag = (" [ACTIVE %dms]" % row["active_now_ms"]) if row["active_now_ms"] > 0 else ""
                w_tag = " [wrap]" if row["wrapped"] else ""
                rep.detail_line(
                    "events=+%d suspend_wakes=+%d active=+%d held=+%dms %s%s%s"
                    % (
                        row["events"],
                        row["suspend_wakes"],
                        row["active"],
                        row["held_ms"],
                        row["name"],
                        now_tag,
                        w_tag,
                    )
                )
    else:
        rep.say(
            "TODO",
            "wakeup-sources",
            "neither /sys/class/wakeup/wakeup* nor /sys/kernel/debug/wakeup_sources readable",
        )

    # Global /sys/power/wakeup_count delta.
    wc_s, wc_e = start["wc"], end["wc"]
    wc_delta = None
    if not same_boot:
        rep.say("TODO", "wakeup-count", "not computed: handset rebooted")
    elif wc_s["state"] == "malformed" or wc_e["state"] == "malformed":
        rep.say("FAIL", "wakeup-count", "/sys/power/wakeup_count malformed")
    elif wc_s["state"] == "blocked" or wc_e["state"] == "blocked":
        which = (
            "start and end"
            if (wc_s["state"] == "blocked" and wc_e["state"] == "blocked")
            else ("start" if wc_s["state"] == "blocked" else "end")
        )
        rep.say(
            "INFO",
            "wakeup-count",
            "/sys/power/wakeup_count blocked at %s (active wakeup source held; wakelocks=%s)"
            % (which, ",".join(wl_union) if wl_union else "kernel-internal"),
        )
    elif wc_s["state"] == "ok" and wc_e["state"] == "ok":
        d_wc, wc_wrap, wc_back = delta_u16(wc_s["value"], wc_e["value"])
        if wc_back and ws_total_active is not None and ws_total_active >= U16_HALF:
            d_wc = ws_total_active
            wc_wrap = True
            wc_back = False
        if wc_back:
            rep.say(
                "FAIL",
                "wakeup-count",
                "wakeup_count went backwards (%d -> %d)" % (wc_s["value"], wc_e["value"]),
            )
        else:
            wc_delta = d_wc
            rate_part = (
                " (%.2f/s)" % (wc_delta / boottime_delta)
                if (clocks_valid and boottime_delta > 0)
                else ""
            )
            wrap_part = " [16-bit wrap unwrapped]" if wc_wrap else ""
            rep.say(
                "INFO",
                "wakeup-count",
                "%d wakeup events%s%s" % (wc_delta, rate_part, wrap_part),
            )
    else:
        rep.say("TODO", "wakeup-count", "/sys/power/wakeup_count not readable")

    # /proc/interrupts deltas, classification, and < 5 wakeups/s budget.
    irqs_s_box, irqs_e_box = start["irqs"], end["irqs"]
    if not same_boot:
        rep.say("TODO", "wakeup-rate", "not judged: handset rebooted")
        rep.say("TODO", "wake-classification", "not computed: handset rebooted")
    elif irqs_s_box["state"] == "malformed" or irqs_e_box["state"] == "malformed":
        rep.say("FAIL", "irq-delta", "/proc/interrupts empty or malformed")
        rep.say("TODO", "wakeup-rate", "not judged: malformed /proc/interrupts")
        rep.say("TODO", "wake-classification", "not computed: malformed /proc/interrupts")
    elif irqs_s_box["state"] != "ok" or irqs_e_box["state"] != "ok":
        rep.say("TODO", "wakeup-rate", "/proc/interrupts not readable")
        rep.say("TODO", "wake-classification", "no /proc/interrupts data")
    else:
        irqs_s, irqs_e = irqs_s_box["irqs"], irqs_e_box["irqs"]
        irq_backwards_list = []
        irq_missing_list = []
        irq_rows = []
        hw_irq_delta = 0
        ipi_delta = 0
        any_irq_wrap = False

        for irq_id, s_row in irqs_s.items():
            if irq_id not in irqs_e and sum(s_row["cpus"].values()) > 0:
                irq_missing_list.append(irq_id)

        for irq_id, e_row in irqs_e.items():
            s_row = irqs_s.get(irq_id)
            row_delta = 0
            row_wrap = False
            if s_row is None:
                row_delta = sum(e_row["cpus"].values())
            else:
                all_cpus = sorted(set(s_row["cpus"]) | set(e_row["cpus"]))
                for cpu in all_cpus:
                    c_s = s_row["cpus"].get(cpu, 0)
                    c_e = e_row["cpus"].get(cpu, c_s)
                    d_c, w_c, b_c = delta_u32(c_s, c_e)
                    if b_c:
                        irq_backwards_list.append("%s/%s(%d->%d)" % (irq_id, cpu, c_s, c_e))
                    else:
                        row_delta += d_c
                        row_wrap = row_wrap or w_c
            any_irq_wrap = any_irq_wrap or row_wrap
            if e_row["is_ipi"]:
                ipi_delta += row_delta
            else:
                hw_irq_delta += row_delta
            if row_delta > 0:
                desc = ("%s %s" % (irq_id, e_row["label"])).strip()
                irq_rows.append({"desc": desc, "delta": row_delta, "wrapped": row_wrap})

        if irq_backwards_list or irq_missing_list:
            problems = irq_backwards_list[:4] + ["missing:%s" % m for m in irq_missing_list[:4]]
            rep.say(
                "FAIL",
                "irq-delta",
                "interrupt counters went backwards or disappeared: %s" % ", ".join(problems),
            )
            rep.say("TODO", "wakeup-rate", "not judged: invalid /proc/interrupts counter delta")
            rep.say("TODO", "wake-classification", "not computed: invalid /proc/interrupts delta")
        elif not clocks_valid or boottime_delta <= 0:
            rep.say("TODO", "wakeup-rate", "not judged: invalid elapsed clocks")
            rep.say("TODO", "wake-classification", "not computed: invalid elapsed clocks")
        elif not screen_stayed_off:
            rep.say("TODO", "wakeup-rate", "not judged: screen did not stay off")
            rep.say("TODO", "wake-classification", "not computed: screen did not stay off")
        else:
            total_irq_delta = hw_irq_delta + ipi_delta
            total_irq_rate = total_irq_delta / boottime_delta
            hw_irq_rate = hw_irq_delta / boottime_delta
            ipi_rate = ipi_delta / boottime_delta
            awake_irq_rate = (total_irq_delta / awake_s) if awake_s > 0.0 else 0.0
            res_rate = (resumes / boottime_delta) if resumes is not None else 0.0

            over_budget = (
                total_irq_delta >= WAKE_BUDGET_PER_SEC * boottime_delta
                or (resumes is not None and resumes >= WAKE_BUDGET_PER_SEC * boottime_delta)
            )
            res_part = (", %.3f resumes/s" % res_rate) if resumes is not None else ""
            wrap_part = " [32-bit wrap unwrapped]" if any_irq_wrap else ""
            rate_summary = (
                "%.2f IRQs/s (%.2f hw + %.2f IPI)%s over %.1fs (budget < %.0f/s)%s"
                % (total_irq_rate, hw_irq_rate, ipi_rate, res_part, boottime_delta, WAKE_BUDGET_PER_SEC, wrap_part)
            )
            if over_budget:
                rep.say("FAIL", "wakeup-rate", rate_summary)
            elif boottime_delta + JITTER_TOLERANCE_SEC < MIN_WAKE_PASS_SECONDS:
                rep.say(
                    "TODO",
                    "wakeup-rate",
                    "%s: within ceiling so far, need >= %ds"
                    % (rate_summary, MIN_WAKE_PASS_SECONDS),
                )
            else:
                rep.say("PASS", "wakeup-rate", rate_summary)

            # Explicit separation of actual system resumes vs IRQ activity while awake.
            if resumes is None:
                rep.say(
                    "INFO",
                    "wake-classification",
                    "suspend_stats unavailable; %d IRQs during %.1fs awake (%.2f IRQs/awake-s), %.1fs suspended"
                    % (total_irq_delta, awake_s, awake_irq_rate, suspended_s),
                )
            elif resumes == 0:
                wc_note = (
                    ", %d wakeup_count events" % wc_delta
                    if wc_delta is not None
                    else ""
                )
                rep.say(
                    "INFO",
                    "wake-classification",
                    "0 system resumes (no mem suspend entered); all %d IRQs (%.2f/s)%s were IRQ-while-awake over %.1fs"
                    % (total_irq_delta, total_irq_rate, wc_note, awake_s),
                )
            else:
                if ws_total_events is not None and ws_total_suspend_wakes is not None:
                    ws_awake = max(0, ws_total_events - ws_total_suspend_wakes)
                    ws_part = (
                        "; wakeup sources: %d suspend-wakes vs %d events while awake"
                        % (ws_total_suspend_wakes, ws_awake)
                    )
                elif wc_delta is not None:
                    ws_part = (
                        "; ~%d wakeup_count events beyond resumes fired while awake"
                        % max(0, wc_delta - resumes)
                    )
                else:
                    ws_part = ""
                rep.say(
                    "INFO",
                    "wake-classification",
                    "%d actual resumes from suspend (%.3f/s across %.1fs suspended) vs %d IRQs during %.1fs awake (%.2f IRQs/awake-s)%s"
                    % (resumes, res_rate, suspended_s, total_irq_delta, awake_s, awake_irq_rate, ws_part),
                )

            irq_rows.sort(key=lambda r: r["delta"], reverse=True)
            if irq_rows:
                rep.say("INFO", "top-irq-sources", "top %d interrupt lines by delta:" % min(5, len(irq_rows)))
                for r in irq_rows[:5]:
                    rep.detail_line(
                        "+%-8d (%6.2f/s) %s%s"
                        % (r["delta"], r["delta"] / boottime_delta, r["desc"], " [wrap]" if r["wrapped"] else "")
                    )

    # Optional userspace attribution for flip-ui (docs/platform/gui-wake-sources.md:161-163).
    gui_s, gui_e = start["gui"], end["gui"]
    if gui_s and gui_e and gui_s["pid"] == gui_e["pid"] and same_boot and clocks_valid and boottime_delta > 0:
        vol_d = gui_e["voluntary"] - gui_s["voluntary"]
        nonvol_d = gui_e["nonvoluntary"] - gui_s["nonvoluntary"]
        if vol_d >= 0 and nonvol_d >= 0:
            rep.say(
                "INFO",
                "gui-wakes",
                "flip-ui (pid %d) voluntary_ctxt_switches=+%d (%.2f/s), nonvoluntary=+%d"
                % (gui_e["pid"], vol_d, vol_d / boottime_delta, nonvol_d),
            )

    # Battery readings and <= 1 %/h standby drain budget.
    bat_s, bat_e = start["battery"], end["battery"]
    if not bat_s["capacity_valid"] or not bat_e["capacity_valid"]:
        rep.say(
            "FAIL",
            "battery-readable",
            "invalid or missing /sys/class/power_supply/battery/capacity (start=%s present=%s, end=%s present=%s)"
            % (bat_s["capacity"], bat_s["present"], bat_e["capacity"], bat_e["present"]),
        )
        rep.say("TODO", "battery-charge-counter", "skipped: primary battery capacity invalid")
        rep.say("TODO", "standby-drain", "not measured: valid 0..100% battery capacity required")
        return min(rep.fails, 125)

    rep.say(
        "PASS",
        "battery-readable",
        "capacity %d%% -> %d%% (%s -> %s)"
        % (bat_s["capacity"], bat_e["capacity"], bat_s["status"] or "unknown", bat_e["status"] or "unknown"),
    )

    v_part = (
        " voltage=%dmV->%dmV" % (bat_s["voltage_uv"] // 1000, bat_e["voltage_uv"] // 1000)
        if (bat_s["voltage_uv"] is not None and bat_e["voltage_uv"] is not None)
        else ""
    )
    t_part = (
        " temp=%.1fC->%.1fC" % (bat_s["temp_dc"] / 10.0, bat_e["temp_dc"] / 10.0)
        if (bat_s["temp_dc"] is not None and bat_e["temp_dc"] is not None)
        else ""
    )
    rep.say(
        "INFO",
        "battery-telemetry",
        "capacity=%d%%->%d%%%s%s" % (bat_s["capacity"], bat_e["capacity"], v_part, t_part),
    )

    if bat_s["charge_counter"] is not None and bat_e["charge_counter"] is not None:
        cc_delta = bat_s["charge_counter"] - bat_e["charge_counter"]
        cf_note = (
            " charge_full=%d" % bat_e["charge_full"]
            if bat_e["charge_full"] is not None
            else ""
        )
        cur_note = (
            " current_now=%d" % bat_e["current_now"]
            if bat_e["current_now"] is not None
            else ""
        )
        rep.say(
            "INFO",
            "battery-charge-counter",
            "charge_counter %d -> %d (delta %+d raw units;%s%s; scale unverified on handset)"
            % (bat_s["charge_counter"], bat_e["charge_counter"], -cc_delta, cf_note, cur_note),
        )
    elif bat_s["energy_now"] is not None and bat_e["energy_now"] is not None:
        rep.say(
            "INFO",
            "battery-charge-counter",
            "energy_now %d -> %d" % (bat_s["energy_now"], bat_e["energy_now"]),
        )
    elif bat_s["charge_now"] is not None and bat_e["charge_now"] is not None:
        rep.say(
            "INFO",
            "battery-charge-counter",
            "charge_now %d -> %d" % (bat_s["charge_now"], bat_e["charge_now"]),
        )
    else:
        rep.say(
            "TODO",
            "battery-charge-counter",
            "charge_counter/charge_now/energy_now not readable (mtk_battery.c omits energy_now/charge_now)",
        )

    cap_delta = bat_s["capacity"] - bat_e["capacity"]
    was_charging = (
        bat_s["status"] == "Charging"
        or bat_e["status"] == "Charging"
        or ep_end["connected"]
    )
    if was_charging:
        rep.say(
            "FAIL",
            "standby-drain",
            "external power / Charging state observed during interval; drain measurement invalid",
        )
    elif not clocks_valid or boottime_delta <= 0 or not screen_stayed_off or not usb_confirmed_out:
        rep.say(
            "TODO",
            "standby-drain",
            "not judged: screen-off, confirmed unplugged USB, and valid clocks required throughout",
        )
    elif cap_delta < 0:
        rep.say(
            "INFO",
            "battery-gain",
            "capacity rose +%d%% (%d%% -> %d%%) while %s"
            % (-cap_delta, bat_s["capacity"], bat_e["capacity"], bat_e["status"] or "unplugged"),
        )
        rep.say(
            "TODO",
            "standby-drain",
            "capacity rose +%d%% without Charging status (gauge relaxation or unrecorded charge); cannot prove <= %.2f %%/h"
            % (-cap_delta, DRAIN_BUDGET_PCT_PER_H),
        )
    else:
        drain_rate = (cap_delta * 3600.0) / boottime_delta
        step_rate = 3600.0 / boottime_delta
        min_true_drain = (max(0, cap_delta - 1) * 3600.0) / boottime_delta
        if boottime_delta + JITTER_TOLERANCE_SEC < MIN_DRAIN_PASS_SECONDS:
            if max(0, cap_delta - 1) * 3600.0 > DRAIN_BUDGET_PCT_PER_H * boottime_delta:
                rep.say(
                    "FAIL",
                    "standby-drain",
                    "%d%% over %.1fs = %.2f %%/h (>= %.2f %%/h after 1%% gauge step; exceeds <= %.2f %%/h)"
                    % (cap_delta, boottime_delta, drain_rate, min_true_drain, DRAIN_BUDGET_PCT_PER_H),
                )
            else:
                rep.say(
                    "TODO",
                    "standby-drain",
                    "%d%% over %.1fs (%.2f %%/h nominal, 1%% step = %.2f %%/h): need >= %ds (8h)"
                    % (cap_delta, boottime_delta, drain_rate, step_rate, MIN_DRAIN_PASS_SECONDS),
                )
        else:
            if cap_delta * 3600.0 <= DRAIN_BUDGET_PCT_PER_H * boottime_delta:
                rep.say(
                    "PASS",
                    "standby-drain",
                    "%d%% over %.1fs = %.3f %%/h (budget <= %.2f %%/h, 1%% step = +-%.3f %%/h)"
                    % (cap_delta, boottime_delta, drain_rate, DRAIN_BUDGET_PCT_PER_H, step_rate),
                )
            else:
                rep.say(
                    "FAIL",
                    "standby-drain",
                    "%d%% over %.1fs = %.3f %%/h (exceeds budget <= %.2f %%/h, 1%% step = +-%.3f %%/h)"
                    % (cap_delta, boottime_delta, drain_rate, DRAIN_BUDGET_PCT_PER_H, step_rate),
                )

    return min(rep.fails, 125)


def main():
    def _on_sigterm(_signum, _frame):
        raise _Terminated()

    signal.signal(signal.SIGTERM, _on_sigterm)
    try:
        duration, use_alarm = parse_args(sys.argv[1:])
        root_prefix = os.environ.get("FLIP_ROOT", "")
        sys.exit(run_sampler(duration, use_alarm, root_prefix))
    except KeyboardInterrupt:
        sys.stderr.write("FATAL: interrupted\n")
        sys.exit(130)
    except _Terminated:
        sys.stderr.write("FATAL: terminated\n")
        sys.exit(143)


if __name__ == "__main__":
    main()
