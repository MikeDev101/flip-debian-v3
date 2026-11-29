#!/usr/bin/env python3
"""Read-only power, boot, root-mode, shutdown-order and suspend lifecycle probe.

Reads kernel, initramfs, init and provenance state without modifying anything
on the handset, sending AT commands, touching serial/block devices or reading
process command lines, environments or subscriber/device identifiers.
"""
import sys

sys.dont_write_bytecode = True

import argparse
import errno
import json
import os
from pathlib import Path
import re
import select
import shlex
import signal
import stat
import struct
import subprocess
import time

STATUSES = ("PASS", "FAIL", "INFO", "TODO")
TEXT_LIMIT = 190
HOME_MS_BUDGET = 25000
STATE_LOGS_TRIM_LIMIT = 30
STATE_LOGS_WARN_THRESHOLD = 25
ATAG_BOOT_MAGIC = 0x41000802
ATAG_BOOT_WORDS = 3

BOOT_MODE_NAMES = {
    0: "normal",
    7: "alarm",
    8: "kpoc-charger",
    9: "low-power-charger",
}

ACTION_EXPECTED_RUNLEVELS = {
    "reboot": {"6"},
    "poweroff": {"0"},
    "halt": {"0"},
    "shutdown": {"0", "1", "6"},
}

STOP_GRAPH_WAITERS = ("sendsigs", "flip-android", "flip-nvram", "umountfs")
REQUIRED_STOP_TOKENS = ("flip-android", "flip-nvram", "$local_fs", "sendsigs")
CALIBRATION_MOUNTS = ("nvdata", "nvcfg", "protect_f", "protect_s", "persist")

SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._+@-]{1,64}$")
V1_TIME_RE = re.compile(r"^time=([0-9]{1,20})$")
V1_UPTIME_RE = re.compile(r"^uptime=([0-9]+(?:\.[0-9]+)?|-)$")
V1_BOOT_RE = re.compile(r"^boot=([0-9a-fA-F-]{1,64})$")
V1_ACTION_RE = re.compile(r"^action=([a-z0-9-]{1,15})$")
V1_RUNLEVEL_RE = re.compile(r"^runlevel=([016-])$")
DEADMAN_REBOOT_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) REBOOT: (.+)$"
)
RADIO_RESULTS_RE = re.compile(
    r"\+FLIPRADIO: shutdown results dereg=(\d+) radio=(\d+) modem=(\d+)"
)
SPM_WAKE_RE = re.compile(r"\[name:spm&?\].*?wake up by\s+([A-Za-z0-9_]+)")


class BrokenEnvironment(Exception):
    """Raised when required read-only /proc state cannot be inspected."""


def clean_text(text):
    collapsed = " ".join(str(text).replace("\t", " ").splitlines()).strip()
    if len(collapsed) > TEXT_LIMIT:
        return collapsed[: TEXT_LIMIT - 3] + "..."
    return collapsed


class Reporter:
    def __init__(self):
        self.rows = []
        self.seen = set()

    def say(self, status, item, text):
        if status not in STATUSES:
            raise ValueError("invalid status: %s" % status)
        if item in self.seen:
            raise ValueError("duplicate item: %s" % item)
        self.seen.add(item)
        self.rows.append((status, item, clean_text(text)))

    def emit(self):
        fails = 0
        for status, item, text in self.rows:
            if status == "FAIL":
                fails += 1
            print("%-5s %-26s %s" % (status, item, text))
        return min(fails, 125) if fails else 0


class RootReader:
    """Confined, read-only filesystem accessor supporting FLIP_ROOT fixtures."""

    def __init__(self, root_env):
        raw = (root_env or "").strip()
        self.live = raw in ("", "/")
        self.root = Path("/") if self.live else Path(raw).resolve()

    def relocate(self, abs_path):
        rel = abs_path.lstrip("/")
        return self.root / rel if rel else self.root

    def inside_root(self, candidate):
        if self.live:
            return True
        try:
            resolved = candidate.resolve()
        except OSError:
            return False
        return resolved == self.root or self.root in resolved.parents

    def parents_are_real_dirs(self, abs_path):
        rel = abs_path.lstrip("/")
        if not rel:
            return True
        parts = Path(rel).parts[:-1]
        cur = self.root
        for part in parts:
            cur = cur / part
            try:
                st = os.lstat(cur)
            except OSError:
                return False
            if not stat.S_ISDIR(st.st_mode):
                return False
        return True

    def lstat_confined(self, abs_path):
        if not self.parents_are_real_dirs(abs_path):
            return None, "bad-parent"
        target = self.relocate(abs_path)
        try:
            return os.lstat(target), "ok"
        except FileNotFoundError:
            return None, "missing"
        except OSError:
            return None, "error"

    def read_regular_bytes(self, abs_path, max_bytes=262144):
        if not self.parents_are_real_dirs(abs_path):
            target = self.relocate(abs_path)
            if os.path.lexists(target):
                return None, None, "not-regular"
            cur = self.root
            for part in Path(abs_path.lstrip("/")).parts[:-1]:
                cur = cur / part
                if os.path.islink(cur):
                    return None, None, "not-regular"
            return None, None, "missing"
        target = self.relocate(abs_path)
        try:
            lst = os.lstat(target)
        except FileNotFoundError:
            return None, None, "missing"
        except OSError:
            return None, None, "error"
        if not stat.S_ISREG(lst.st_mode):
            return None, lst.st_mode & 0o7777, "not-regular"
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        try:
            fd = os.open(target, flags)
        except OSError:
            return None, None, "error"
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode):
                return None, fst.st_mode & 0o7777, "not-regular"
            chunks = []
            total = 0
            while total < max_bytes:
                try:
                    buf = os.read(fd, min(65536, max_bytes - total))
                except InterruptedError:
                    continue
                except OSError as exc:
                    if exc.errno == errno.EINTR:
                        continue
                    return None, fst.st_mode & 0o7777, "error"
                if not buf:
                    break
                chunks.append(buf)
                total += len(buf)
            return b"".join(chunks), fst.st_mode & 0o7777, "ok"
        finally:
            os.close(fd)

    def read_regular(self, abs_path, max_bytes=262144):
        raw, mode, kind = self.read_regular_bytes(abs_path, max_bytes=max_bytes)
        if raw is None:
            return None, mode, kind
        return raw.decode("utf-8", errors="replace"), mode, kind

    def read_virtual_bytes(self, abs_path, max_bytes=262144):
        target = self.relocate(abs_path)
        if not os.path.lexists(target):
            return None
        try:
            resolved = target.resolve()
        except OSError:
            return None
        if not self.inside_root(resolved):
            return None
        try:
            lst = os.lstat(resolved)
        except OSError:
            return None
        if not stat.S_ISREG(lst.st_mode):
            return None
        try:
            fd = os.open(resolved, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError:
            return None
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode):
                return None
            chunks = []
            total = 0
            while total < max_bytes:
                try:
                    buf = os.read(fd, min(65536, max_bytes - total))
                except OSError as exc:
                    if exc.errno == errno.EINTR:
                        continue
                    return None
                if not buf:
                    break
                chunks.append(buf)
                total += len(buf)
            return b"".join(chunks)
        finally:
            os.close(fd)

    def read_virtual(self, abs_path, max_bytes=262144):
        raw = self.read_virtual_bytes(abs_path, max_bytes=max_bytes)
        if raw is None:
            return None
        return raw.decode("utf-8", errors="replace")

    def read_wakeup_count(self, timeout_ms=250):
        """Read /sys/power/wakeup_count with a hard deadline.

        Linux wakeup_count_show blocks in wait_event_interruptible while any
        wakeup source is active, ignoring O_NONBLOCK. Fork a short-lived reader
        so an active wakelock reports 'blocked' instead of hanging.
        """
        target = self.relocate("/sys/power/wakeup_count")
        if not os.path.lexists(target):
            return "missing", None
        try:
            resolved = target.resolve()
        except OSError:
            return "invalid", None
        if not self.inside_root(resolved):
            return "invalid", None
        try:
            lst = os.lstat(resolved)
        except OSError:
            return "invalid", None
        if stat.S_ISDIR(lst.st_mode) or stat.S_ISSOCK(lst.st_mode):
            return "invalid", None
        if self.live and not stat.S_ISREG(lst.st_mode):
            return "invalid", None

        rfd, wfd = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(rfd)
                fd = os.open(str(resolved), os.O_RDONLY | os.O_CLOEXEC)
                data = os.read(fd, 64)
                os.close(fd)
                os.write(wfd, data)
                os.close(wfd)
                os._exit(0)
            except BaseException:
                os._exit(1)

        os.close(wfd)
        poller = select.poll()
        poller.register(rfd, select.POLLIN | select.POLLHUP | select.POLLERR)
        deadline = time.monotonic() + (max(10, timeout_ms) / 1000.0)
        chunks = []
        finished = False
        try:
            while True:
                remaining_ms = int((deadline - time.monotonic()) * 1000)
                if remaining_ms <= 0:
                    break
                events = poller.poll(remaining_ms)
                if not events:
                    break
                try:
                    chunk = os.read(rfd, 64)
                except OSError as exc:
                    if exc.errno == errno.EINTR:
                        continue
                    break
                if not chunk:
                    finished = True
                    break
                chunks.append(chunk)
                if len(b"".join(chunks)) >= 64:
                    finished = True
                    break
            if finished:
                done_pid, status = os.waitpid(pid, os.WNOHANG)
                if done_pid == 0:
                    end = time.monotonic() + 1.0
                    while time.monotonic() < end:
                        done_pid, status = os.waitpid(pid, os.WNOHANG)
                        if done_pid == pid:
                            break
                        time.sleep(0.005)
                if done_pid == pid:
                    if os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0:
                        text = b"".join(chunks).decode("ascii", errors="replace").strip()
                        if text.isdecimal():
                            return "ok", int(text)
                    return "invalid", None
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)
            return "blocked", None
        finally:
            os.close(rfd)


def scan_processes(reader):
    """Scan /proc/[0-9]*/comm without ever reading cmdline or environ."""
    proc_dir = reader.relocate("/proc")
    if not proc_dir.is_dir() or proc_dir.is_symlink():
        raise BrokenEnvironment("cannot read /proc directory")
    by_comm = {}
    watchdog2_pids = []
    readable = 0
    try:
        entries = sorted(proc_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        raise BrokenEnvironment("cannot list /proc: %s" % exc)
    for entry in entries:
        if not entry.name.isdecimal():
            continue
        pid = int(entry.name)
        comm_raw = reader.read_virtual("/proc/%d/comm" % pid, max_bytes=128)
        if comm_raw is None:
            continue
        comm = comm_raw.strip()
        if not comm:
            continue
        readable += 1
        by_comm.setdefault(comm, []).append(pid)
        exe_link = entry / "exe"
        if exe_link.is_symlink():
            try:
                target = os.readlink(exe_link)
            except OSError:
                target = ""
            if target.endswith("/run/flip-wd/busybox") or target == "run/flip-wd/busybox":
                watchdog2_pids.append(pid)
    if readable == 0:
        raise BrokenEnvironment("cannot read any process under %s" % proc_dir)

    ui_vol = None
    ui_nonvol = None
    ui_pids = by_comm.get("flip-ui", [])
    if ui_pids:
        status_txt = reader.read_virtual("/proc/%d/status" % ui_pids[0], max_bytes=16384)
        if status_txt:
            for line in status_txt.splitlines():
                if line.startswith("voluntary_ctxt_switches:"):
                    val = line.split(":", 1)[1].strip()
                    if val.isdecimal():
                        ui_vol = int(val)
                elif line.startswith("nonvoluntary_ctxt_switches:"):
                    val = line.split(":", 1)[1].strip()
                    if val.isdecimal():
                        ui_nonvol = int(val)

    return {
        "by_comm": by_comm,
        "watchdog2_pids": watchdog2_pids,
        "flip_ui_pid": ui_pids[0] if ui_pids else None,
        "flip_ui_voluntary_ctxt_switches": ui_vol,
        "flip_ui_nonvoluntary_ctxt_switches": ui_nonvol,
    }


def read_dmesg(reader):
    override = os.environ.get("FLIP_DMESG")
    if override is not None:
        cmd_str = override.strip()
        if not cmd_str:
            return None
        try:
            cmd = shlex.split(cmd_str)
            done = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=5,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
        return done.stdout if done.returncode == 0 and done.stdout else None
    if not reader.live:
        return None
    try:
        done = subprocess.run(
            ["dmesg"],
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 and done.stdout else None


def read_clocks(reader):
    override = os.environ.get("FLIP_CLOCKS")
    if override is not None:
        parts = override.split()
        if len(parts) == 2:
            try:
                bt = float(parts[0])
                mono = float(parts[1])
                return bt, mono
            except ValueError:
                return None, None
        return None, None
    if not reader.live:
        return None, None
    try:
        bt = time.clock_gettime(time.CLOCK_BOOTTIME)
        mono = time.clock_gettime(time.CLOCK_MONOTONIC)
        return bt, mono
    except (AttributeError, OSError):
        return None, None


def run_power_provenance_status(reader):
    override = os.environ.get("FLIP_POWER_STATUS")
    if override is not None:
        cmd_str = override.strip()
        if not cmd_str:
            return False, "FLIP_POWER_STATUS is empty"
        try:
            cmd = shlex.split(cmd_str)
            done = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=5,
                stdin=subprocess.DEVNULL,
            )
            return done.returncode == 0, clean_text(done.stderr or done.stdout or "status %d" % done.returncode)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            return False, clean_text(exc)

    if reader.live:
        cmd = ["/usr/local/sbin/flip-power-provenance", "--root", "/", "--allow-live-root", "status"]
    else:
        installer = reader.relocate("/usr/local/sbin/flip-power-provenance")
        if not installer.is_file() or installer.is_symlink():
            return False, "/usr/local/sbin/flip-power-provenance missing"
        cmd = [sys.executable, "-I", "-B", str(installer), "--root", str(reader.root), "status"]
    try:
        done = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, clean_text(exc)
    return done.returncode == 0, clean_text(done.stderr or done.stdout or "status %d" % done.returncode)


def parse_depend_stop(text):
    """Parse /etc/init.d/.depend.stop targets and prerequisite edges."""
    joined = []
    buf = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        buf += line
        joined.append(buf)
        buf = ""
    if buf:
        joined.append(buf)

    targets = None
    deps = {}
    for line in joined:
        if line.startswith("TARGETS") and "=" in line:
            _, rhs = line.split("=", 1)
            targets = set(rhs.split())
        elif ":" in line:
            lhs, rhs = line.split(":", 1)
            for name in lhs.split():
                deps.setdefault(name, set()).update(rhs.split())
    return targets, deps


def depends_on(deps, waiter, prerequisite):
    """Return True if waiter depends directly or transitively on prerequisite."""
    visited = set()
    stack = list(deps.get(waiter, ()))
    while stack:
        cur = stack.pop()
        if cur == prerequisite:
            return True
        if cur in visited:
            continue
        visited.add(cur)
        stack.extend(deps.get(cur, ()))
    return False


def sanitize_comm(raw):
    cleaned = "".join(
        ch if ("a" <= ch <= "z" or "A" <= ch <= "Z" or "0" <= ch <= "9" or ch in "._+@-?") else "_"
        for ch in raw
    )
    return cleaned[:16] if cleaned else "?"


def parse_v1_line(line):
    """Parse one v1 record from shutdown-requests.log; return dict or None."""
    parts = line.strip().split()
    if len(parts) != 7 or parts[0] != "v1":
        return None
    m_time = V1_TIME_RE.match(parts[1])
    m_up = V1_UPTIME_RE.match(parts[2])
    m_boot = V1_BOOT_RE.match(parts[3])
    m_act = V1_ACTION_RE.match(parts[4])
    m_rl = V1_RUNLEVEL_RE.match(parts[5])
    if not (m_time and m_up and m_boot and m_act and m_rl and parts[6].startswith("chain=")):
        return None
    chain_raw = parts[6][6:]
    if not chain_raw:
        return None
    comms = []
    if chain_raw != "-":
        for hop in chain_raw.split("/")[:16]:
            if ":" not in hop:
                return None
            pid_s, comm_s = hop.split(":", 1)
            if not pid_s.isdecimal() or not comm_s:
                return None
            comms.append(sanitize_comm(comm_s))
    up_s = m_up.group(1)
    return {
        "time": int(m_time.group(1)),
        "uptime": float(up_s) if up_s != "-" else None,
        "boot": m_boot.group(1),
        "action": m_act.group(1),
        "runlevel": m_rl.group(1),
        "caller": comms[0] if comms else "-",
        "chain_head": comms[0] if comms else "-",
        "chain_tail": comms[-1] if comms else "-",
        "comms": comms,
    }


def read_provenance(reader):
    """Read and validate shutdown-requests.log(.1) and flip-radio-shutdown.log."""
    old_txt, old_mode, old_kind = reader.read_regular("/state/logs/shutdown-requests.log.1")
    cur_txt, cur_mode, cur_kind = reader.read_regular("/state/logs/shutdown-requests.log")

    records = []
    fragments = 0
    for txt in (old_txt, cur_txt):
        if not txt:
            continue
        for raw in txt.splitlines():
            if not raw.strip():
                continue
            parsed = parse_v1_line(raw)
            if parsed is None:
                fragments += 1
            else:
                records.append(parsed)

    rlog_txt, rlog_mode, rlog_kind = reader.read_regular("/var/log/flip-radio-shutdown.log")
    radio_info = {
        "kind": rlog_kind,
        "mode": ("0%o" % rlog_mode) if rlog_mode is not None else None,
        "present": rlog_kind == "ok",
        "provenance_ready": False,
        "provenance_failed": False,
        "audio_ready": False,
        "audio_timed_out": False,
        "complete": False,
        "incomplete": False,
        "already_stopped": False,
        "sequence_complete": False,
        "results": None,
    }
    if rlog_kind == "ok" and rlog_txt is not None:
        lines = [ln.strip() for ln in rlog_txt.splitlines() if ln.strip()]
        radio_info["provenance_ready"] = "shutdown provenance ready" in lines
        radio_info["provenance_failed"] = any(
            ln in ("shutdown provenance unavailable", "shutdown provenance timed out")
            for ln in lines
        )
        radio_info["audio_ready"] = "audio shutdown peer ready" in lines
        radio_info["audio_timed_out"] = "audio shutdown peer timed out" in lines
        radio_info["complete"] = "radio shutdown complete" in lines
        radio_info["incomplete"] = (
            "radio shutdown incomplete" in lines
            or any("ERROR radio shutdown incomplete" in ln for ln in lines)
        )
        radio_info["already_stopped"] = "radio already stopped" in lines
        radio_info["sequence_complete"] = any(
            "+FLIPRADIO: shutdown sequence complete" in ln for ln in lines
        )
        matches = list(RADIO_RESULTS_RE.finditer(rlog_txt))
        if matches:
            last_m = matches[-1]
            radio_info["results"] = [int(last_m.group(1)), int(last_m.group(2)), int(last_m.group(3))]

    return {
        "log_kind": cur_kind,
        "log_mode": cur_mode,
        "old_kind": old_kind,
        "old_mode": old_mode,
        "records": records,
        "fragments": fragments,
        "radio_shutdown_log": radio_info,
    }


def parse_atag_boot(raw_bytes):
    """Decode /proc/device-tree/chosen/atag,boot ({size=3, tag=0x41000802, mode})."""
    if raw_bytes is None:
        return "missing", None, None
    if len(raw_bytes) != 12:
        return "malformed", None, "expected 12 bytes, got %d" % len(raw_bytes)
    size, tag, mode = struct.unpack("<III", raw_bytes)
    if size != ATAG_BOOT_WORDS or tag != ATAG_BOOT_MAGIC:
        return "malformed", None, "unexpected header size=%d tag=0x%x" % (size, tag)
    return "ok", mode, BOOT_MODE_NAMES.get(mode, "mode-%d" % mode)


def parse_cmdline_safe(raw_txt):
    """Extract only allowlisted non-identifying boot parameters from /proc/cmdline."""
    info = {
        "bootreason": None,
        "androidboot_mode": None,
        "has_battery_removed": None,
        "flip_rescue": False,
        "flip_deadline": None,
    }
    if not raw_txt:
        return info
    for tok in raw_txt.split():
        if tok == "flip.rescue":
            info["flip_rescue"] = True
        elif tok.startswith("androidboot.bootreason="):
            val = tok.split("=", 1)[1]
            if SAFE_NAME_RE.match(val):
                info["bootreason"] = val
        elif tok.startswith("androidboot.mode="):
            val = tok.split("=", 1)[1]
            if SAFE_NAME_RE.match(val):
                info["androidboot_mode"] = val
        elif tok.startswith("has_battery_removed="):
            val = tok.split("=", 1)[1]
            if val in ("0", "1"):
                info["has_battery_removed"] = int(val)
        elif tok.startswith("flip.deadline="):
            val = tok.split("=", 1)[1]
            if val.isdecimal():
                info["flip_deadline"] = int(val)
    return info


def parse_mounts(raw_txt):
    """Return {mountpoint: (device, fstype, set(options))} using last mount on point."""
    mounts = {}
    if not raw_txt:
        return mounts
    for line in raw_txt.splitlines():
        parts = line.split()
        if len(parts) >= 4:
            mounts[parts[1]] = (parts[0], parts[2], set(parts[3].split(",")))
    return mounts


def scan_device_wakeups(reader):
    """Walk /sys/devices (without following symlinks) for wakeup-enabled devices."""
    base = reader.relocate("/sys/devices")
    result = {}
    if not base.is_dir() or base.is_symlink():
        return result
    stack = [(base, 0)]
    while stack and len(result) < 64:
        cur, depth = stack.pop()
        if depth > 8:
            continue
        power_dir = cur / "power"
        if power_dir.is_dir() and not power_dir.is_symlink():
            rel_wc = "/" + str((power_dir / "wakeup_count").relative_to(reader.root))
            wc_txt = reader.read_virtual(rel_wc, max_bytes=64)
            if wc_txt is not None and wc_txt.strip().isdecimal():
                wc = int(wc_txt.strip())
                rel_w = "/" + str((power_dir / "wakeup").relative_to(reader.root))
                w_state = (reader.read_virtual(rel_w, max_bytes=32) or "").strip()
                rel_ab = "/" + str((power_dir / "wakeup_abort_count").relative_to(reader.root))
                ab_txt = (reader.read_virtual(rel_ab, max_bytes=64) or "").strip()
                ab = int(ab_txt) if ab_txt.isdecimal() else 0
                rel_ac = "/" + str((power_dir / "wakeup_active").relative_to(reader.root))
                ac_txt = (reader.read_virtual(rel_ac, max_bytes=64) or "").strip()
                ac = int(ac_txt) if ac_txt.isdecimal() else 0
                if w_state == "enabled" or wc > 0 or ab > 0 or ac > 0:
                    name = cur.name
                    if name in result:
                        name = str(cur.relative_to(base))
                    result[name] = {"wakeup_count": wc, "abort_count": ab, "active": ac}
        try:
            children = sorted(cur.iterdir(), key=lambda p: p.name, reverse=True)
        except OSError:
            continue
        for child in children:
            if child.name == "power" or child.is_symlink():
                continue
            try:
                if child.is_dir():
                    stack.append((child, depth + 1))
            except OSError:
                continue
    return result


def parse_spm_wake_reasons(dmesg_txt):
    counts = {}
    if not dmesg_txt:
        return counts
    for match in SPM_WAKE_RE.finditer(dmesg_txt):
        reason = match.group(1)
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def parse_int_virtual(reader, path):
    txt = reader.read_virtual(path, max_bytes=64)
    if txt is None:
        return None
    s = txt.strip()
    if s.lstrip("-").isdecimal():
        try:
            return int(s)
        except ValueError:
            return None
    return None


def parse_props(props_txt):
    """Return ordered list of (key, value) and dict of last values."""
    ordered = []
    last = {}
    if not props_txt:
        return ordered, last
    for line in props_txt.splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            ordered.append((k, v))
            last[k] = v
    return ordered, last


def collect_state(reader):
    """Gather all read-only lifecycle evidence from reader."""
    procs = scan_processes(reader)
    boot_id_raw = reader.read_virtual("/proc/sys/kernel/random/boot_id", max_bytes=128)
    boot_id = boot_id_raw.strip() if boot_id_raw else ""

    uptime_raw = reader.read_virtual("/proc/uptime", max_bytes=128)
    uptime_s = None
    if uptime_raw:
        parts = uptime_raw.split()
        if parts:
            try:
                uptime_s = float(parts[0])
            except ValueError:
                uptime_s = None

    boottime_s, monotonic_s = read_clocks(reader)
    suspended_s = (
        round(boottime_s - monotonic_s, 3)
        if (boottime_s is not None and monotonic_s is not None)
        else None
    )

    timeout_env = os.environ.get("FLIP_WAKEUP_TIMEOUT_MS", "250")
    wakeup_timeout_ms = int(timeout_env) if timeout_env.isdecimal() else 250
    wc_state, wc_val = reader.read_wakeup_count(timeout_ms=wakeup_timeout_ms)

    dmesg_txt = read_dmesg(reader)
    provenance = read_provenance(reader)

    root_txt, _, root_kind = reader.read_regular("/run/flip-root", max_bytes=64)
    root_name = root_txt.strip() if root_kind == "ok" and root_txt else None
    att_txt, _, att_kind = reader.read_regular("/run/flip-attempt", max_bytes=64)
    boot_attempt = (
        int(att_txt.strip())
        if att_kind == "ok" and att_txt and att_txt.strip().isdecimal()
        else None
    )
    state_att_txt, _, state_att_kind = reader.read_regular("/state/attempts", max_bytes=64)
    state_attempts = (
        int(state_att_txt.strip())
        if state_att_kind == "ok" and state_att_txt and state_att_txt.strip().isdecimal()
        else None
    )
    committed_st, committed_kind = reader.lstat_confined("/run/flip-committed")
    committed = committed_kind == "ok" and committed_st is not None
    devmode_st, devmode_kind = reader.lstat_confined("/state/devmode")
    devmode = devmode_kind == "ok" and devmode_st is not None

    atag_kind, boot_mode, boot_mode_name = parse_atag_boot(
        reader.read_virtual_bytes("/proc/device-tree/chosen/atag,boot", max_bytes=64)
    )
    cmdline = parse_cmdline_safe(reader.read_virtual("/proc/cmdline", max_bytes=8192))

    wakelock_raw = reader.read_virtual("/sys/power/wake_lock", max_bytes=4096)
    wakelocks = sorted(
        sanitize_comm(tok) for tok in (wakelock_raw.split() if wakelock_raw else [])
    )
    power_state_raw = reader.read_virtual("/sys/power/state", max_bytes=256)
    power_states = power_state_raw.split() if power_state_raw is not None else None
    wake_unlock_present = os.path.lexists(reader.relocate("/sys/power/wake_unlock"))
    autosleep_present = os.path.lexists(reader.relocate("/sys/power/autosleep"))
    debugfs_ws_present = reader.read_virtual("/sys/kernel/debug/wakeup_sources", max_bytes=256) is not None

    susp_success = parse_int_virtual(reader, "/sys/power/suspend_stats/success")
    susp_fail = parse_int_virtual(reader, "/sys/power/suspend_stats/fail")
    last_failed_dev = (reader.read_virtual("/sys/power/suspend_stats/last_failed_dev", max_bytes=128) or "").strip()
    last_failed_step = (reader.read_virtual("/sys/power/suspend_stats/last_failed_step", max_bytes=128) or "").strip()
    last_failed_errno = (reader.read_virtual("/sys/power/suspend_stats/last_failed_errno", max_bytes=128) or "").strip()

    autosuspend_st, autosuspend_kind = reader.lstat_confined("/etc/flip/autosuspend")
    autosuspend = autosuspend_kind == "ok" and autosuspend_st is not None
    nosuspend_st, nosuspend_kind = reader.lstat_confined("/run/flip-nosuspend")
    nosuspend = nosuspend_kind == "ok" and nosuspend_st is not None

    display_txt, _, display_kind = reader.read_regular("/run/flip-device/display", max_bytes=16)
    display = display_txt.strip() if display_kind == "ok" and display_txt else ""
    charge_txt, _, charge_kind = reader.read_regular("/run/flip-device/charge", max_bytes=16)
    charge = charge_txt.strip() if charge_kind == "ok" and charge_txt else ""
    backlight = parse_int_virtual(reader, "/sys/class/leds/lcd-backlight/brightness")
    usb_online = parse_int_virtual(reader, "/sys/class/power_supply/usb/online")
    charger_online = parse_int_virtual(reader, "/sys/class/power_supply/charger/online")
    ac_online = parse_int_virtual(reader, "/sys/class/power_supply/ac/online")
    battery_cap = parse_int_virtual(reader, "/sys/class/power_supply/battery/capacity")
    battery_status = (reader.read_virtual("/sys/class/power_supply/battery/status", max_bytes=64) or "").strip()
    udc_state = (reader.read_virtual("/sys/class/udc/musb-hdrc/state", max_bytes=64) or "").strip()

    props_txt, _, _ = reader.read_regular("/run/android-props", max_bytes=262144)
    props_ordered, props_last = parse_props(props_txt)
    md1_boot = (reader.read_virtual("/sys/kernel/ccci/boot", max_bytes=128) or "").strip()
    restore_txt, _, restore_kind = reader.read_regular("/run/flip-radio-restore", max_bytes=64)
    restore_val = restore_txt.strip() if restore_kind == "ok" and restore_txt else ""
    shutdown_marker_st, shutdown_marker_kind = reader.lstat_confined("/run/flip-radio-shutdown")
    shutdown_marker = shutdown_marker_kind == "ok" and shutdown_marker_st is not None

    by_comm = procs["by_comm"]
    return {
        "reader": reader,
        "procs": procs,
        "boot_id": boot_id,
        "uptime_s": uptime_s,
        "boottime_s": boottime_s,
        "monotonic_s": monotonic_s,
        "suspended_s": suspended_s,
        "wakeup_count_state": wc_state,
        "wakeup_count": wc_val,
        "dmesg": dmesg_txt,
        "provenance": provenance,
        "root_name": root_name,
        "boot_attempt": boot_attempt,
        "state_attempts": state_attempts,
        "committed": committed,
        "devmode": devmode,
        "atag_kind": atag_kind,
        "boot_mode": boot_mode,
        "boot_mode_name": boot_mode_name,
        "cmdline": cmdline,
        "wakelocks": wakelocks,
        "wakelock_readable": wakelock_raw is not None,
        "power_states": power_states,
        "wake_unlock_present": wake_unlock_present,
        "autosleep_present": autosleep_present,
        "debugfs_ws_present": debugfs_ws_present,
        "suspend_stats": {
            "success": susp_success,
            "fail": susp_fail,
            "last_failed_dev": last_failed_dev,
            "last_failed_step": last_failed_step,
            "last_failed_errno": last_failed_errno,
        },
        "autosuspend": autosuspend,
        "nosuspend": nosuspend,
        "display": display,
        "charge": charge,
        "backlight": backlight,
        "usb_online": usb_online,
        "charger_online": charger_online,
        "ac_online": ac_online,
        "battery_capacity": battery_cap,
        "battery_status": battery_status,
        "udc_state": udc_state,
        "props_ordered": props_ordered,
        "props_last": props_last,
        "md1_boot": md1_boot,
        "restore": restore_val,
        "shutdown_marker": shutdown_marker,
        "device_wakeups": scan_device_wakeups(reader),
        "spm_wake_reasons": parse_spm_wake_reasons(dmesg_txt),
        "rild_pid": by_comm.get("flip-rild", [None])[0],
        "mux_pid": by_comm.get("gsm0710muxd", [None])[0],
        "fsd_pid": by_comm.get("ccci_fsd", [None])[0],
        "shim_pid": by_comm.get("android-shim", [None])[0],
    }


def evaluate_prior_boot_records(boot_records):
    """Evaluate all v1 provenance records belonging to one earlier boot."""
    requests = [r for r in boot_records if r["runlevel"] == "-" and r["action"] != "stop"]
    stops = [r for r in boot_records if r["action"] == "stop" and r["runlevel"] in ("0", "1", "6")]
    last_req = requests[-1] if requests else None
    last_stop = stops[-1] if stops else None
    return last_req, last_stop, requests, stops


def check_shutdown_domain(state, rep):
    reader = state["reader"]

    # 1. stop-hook-links
    hook_txt, hook_mode, hook_kind = reader.read_regular("/etc/init.d/flip-radio-shutdown")
    rc_missing = []
    for level in ("0", "1", "6"):
        rc_dir = reader.relocate("/etc/rc%s.d" % level)
        found = False
        if rc_dir.is_dir() and not rc_dir.is_symlink():
            try:
                for entry in rc_dir.iterdir():
                    if entry.name.startswith("K") and entry.name.endswith("flip-radio-shutdown") and entry.is_symlink():
                        target = os.readlink(entry)
                        if target.endswith("init.d/flip-radio-shutdown"):
                            found = True
                            break
            except OSError:
                found = False
        if not found:
            rc_missing.append("rc%s.d" % level)

    if hook_kind != "ok" or not hook_txt or not (hook_mode and (hook_mode & 0o111)):
        rep.say("FAIL", "stop-hook-links", "/etc/init.d/flip-radio-shutdown missing, not regular, or not executable")
    else:
        req_stop = set()
        for line in hook_txt.splitlines():
            if line.startswith("# Required-Stop:"):
                req_stop.update(line.split(":", 1)[1].split())
        missing_lsb = [tok for tok in REQUIRED_STOP_TOKENS if tok not in req_stop]
        if missing_lsb:
            rep.say("FAIL", "stop-hook-links", "Required-Stop missing: %s" % ", ".join(missing_lsb))
        elif rc_missing:
            rep.say("FAIL", "stop-hook-links", "missing K*flip-radio-shutdown link in: %s" % ", ".join(rc_missing))
        else:
            rep.say("PASS", "stop-hook-links", "flip-radio-shutdown executable with LSB stop edges and rc0/1/6 K-links")

    # 2. stop-order-graph
    dep_txt, _, dep_kind = reader.read_regular("/etc/init.d/.depend.stop")
    if dep_kind == "missing":
        rep.say("TODO", "stop-order-graph", "not checked: /etc/init.d/.depend.stop absent")
    elif dep_kind != "ok" or dep_txt is None:
        rep.say("FAIL", "stop-order-graph", "/etc/init.d/.depend.stop is not a readable regular file")
    else:
        targets, deps = parse_depend_stop(dep_txt)
        problems = []
        if targets is not None and "flip-radio-shutdown" not in targets:
            problems.append("flip-radio-shutdown absent from TARGETS")
        for waiter in STOP_GRAPH_WAITERS:
            if waiter not in deps or not depends_on(deps, waiter, "flip-radio-shutdown"):
                problems.append("%s does not wait for flip-radio-shutdown" % waiter)
        if "umountroot" not in deps or not depends_on(deps, "umountroot", "umountfs"):
            problems.append("umountroot does not wait for umountfs")
        for term in ("halt", "reboot"):
            if term not in deps or not depends_on(deps, term, "umountroot"):
                problems.append("%s does not wait for umountroot" % term)
        if problems:
            rep.say("FAIL", "stop-order-graph", "; ".join(problems))
        else:
            rep.say(
                "PASS",
                "stop-order-graph",
                "sendsigs, flip-android, flip-nvram and umountfs wait for flip-radio-shutdown; umountroot precedes halt/reboot",
            )

    # 3. provenance-wrappers
    wrap_ok, wrap_detail = run_power_provenance_status(reader)
    _, helper_mode, helper_kind = reader.read_regular("/usr/lib/flip/flip-power-record", max_bytes=16)
    helper_ok = helper_kind == "ok" and bool(helper_mode and (helper_mode & 0o111))
    if wrap_ok and helper_ok:
        rep.say("PASS", "provenance-wrappers", "request wrappers verified and /usr/lib/flip/flip-power-record executable")
    elif not wrap_ok:
        rep.say("FAIL", "provenance-wrappers", "installer status failed: %s" % wrap_detail)
    else:
        rep.say("FAIL", "provenance-wrappers", "/usr/lib/flip/flip-power-record missing, symlink, or not executable")

    # 4. last-shutdown-record
    prov = state["provenance"]
    boot_id = state["boot_id"]
    prior_stop_record = None
    if prov["log_kind"] == "not-regular" or prov["old_kind"] == "not-regular":
        rep.say("FAIL", "last-shutdown-record", "provenance journal or .1 is not a regular file")
    elif prov["log_kind"] == "error" or prov["old_kind"] == "error":
        rep.say("FAIL", "last-shutdown-record", "provenance journal could not be read")
    elif prov["log_kind"] == "missing":
        rep.say("TODO", "last-shutdown-record", "no /state/logs/shutdown-requests.log yet")
    elif not boot_id:
        rep.say("FAIL", "last-shutdown-record", "current boot_id is unreadable")
    elif prov["log_mode"] != 0o600 or (prov["old_kind"] == "ok" and prov["old_mode"] != 0o600):
        bad_mode = prov["log_mode"] if prov["log_mode"] != 0o600 else prov["old_mode"]
        rep.say("FAIL", "last-shutdown-record", "journal mode 0%o, want 0600" % (bad_mode or 0))
    else:
        earlier_boots = []
        grouped = {}
        for rec in prov["records"]:
            if rec["boot"] == boot_id:
                continue
            b = rec["boot"]
            if not earlier_boots or earlier_boots[-1] != b:
                earlier_boots.append(b)
                grouped[len(earlier_boots) - 1] = []
            grouped[len(earlier_boots) - 1].append(rec)

        if not earlier_boots:
            rep.say("TODO", "last-shutdown-record", "no provenance record from an earlier boot")
        else:
            last_group = grouped[len(earlier_boots) - 1]
            req, stop, _, _ = evaluate_prior_boot_records(last_group)
            prior_stop_record = stop
            frag_note = " (%d truncated fragment(s) skipped)" % prov["fragments"] if prov["fragments"] else ""
            if req and req["action"].startswith("reboot2") and not stop:
                rep.say(
                    "INFO",
                    "last-shutdown-record",
                    "direct %s requested by %s (bypasses init runlevel stop by design)%s"
                    % (req["action"], req["caller"], frag_note),
                )
            elif req and not stop:
                rep.say(
                    "FAIL",
                    "last-shutdown-record",
                    "action=%s requested by %s but no runlevel stop was recorded%s"
                    % (req["action"], req["caller"], frag_note),
                )
            elif stop and not req:
                rep.say(
                    "INFO",
                    "last-shutdown-record",
                    "stop runlevel=%s without wrapper request (signal to init or telinit)%s"
                    % (stop["runlevel"], frag_note),
                )
            elif req and stop:
                allowed = ACTION_EXPECTED_RUNLEVELS.get(req["action"])
                if allowed is not None and stop["runlevel"] not in allowed:
                    rep.say(
                        "FAIL",
                        "last-shutdown-record",
                        "action=%s mismatches stop runlevel=%s%s"
                        % (req["action"], stop["runlevel"], frag_note),
                    )
                elif (
                    req["uptime"] is not None
                    and stop["uptime"] is not None
                    and stop["uptime"] + 0.05 < req["uptime"]
                ):
                    rep.say(
                        "FAIL",
                        "last-shutdown-record",
                        "stop uptime %.2fs precedes request uptime %.2fs" % (stop["uptime"], req["uptime"]),
                    )
                elif stop["chain_head"] not in ("flip-radio-shut", "?"):
                    rep.say(
                        "FAIL",
                        "last-shutdown-record",
                        "unexpected stop caller %s (expected flip-radio-shut)" % stop["chain_head"],
                    )
                else:
                    delta = (
                        "%.2fs" % (stop["uptime"] - req["uptime"])
                        if (req["uptime"] is not None and stop["uptime"] is not None)
                        else "n/a"
                    )
                    rep.say(
                        "PASS",
                        "last-shutdown-record",
                        "action=%s by %s -> stop runlevel=%s (%s, chain %s..%s)%s"
                        % (
                            req["action"],
                            req["caller"],
                            stop["runlevel"],
                            delta,
                            stop["chain_head"],
                            stop["chain_tail"],
                            frag_note,
                        ),
                    )
            else:
                rep.say("FAIL", "last-shutdown-record", "earlier boot has no valid request or stop line")

    # 5. radio-stop-before-services
    rlog = prov["radio_shutdown_log"]
    if rlog["kind"] == "not-regular" or rlog["kind"] == "error":
        rep.say("FAIL", "radio-stop-before-services", "/var/log/flip-radio-shutdown.log is not a readable regular file")
    elif not rlog["present"]:
        if prior_stop_record is not None:
            rep.say("FAIL", "radio-stop-before-services", "provenance recorded a stop, but /var/log/flip-radio-shutdown.log is missing")
        else:
            rep.say("TODO", "radio-stop-before-services", "no /var/log/flip-radio-shutdown.log yet")
    elif rlog["provenance_failed"]:
        rep.say("FAIL", "radio-stop-before-services", "flip-radio-shutdown reported provenance helper failure or timeout")
    elif prior_stop_record is not None and not rlog["provenance_ready"]:
        rep.say(
            "FAIL",
            "radio-stop-before-services",
            "radio shutdown log lacks 'shutdown provenance ready': log may not match recorded runlevel stop",
        )
    elif rlog["incomplete"]:
        rep.say("FAIL", "radio-stop-before-services", "last radio shutdown reported incomplete")
    elif rlog["already_stopped"]:
        rep.say(
            "INFO",
            "radio-stop-before-services",
            "modem socket was already absent at stop entry (provenance_ready=%s)" % rlog["provenance_ready"],
        )
    elif rlog["complete"]:
        res = rlog["results"]
        if res is None or res[1:] != [0, 0] or not rlog["sequence_complete"]:
            rep.say(
                "FAIL",
                "radio-stop-before-services",
                "radio shutdown complete line present, but stage results (%s) or event tail missing/non-zero" % res,
            )
        else:
            ims_note = "IMS dereg confirmed" if res[0] == 0 else "IMS dereg=%d bounded fallback" % res[0]
            audio_note = "audio=ready" if rlog["audio_ready"] else ("audio=timeout" if rlog["audio_timed_out"] else "audio=skipped")
            rep.say(
                "PASS",
                "radio-stop-before-services",
                "modem off while services alive (dereg=%d radio=0 modem=0, %s, %s)" % (res[0], ims_note, audio_note),
            )
    else:
        rep.say("FAIL", "radio-stop-before-services", "unrecognised /var/log/flip-radio-shutdown.log outcome")

    # 6. unrecorded-boot-gap
    gap_fails = []
    gap_notes = []
    if state["boot_attempt"] is not None and state["boot_attempt"] > 1:
        gap_fails.append("boot attempt=%d (>1: %d unrecorded/failed boot(s) preceded this boot)" % (
            state["boot_attempt"], state["boot_attempt"] - 1
        ))

    deadman_txt, _, deadman_kind = reader.read_regular("/state/logs/deadman.log")
    if deadman_kind == "ok" and deadman_txt:
        reboots = []
        for line in deadman_txt.splitlines():
            m = DEADMAN_REBOOT_RE.match(line.strip())
            if m:
                reboots.append((m.group(1), m.group(2)))
        if reboots:
            ts_str, reason = reboots[-1]
            try:
                dm_epoch = int(time.mktime(time.strptime(ts_str, "%Y-%m-%d %H:%M:%S")))
            except (ValueError, OverflowError):
                dm_epoch = None
            if (
                prior_stop_record is not None
                and dm_epoch is not None
                and prior_stop_record["time"] >= 1700000000
                and dm_epoch > prior_stop_record["time"] + 5
            ):
                gap_fails.append("deadman REBOOT (%s) occurred after last recorded stop" % clean_text(reason)[:60])
            else:
                gap_notes.append("deadman history=%d" % len(reboots))

    batt_txt, _, batt_kind = reader.read_regular("/var/lib/flip/battery-last-shutdown.json")
    if batt_kind == "not-regular":
        gap_fails.append("battery-last-shutdown.json is not a regular file")
    elif batt_kind == "ok" and batt_txt:
        try:
            batt_obj = json.loads(batt_txt)
            if not batt_obj.get("shutdown_requested", False):
                gap_fails.append("battery-last-shutdown.json records unaccepted critical shutdown")
            else:
                gap_notes.append("battery_last_shutdown=%s" % sanitize_comm(str(batt_obj.get("reason", "recorded"))))
        except ValueError:
            gap_fails.append("battery-last-shutdown.json malformed")

    state_logs_dir = reader.relocate("/state/logs")
    panic_files = 0
    ramoops_files = 0
    if state_logs_dir.is_dir() and not state_logs_dir.is_symlink():
        try:
            for entry in sorted(state_logs_dir.iterdir(), key=lambda p: p.name):
                if "ramoops" in entry.name or "pstore" in entry.name:
                    ramoops_files += 1
                    txt, _, k = reader.read_regular("/state/logs/" + entry.name, max_bytes=131072)
                    if k == "ok" and txt and ("Kernel panic" in txt or "Internal error: Oops" in txt):
                        panic_files += 1
        except OSError:
            pass
    if panic_files:
        gap_fails.append("%d archived pstore log(s) contain Kernel panic/Oops" % panic_files)
    elif ramoops_files:
        gap_notes.append("pstore_archives=%d" % ramoops_files)

    if gap_fails:
        rep.say("FAIL", "unrecorded-boot-gap", "; ".join(gap_fails))
    else:
        suffix = " (%s)" % ", ".join(gap_notes) if gap_notes else ""
        rep.say(
            "INFO",
            "unrecorded-boot-gap",
            "no failed-attempt, deadman or panic gap detected%s; pure power loss requires compare-reboot" % suffix,
        )


def check_root_mode_domain(state, rep):
    reader = state["reader"]

    # 7. boot-root-selection
    rname = state["root_name"]
    att = state["boot_attempt"]
    if rname == "main" and att == 1:
        rep.say("PASS", "boot-root-selection", "root=main attempt=1")
    elif rname in ("golden", "legacy"):
        rep.say("FAIL", "boot-root-selection", "fallback root=%s (attempt=%s), expected main" % (rname, att))
    else:
        rep.say("FAIL", "boot-root-selection", "unexpected root=%s attempt=%s (expected main, 1)" % (rname, att))

    # 8. boot-commit-consistency
    if state["committed"]:
        if state["state_attempts"] == 0:
            rep.say("PASS", "boot-commit-consistency", "/run/flip-committed present and /state/attempts=0")
        else:
            rep.say(
                "FAIL",
                "boot-commit-consistency",
                "/run/flip-committed set but /state/attempts=%s (expected 0; /state unmounted at commit?)"
                % state["state_attempts"],
            )
    elif state["devmode"] and state["uptime_s"] is not None and state["uptime_s"] < 600:
        rep.say("INFO", "boot-commit-consistency", "devmode boot awaiting host flip-commit (/state/attempts=%s)" % state["state_attempts"])
    else:
        rep.say("FAIL", "boot-commit-consistency", "boot not committed (/run/flip-committed absent)")

    # 9. boot-mode-tag
    akind = state["atag_kind"]
    bmode = state["boot_mode"]
    bname = state["boot_mode_name"]
    reason = state["cmdline"]["bootreason"] or "unknown"
    if akind == "missing":
        rep.say("TODO", "boot-mode-tag", "/proc/device-tree/chosen/atag,boot not present (bootreason=%s)" % reason)
    elif akind == "malformed":
        rep.say("FAIL", "boot-mode-tag", "malformed atag,boot (%s)" % bname)
    elif bmode == 0:
        rep.say("PASS", "boot-mode-tag", "atag,boot mode=0 (normal), bootreason=%s" % reason)
    elif bmode in (8, 9):
        rep.say(
            "FAIL",
            "boot-mode-tag",
            "atag,boot mode=%d (%s) booted full Debian; bootloader omits modem firmware in charger mode"
            % (bmode, bname),
        )
    else:
        rep.say("INFO", "boot-mode-tag", "atag,boot mode=%d (%s), bootreason=%s" % (bmode, bname, reason))

    # 10. live-mounts-and-root-rw
    mounts = parse_mounts(reader.read_virtual("/proc/mounts"))
    mount_errors = []
    root_m = mounts.get("/")
    if not root_m or root_m[1] != "ext4" or "rw" not in root_m[2]:
        mount_errors.append("/ is %s (want ext4 rw)" % (root_m[1] + ":" + ",".join(sorted(root_m[2])) if root_m else "unmounted"))
    state_m = mounts.get("/state")
    if not state_m or state_m[1] != "ext4" or "rw" not in state_m[2] or "data=journal" not in state_m[2]:
        mount_errors.append("/state missing ext4 rw,data=journal")
    missing_cal = [
        pt for pt in CALIBRATION_MOUNTS
        if ("/mnt/vendor/" + pt) not in mounts or "rw" not in mounts["/mnt/vendor/" + pt][2]
    ]
    if missing_cal:
        mount_errors.append("calibration rw missing: %s" % ",".join(missing_cal))
    if mount_errors:
        rep.say("FAIL", "live-mounts-and-root-rw", "; ".join(mount_errors))
    else:
        rep.say("PASS", "live-mounts-and-root-rw", "/ (ext4 rw), /state (ext4 rw,data=journal) and 5 calibration mounts active")

    # 11. previous-fs-unmount
    ext4_sys = reader.relocate("/sys/fs/ext4")
    sysfs_checked = 0
    sysfs_errors = []
    if ext4_sys.is_dir() and not ext4_sys.is_symlink():
        try:
            for dev_dir in sorted(ext4_sys.iterdir(), key=lambda p: p.name):
                if dev_dir.is_symlink() or not dev_dir.is_dir():
                    continue
                err_cnt = parse_int_virtual(reader, "/sys/fs/ext4/%s/errors_count" % dev_dir.name)
                if err_cnt is not None:
                    sysfs_checked += 1
                    if err_cnt > 0:
                        sysfs_errors.append("%s errors_count=%d" % (dev_dir.name, err_cnt))
        except OSError:
            pass

    dmesg = state["dmesg"]
    ext4_mounts = 0
    ext4_recoveries = []
    ext4_dmesg_errs = []
    if dmesg:
        for line in dmesg.splitlines():
            if "EXT4-fs (" not in line:
                continue
            if "mounted filesystem" in line:
                ext4_mounts += 1
            if "recovery complete" in line or "orphan cleanup" in line:
                ext4_recoveries.append(clean_text(line)[-80:])
            if any(tok in line for tok in ("error", "corrupt", "remounting filesystem read-only")):
                ext4_dmesg_errs.append(clean_text(line)[-80:])

    if sysfs_errors or ext4_dmesg_errs:
        rep.say("FAIL", "previous-fs-unmount", "; ".join(sysfs_errors + ext4_dmesg_errs[:2]))
    elif ext4_recoveries:
        rep.say(
            "FAIL",
            "previous-fs-unmount",
            "EXT4 journal recovery ran on boot (unclean prior unmount/ro remount): %s" % ext4_recoveries[0],
        )
    elif ext4_mounts > 0:
        rep.say(
            "PASS",
            "previous-fs-unmount",
            "%d EXT4 mount(s) clean with no journal recovery or errors (sysfs_devs=%d)" % (ext4_mounts, sysfs_checked),
        )
    else:
        rep.say(
            "TODO",
            "previous-fs-unmount",
            "dmesg holds no EXT4 mount lines (sysfs_devs=%d, 0 errors): prior ro remount not proved" % sysfs_checked,
        )

    # 12. inittab-runlevel-policy
    inittab_txt, _, inittab_kind = reader.read_regular("/etc/inittab")
    if state["shutdown_marker"]:
        rep.say("FAIL", "inittab-runlevel-policy", "stale /run/flip-radio-shutdown marker present during runtime")
    elif inittab_kind != "ok" or not inittab_txt:
        rep.say("FAIL", "inittab-runlevel-policy", "/etc/inittab missing or not regular")
    else:
        active = [ln.strip() for ln in inittab_txt.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        has_default2 = any(ln.startswith("id:2:initdefault:") for ln in active)
        has_session = any(ln.startswith("FT:2345:respawn:/usr/local/bin/flip-session") for ln in active)
        has_rc0 = any(ln.startswith("l0:0:wait:/etc/init.d/rc 0") for ln in active)
        has_rc6 = any(ln.startswith("l6:6:wait:/etc/init.d/rc 6") for ln in active)
        if not (has_default2 and has_session and has_rc0 and has_rc6):
            rep.say(
                "FAIL",
                "inittab-runlevel-policy",
                "inittab missing expected entries (default2=%s session=%s rc0=%s rc6=%s)"
                % (has_default2, has_session, has_rc0, has_rc6),
            )
        else:
            rep.say("PASS", "inittab-runlevel-policy", "initdefault=2, rc0/rc6 wait hooks and flip-session configured; no shutdown marker")


def check_suspend_domain(state, rep):
    # 13. suspend-kernel-interfaces
    pstates = state["power_states"]
    stats = state["suspend_stats"]
    missing = []
    if pstates is None or "mem" not in pstates:
        missing.append("/sys/power/state(mem)")
    if not state["wakelock_readable"]:
        missing.append("/sys/power/wake_lock")
    if not state["wake_unlock_present"]:
        missing.append("/sys/power/wake_unlock")
    if state["wakeup_count_state"] in ("missing", "invalid"):
        missing.append("/sys/power/wakeup_count(%s)" % state["wakeup_count_state"])
    if stats["success"] is None or stats["fail"] is None:
        missing.append("/sys/power/suspend_stats")
    if missing:
        rep.say("FAIL", "suspend-kernel-interfaces", "missing/invalid kernel PM interface(s): %s" % ", ".join(missing))
    else:
        notes = [
            "autosleep=%s" % ("present" if state["autosleep_present"] else "absent(stock)"),
            "debugfs_wakeup_sources=%s" % ("present" if state["debugfs_ws_present"] else "absent(CONFIG_DEBUG_FS=n)"),
        ]
        rep.say("PASS", "suspend-kernel-interfaces", "mem state, wakelocks, wakeup_count and suspend_stats ready (%s)" % ", ".join(notes))

    # 14. suspend-daemon-and-gate
    suspendd_up = "flip-suspendd" in state["procs"]["by_comm"]
    if not suspendd_up:
        rep.say("FAIL", "suspend-daemon-and-gate", "flip-suspendd is not running")
    elif state["nosuspend"]:
        rep.say("INFO", "suspend-daemon-and-gate", "flip-suspendd running, inhibited by /run/flip-nosuspend")
    elif not state["autosuspend"]:
        rep.say("INFO", "suspend-daemon-and-gate", "flip-suspendd running; /etc/flip/autosuspend opt-in absent")
    else:
        rep.say("PASS", "suspend-daemon-and-gate", "flip-suspendd running with /etc/flip/autosuspend enabled")

    # 15. suspend-blockers
    screen_lit = (state["display"] == "1") or (state["backlight"] is not None and state["backlight"] > 0)
    usb_attached = any(
        v == 1 for v in (state["usb_online"], state["charger_online"], state["ac_online"])
    ) or state["udc_state"] == "configured"
    wlocks = state["wakelocks"]
    wc_desc = (
        str(state["wakeup_count"])
        if state["wakeup_count_state"] == "ok"
        else state["wakeup_count_state"]
    )
    if state["autosuspend"] and not state["nosuspend"] and not screen_lit and not usb_attached:
        if wlocks:
            rep.say(
                "FAIL",
                "suspend-blockers",
                "dark and unplugged with autosuspend, but userspace wakelock(s) held: %s (wakeup_count=%s)"
                % (",".join(wlocks), wc_desc),
            )
        else:
            dev_warn = " (devmode deadman active: >45m unplugged will reboot)" if state["devmode"] else ""
            rep.say("PASS", "suspend-blockers", "no userspace/USB/screen suspend blockers active (wakeup_count=%s)%s" % (wc_desc, dev_warn))
    else:
        blockers = []
        if screen_lit:
            blockers.append("screen_on")
        if usb_attached:
            blockers.append("usb_or_charger")
        if wlocks:
            blockers.append("wakelocks=%s" % ",".join(wlocks))
        if state["devmode"]:
            blockers.append("devmode_deadman")
        blockers.append("wakeup_count=%s" % wc_desc)
        rep.say("INFO", "suspend-blockers", "active standby conditions: %s" % "; ".join(blockers))

    # 16. suspend-residency
    succ = stats["success"]
    fail = stats["fail"]
    susp_s = state["suspended_s"]
    if succ is None or fail is None:
        rep.say("TODO", "suspend-residency", "suspend_stats not readable")
    elif fail > 0:
        detail = " ".join(
            "%s=%s" % (k, stats[k])
            for k in ("last_failed_step", "last_failed_dev", "last_failed_errno")
            if stats[k]
        )
        rep.say("FAIL", "suspend-residency", "suspend_stats/fail=%d (success=%d)%s" % (fail, succ, " " + detail if detail else ""))
    elif succ > 0:
        if susp_s is not None and susp_s > 0.05:
            rep.say("PASS", "suspend-residency", "success=%d fail=0 suspended_residency=%.2fs" % (succ, susp_s))
        else:
            rep.say("INFO", "suspend-residency", "success=%d fail=0 suspended_residency=%s" % (succ, "%.2fs" % susp_s if susp_s is not None else "unknown"))
    else:
        rep.say("TODO", "suspend-residency", "0 system suspends attempted this boot; use compare-suspend after unplugged test")


def check_early_startup_domain(state, rep):
    reader = state["reader"]

    # 17. startup-initramfs-log
    run_log, _, run_kind = reader.read_regular("/run/initramfs.log")
    saved_log, _, saved_kind = reader.read_regular("/state/logs/last-initramfs.log")
    if run_kind != "ok" or not run_log:
        rep.say("FAIL", "startup-initramfs-log", "/run/initramfs.log missing or unreadable")
    elif "RESCUE:" in run_log or "no state partition" in run_log:
        rep.say("FAIL", "startup-initramfs-log", "initramfs reported rescue or missing state partition")
    elif not all(tok in run_log for tok in ("state partition", "logs archived", "boot attempt", "root: main")):
        rep.say("FAIL", "startup-initramfs-log", "/run/initramfs.log missing expected early-boot milestones for main root")
    elif saved_kind != "ok" or saved_log != run_log:
        rep.say("FAIL", "startup-initramfs-log", "/state/logs/last-initramfs.log missing or out of sync with /run/initramfs.log")
    else:
        rep.say("PASS", "startup-initramfs-log", "initramfs mounted /state, archived pstore, selected main root and persisted log")

    # 18. startup-state-log-retention
    slogs = reader.relocate("/state/logs")
    if not slogs.is_dir() or slogs.is_symlink():
        rep.say("FAIL", "startup-state-log-retention", "/state/logs missing or symlink")
    else:
        try:
            count = sum(1 for _ in slogs.iterdir())
        except OSError:
            count = -1
        if count < 0:
            rep.say("FAIL", "startup-state-log-retention", "cannot list /state/logs")
        elif count >= STATE_LOGS_WARN_THRESHOLD:
            rep.say(
                "INFO",
                "startup-state-log-retention",
                "%d files in /state/logs (initramfs deletes entries beyond %d by mtime, risking older logs)"
                % (count, STATE_LOGS_TRIM_LIMIT),
            )
        else:
            rep.say("PASS", "startup-state-log-retention", "%d files in /state/logs (below %d-file initramfs trim ceiling)" % (count, STATE_LOGS_TRIM_LIMIT))

    # 19. startup-handoff-clean
    by_comm = state["procs"]["by_comm"]
    bootanim_running = "flip-bootanim" in by_comm
    wd2_running = bool(state["procs"]["watchdog2_pids"])
    ui_ready_st, ui_ready_kind = reader.lstat_confined("/run/flip-ui-ready")
    ui_ready = ui_ready_kind == "ok" and ui_ready_st is not None
    userdata_link = reader.relocate("/dev/block/by-name/userdata")
    by_name_ok = reader.parents_are_real_dirs("/dev/block/by-name/userdata") and os.path.lexists(userdata_link)
    swaps_txt = reader.read_virtual("/proc/swaps") or ""
    zram_ok = "zram0" in swaps_txt
    mdev_ok = "busybox" in by_comm or "mdev" in by_comm

    frame_txt, _, frame_kind = reader.read_regular("/run/flip-ui/home-first-frame", max_bytes=80)
    home_pid = None
    home_ms = None
    if frame_kind == "ok" and frame_txt:
        fparts = frame_txt.split()
        if len(fparts) == 2 and fparts[0].isdecimal() and fparts[1].isdecimal():
            home_pid = int(fparts[0])
            home_ms = int(fparts[1])

    handoff_errs = []
    if bootanim_running:
        handoff_errs.append("flip-bootanim still running")
    if wd2_running and (state["committed"] or "flip-deadman" in by_comm):
        handoff_errs.append("ramdisk watchdog-2 still running after commit/deadman")
    if not ui_ready:
        handoff_errs.append("/run/flip-ui-ready missing")
    if not by_name_ok:
        handoff_errs.append("/dev/block/by-name/userdata missing")
    if not mdev_ok:
        handoff_errs.append("mdev hotplug daemon not running")
    if not zram_ok:
        handoff_errs.append("zram0 swap inactive")

    if handoff_errs:
        rep.say("FAIL", "startup-handoff-clean", "; ".join(handoff_errs))
    elif home_ms is None:
        if state["uptime_s"] is not None and state["uptime_s"] * 1000 < HOME_MS_BUDGET:
            rep.say("TODO", "startup-handoff-clean", "Home first frame not recorded yet (uptime %.1fs < 25s)" % state["uptime_s"])
        else:
            rep.say("FAIL", "startup-handoff-clean", "/run/flip-ui/home-first-frame missing or malformed")
    elif home_ms > HOME_MS_BUDGET:
        rep.say("FAIL", "startup-handoff-clean", "Home first frame %d ms exceeds %d ms budget" % (home_ms, HOME_MS_BUDGET))
    elif state["uptime_s"] is not None and home_ms > int(state["uptime_s"] * 1000) + 1000:
        rep.say("FAIL", "startup-handoff-clean", "Home first frame %d ms exceeds current uptime" % home_ms)
    else:
        ui_note = "" if home_pid in by_comm.get("flip-ui", []) else " (initial flip-ui PID exited)"
        rep.say("PASS", "startup-handoff-clean", "bootanim/watchdog-2 stopped, mdev+zram0 up, Home at %d ms%s" % (home_ms, ui_note))

    # 20. startup-cpu-boot-votes
    gov = (reader.read_virtual("/sys/devices/system/cpu/cpufreq/policy0/scaling_governor", max_bytes=64) or "").strip()
    hw_min = parse_int_virtual(reader, "/sys/devices/system/cpu/cpufreq/policy0/cpuinfo_min_freq")
    sc_min = parse_int_virtual(reader, "/sys/devices/system/cpu/cpufreq/policy0/scaling_min_freq")
    if not gov or hw_min is None or sc_min is None:
        rep.say("TODO", "startup-cpu-boot-votes", "cpufreq policy0 sysfs not readable")
    elif gov != "schedutil":
        rep.say("FAIL", "startup-cpu-boot-votes", "scaling_governor=%s, expected schedutil" % gov)
    elif sc_min <= hw_min:
        rep.say("PASS", "startup-cpu-boot-votes", "governor=schedutil, scaling_min_freq=%d kHz matches hardware min" % sc_min)
    else:
        usb_attached = any(v == 1 for v in (state["usb_online"], state["charger_online"])) or state["udc_state"] == "configured"
        if usb_attached:
            rep.say(
                "INFO",
                "startup-cpu-boot-votes",
                "scaling_min_freq=%d kHz > %d kHz while USB active (transient 5s CPU_KIR_USB boost)"
                % (sc_min, hw_min),
            )
        else:
            rep.say(
                "FAIL",
                "startup-cpu-boot-votes",
                "unplugged scaling_min_freq=%d kHz pinned above %d kHz hardware floor" % (sc_min, hw_min),
            )

    # 21. startup-early-props
    persist_txt, _, persist_kind = reader.read_regular("/var/lib/flip/persist/props", max_bytes=4096)
    has_persist = persist_kind == "ok" and bool(persist_txt and persist_txt.strip())
    pack_txt, _, pack_kind = reader.read_regular("/etc/flip/carrier-pack.props", max_bytes=4096)
    has_pack = pack_kind == "ok" and bool(
        pack_txt and any(ln.strip() and not ln.strip().startswith("#") for ln in pack_txt.splitlines())
    )
    ordered = state["props_ordered"]
    if not ordered:
        rep.say("FAIL", "startup-early-props", "/run/android-props missing or empty")
    else:
        idx_persist = next((i for i, kv in enumerate(ordered) if kv == ("flip.persist.loaded", "1")), None)
        idx_pack = next((i for i, kv in enumerate(ordered) if kv == ("flip.carrier.pack.loaded", "1")), None)
        idx_nvram = next((i for i, kv in enumerate(ordered) if kv[0] == "vendor.service.nvram_init"), None)
        errs = []
        if has_persist and idx_persist is None:
            errs.append("flip.persist.loaded=1 missing despite saved persist/props")
        if has_pack and idx_pack is None:
            errs.append("flip.carrier.pack.loaded=1 missing despite carrier-pack.props")
        if idx_persist is not None and idx_pack is not None and idx_persist > idx_pack:
            errs.append("carrier-pack loaded before persist/props (wrong priority order)")
        if idx_nvram is not None:
            if idx_persist is not None and idx_persist > idx_nvram:
                errs.append("persist/props loaded after nvram_init")
            if idx_pack is not None and idx_pack > idx_nvram:
                errs.append("carrier-pack loaded after nvram_init")
        if errs:
            rep.say("FAIL", "startup-early-props", "; ".join(errs))
        else:
            rep.say(
                "PASS",
                "startup-early-props",
                "early property order valid (persist=%s, pack=%s, nvram=%s; LTE+IMS cold-boot latency not recorded on device)"
                % (idx_persist is not None, idx_pack is not None, state["props_last"].get("vendor.service.nvram_init", "unset")),
            )


def build_snapshot(state):
    prov = state["provenance"]
    return {
        "schema": "flip-power-lifecycle-v1",
        "boot_id": state["boot_id"],
        "uptime_s": state["uptime_s"],
        "boottime_s": state["boottime_s"],
        "monotonic_s": state["monotonic_s"],
        "suspended_s": state["suspended_s"],
        "root": {
            "name": state["root_name"],
            "attempt": state["boot_attempt"],
            "committed": state["committed"],
            "state_attempts": state["state_attempts"],
            "boot_mode": state["boot_mode"],
            "boot_mode_name": state["boot_mode_name"],
            "bootreason": state["cmdline"]["bootreason"],
        },
        "suspend": {
            "autosuspend": state["autosuspend"],
            "nosuspend": state["nosuspend"],
            "suspendd_running": "flip-suspendd" in state["procs"]["by_comm"],
            "wakelocks": state["wakelocks"],
            "wakeup_count_state": state["wakeup_count_state"],
            "wakeup_count": state["wakeup_count"],
            "stats": state["suspend_stats"],
            "device_wakeups": state["device_wakeups"],
            "spm_wake_reasons": state["spm_wake_reasons"],
        },
        "ui_and_power": {
            "display": state["display"],
            "charge": state["charge"],
            "backlight": state["backlight"],
            "usb_online": state["usb_online"],
            "charger_online": state["charger_online"],
            "battery_capacity": state["battery_capacity"],
            "battery_status": state["battery_status"],
            "devmode": state["devmode"],
            "flip_ui_pid": state["procs"]["flip_ui_pid"],
            "flip_ui_voluntary_ctxt_switches": state["procs"]["flip_ui_voluntary_ctxt_switches"],
            "flip_ui_nonvoluntary_ctxt_switches": state["procs"]["flip_ui_nonvoluntary_ctxt_switches"],
        },
        "radio": {
            "rild_pid": state["rild_pid"],
            "mux_pid": state["mux_pid"],
            "fsd_pid": state["fsd_pid"],
            "shim_pid": state["shim_pid"],
            "md1_boot": state["md1_boot"],
            "recovery": state["props_last"].get("flip.radio.recovery", ""),
            "restore": state["restore"],
            "shutdown_marker": state["shutdown_marker"],
        },
        "provenance": {
            "journal_mode": ("0%o" % prov["log_mode"]) if prov["log_mode"] is not None else None,
            "fragments": prov["fragments"],
            "records": [
                {
                    "time": r["time"],
                    "uptime": r["uptime"],
                    "boot": r["boot"],
                    "action": r["action"],
                    "runlevel": r["runlevel"],
                    "caller": r["caller"],
                    "chain_head": r["chain_head"],
                    "chain_tail": r["chain_tail"],
                }
                for r in prov["records"]
            ],
            "radio_shutdown_log": prov["radio_shutdown_log"],
        },
    }


def load_snapshot_file(path_str):
    p = Path(path_str)
    if p.is_symlink() or not p.is_file():
        raise BrokenEnvironment("snapshot %s is not a regular file" % path_str)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BrokenEnvironment("cannot parse snapshot %s: %s" % (path_str, exc))
    if not isinstance(data, dict) or data.get("schema") != "flip-power-lifecycle-v1":
        raise BrokenEnvironment("snapshot %s has unsupported schema" % path_str)
    return data


def cmd_compare_suspend(before, after):
    rep = Reporter()

    # 1. same-boot
    b_id = before.get("boot_id") or ""
    a_id = after.get("boot_id") or ""
    b_up = before.get("uptime_s")
    a_up = after.get("uptime_s")
    if not b_id or b_id != a_id:
        rep.say("FAIL", "same-boot", "boot_id changed across standby window (%s -> %s)" % (b_id or "none", a_id or "none"))
    elif b_up is None or a_up is None or a_up <= b_up:
        rep.say("FAIL", "same-boot", "uptime did not advance (%s -> %s)" % (b_up, a_up))
    else:
        rep.say("PASS", "same-boot", "same boot_id, elapsed %.2fs" % (a_up - b_up))

    # 2. suspend-entered & 3. suspend-no-failures
    b_stats = (before.get("suspend") or {}).get("stats") or {}
    a_stats = (after.get("suspend") or {}).get("stats") or {}
    b_succ, a_succ = b_stats.get("success"), a_stats.get("success")
    b_fail, a_fail = b_stats.get("fail"), a_stats.get("fail")
    if b_succ is None or a_succ is None:
        rep.say("FAIL", "suspend-entered", "suspend_stats/success missing in snapshot")
    elif a_succ < b_succ:
        rep.say("FAIL", "suspend-entered", "suspend_stats/success went backwards (%d -> %d)" % (b_succ, a_succ))
    elif a_succ == b_succ:
        rep.say("FAIL", "suspend-entered", "0 successful system suspends during window (stayed at %d)" % a_succ)
    else:
        rep.say("PASS", "suspend-entered", "%d system suspend/resume cycle(s) completed (%d -> %d)" % (a_succ - b_succ, b_succ, a_succ))

    if b_fail is None or a_fail is None:
        rep.say("FAIL", "suspend-no-failures", "suspend_stats/fail missing in snapshot")
    elif a_fail != b_fail:
        detail = " ".join(
            "%s=%s" % (k, a_stats.get(k))
            for k in ("last_failed_step", "last_failed_dev", "last_failed_errno")
            if a_stats.get(k)
        )
        rep.say("FAIL", "suspend-no-failures", "suspend_stats/fail changed (%d -> %d)%s" % (b_fail, a_fail, " " + detail if detail else ""))
    else:
        rep.say("PASS", "suspend-no-failures", "0 failed suspend attempts (%d -> %d)" % (b_fail, a_fail))

    # 4. suspend-clock-residency
    b_bt, a_bt = before.get("boottime_s"), after.get("boottime_s")
    b_mo, a_mo = before.get("monotonic_s"), after.get("monotonic_s")
    if None in (b_bt, a_bt, b_mo, a_mo):
        rep.say("TODO", "suspend-clock-residency", "CLOCK_BOOTTIME/CLOCK_MONOTONIC absent in snapshot")
    else:
        total_dt = a_bt - b_bt
        awake_dt = a_mo - b_mo
        susp_dt = total_dt - awake_dt
        if total_dt <= 0 or awake_dt < 0 or susp_dt < -0.5:
            rep.say("FAIL", "suspend-clock-residency", "invalid clock delta (boottime=%.2fs monotonic=%.2fs)" % (total_dt, awake_dt))
        elif susp_dt < 0.1:
            rep.say("FAIL", "suspend-clock-residency", "CLOCK_MONOTONIC froze for %.3fs (<0.1s): SoC did not stay in deep suspend" % max(0.0, susp_dt))
        else:
            pct = (100.0 * susp_dt / total_dt) if total_dt > 0 else 0.0
            rep.say("PASS", "suspend-clock-residency", "%.2fs deep suspend out of %.2fs window (%.1f%% residency)" % (susp_dt, total_dt, pct))

    # 5. resume-clean-radio
    b_rad = before.get("radio") or {}
    a_rad = after.get("radio") or {}
    if a_rad.get("shutdown_marker"):
        rep.say("FAIL", "resume-clean-radio", "/run/flip-radio-shutdown marker set after resume")
    elif b_rad.get("rild_pid") is not None:
        if a_rad.get("rild_pid") != b_rad.get("rild_pid"):
            rep.say("FAIL", "resume-clean-radio", "flip-rild PID changed across suspend/resume (%s -> %s)" % (b_rad.get("rild_pid"), a_rad.get("rild_pid")))
        elif a_rad.get("md1_boot") != "md1:4":
            rep.say("FAIL", "resume-clean-radio", "modem not ready after resume (md1_boot=%s)" % a_rad.get("md1_boot"))
        elif a_rad.get("recovery") != b_rad.get("recovery"):
            rep.say("FAIL", "resume-clean-radio", "flip.radio.recovery changed across suspend (%s -> %s)" % (b_rad.get("recovery"), a_rad.get("recovery")))
        else:
            rep.say("PASS", "resume-clean-radio", "flip-rild PID %d, md1:4 and recovery state preserved across resume" % a_rad["rild_pid"])
    else:
        rep.say("INFO", "resume-clean-radio", "flip-rild was not running before suspend")

    # 6. resume-ui-and-wake-attribution
    b_ui = before.get("ui_and_power") or {}
    a_ui = after.get("ui_and_power") or {}
    if b_ui.get("flip_ui_pid") is not None and a_ui.get("flip_ui_pid") != b_ui.get("flip_ui_pid"):
        rep.say("FAIL", "resume-ui-and-wake-sources", "flip-ui PID changed across suspend (%s -> %s)" % (b_ui.get("flip_ui_pid"), a_ui.get("flip_ui_pid")))
    else:
        b_v = b_ui.get("flip_ui_voluntary_ctxt_switches")
        a_v = a_ui.get("flip_ui_voluntary_ctxt_switches")
        ui_delta = ("flip-ui_csw=+%d" % (a_v - b_v)) if (b_v is not None and a_v is not None and a_v >= b_v) else "flip-ui_csw=n/a"

        b_dev = (before.get("suspend") or {}).get("device_wakeups") or {}
        a_dev = (after.get("suspend") or {}).get("device_wakeups") or {}
        dev_deltas = []
        for name, a_entry in sorted(a_dev.items()):
            d = a_entry.get("wakeup_count", 0) - (b_dev.get(name) or {}).get("wakeup_count", 0)
            if d > 0:
                dev_deltas.append("%s+%d" % (name, d))

        b_spm = (before.get("suspend") or {}).get("spm_wake_reasons") or {}
        a_spm = (after.get("suspend") or {}).get("spm_wake_reasons") or {}
        spm_deltas = []
        for reason, cnt in sorted(a_spm.items()):
            d = cnt - b_spm.get(reason, 0)
            if d > 0:
                spm_deltas.append("%s+%d" % (reason, d))

        parts = [ui_delta]
        if dev_deltas:
            parts.append("devices=%s" % ",".join(dev_deltas[:5]))
        if spm_deltas:
            parts.append("spm=%s" % ",".join(spm_deltas[:5]))
        rep.say("PASS", "resume-ui-and-wake-sources", "flip-ui intact (%s)" % "; ".join(parts))

    return rep.emit()


def cmd_compare_reboot(before, after, expect_runlevel):
    rep = Reporter()
    b_id = before.get("boot_id") or ""
    a_id = after.get("boot_id") or ""

    # 1. new-boot
    if not b_id or not a_id or b_id == a_id:
        rep.say("FAIL", "new-boot", "boot_id did not advance (%s -> %s)" % (b_id or "none", a_id or "none"))
    else:
        rep.say("PASS", "new-boot", "transitioned to new boot_id")

    # 2. exact-prior-boot-provenance
    records = [
        r for r in ((after.get("provenance") or {}).get("records") or [])
        if r.get("boot") == b_id
    ]
    req, stop, _, _ = evaluate_prior_boot_records(records)
    if not b_id or not records:
        rep.say("FAIL", "exact-prior-boot-provenance", "no provenance record found for prior boot_id (unclean reset or lost write)")
    elif not req or not stop:
        rep.say(
            "FAIL",
            "exact-prior-boot-provenance",
            "incomplete provenance for prior boot_id (request=%s, stop=%s)"
            % (req["action"] if req else "missing", stop["runlevel"] if stop else "missing"),
        )
    elif expect_runlevel and stop["runlevel"] != expect_runlevel:
        rep.say(
            "FAIL",
            "exact-prior-boot-provenance",
            "stop runlevel=%s, expected %s" % (stop["runlevel"], expect_runlevel),
        )
    else:
        allowed = ACTION_EXPECTED_RUNLEVELS.get(req["action"])
        if allowed is not None and stop["runlevel"] not in allowed:
            rep.say("FAIL", "exact-prior-boot-provenance", "action=%s mismatches stop runlevel=%s" % (req["action"], stop["runlevel"]))
        elif stop.get("chain_head") not in ("flip-radio-shut", "?"):
            rep.say("FAIL", "exact-prior-boot-provenance", "unexpected stop caller %s" % stop.get("chain_head"))
        else:
            rep.say(
                "PASS",
                "exact-prior-boot-provenance",
                "prior boot recorded action=%s by %s and stop runlevel=%s"
                % (req["action"], req["caller"], stop["runlevel"]),
            )

    # 3. stop-before-services
    rlog = (after.get("provenance") or {}).get("radio_shutdown_log") or {}
    res = rlog.get("results")
    if not rlog.get("present") or not rlog.get("provenance_ready"):
        rep.say("FAIL", "stop-before-services", "flip-radio-shutdown.log missing or lacks 'shutdown provenance ready'")
    elif rlog.get("already_stopped") and before.get("radio", {}).get("rild_pid") is None:
        rep.say("PASS", "stop-before-services", "provenance ready; radio was intentionally off before shutdown")
    elif not rlog.get("complete") or not rlog.get("sequence_complete") or not res or res[1:] != [0, 0]:
        rep.say("FAIL", "stop-before-services", "modem stop before service teardown incomplete (results=%s)" % res)
    else:
        ims_note = "IMS dereg confirmed" if res[0] == 0 else "IMS dereg=%d fallback" % res[0]
        rep.say("PASS", "stop-before-services", "modem powered down cleanly before services stopped (dereg=%d radio=0 modem=0, %s)" % (res[0], ims_note))

    # 4. next-boot-root-and-mode
    aroot = after.get("root") or {}
    arad = after.get("radio") or {}
    errs = []
    if aroot.get("name") != "main":
        errs.append("root=%s (want main)" % aroot.get("name"))
    if aroot.get("attempt") != 1:
        errs.append("attempt=%s (want 1)" % aroot.get("attempt"))
    if aroot.get("boot_mode") not in (0, None):
        errs.append("boot_mode=%s (%s)" % (aroot.get("boot_mode"), aroot.get("boot_mode_name")))
    if arad.get("shutdown_marker"):
        errs.append("stale /run/flip-radio-shutdown present")
    if errs:
        rep.say("FAIL", "next-boot-root-and-mode", "; ".join(errs))
    else:
        rep.say("PASS", "next-boot-root-and-mode", "root=main attempt=1 boot_mode=%s" % (aroot.get("boot_mode") if aroot.get("boot_mode") is not None else "unknown"))

    return rep.emit()


def build_parser():
    parser = argparse.ArgumentParser(prog="sample-lifecycle.sh", add_help=True)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("check")
    sub.add_parser("snapshot")
    p_susp = sub.add_parser("compare-suspend")
    p_susp.add_argument("before")
    p_susp.add_argument("after")
    p_reb = sub.add_parser("compare-reboot")
    p_reb.add_argument("before")
    p_reb.add_argument("after")
    p_reb.add_argument("--expect-runlevel", choices=("0", "6"), default=None)
    return parser


def main(argv):
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2

    cmd = args.command or "check"
    try:
        if cmd in ("check", "snapshot"):
            reader = RootReader(os.environ.get("FLIP_ROOT", ""))
            state = collect_state(reader)
            if cmd == "snapshot":
                print(json.dumps(build_snapshot(state), indent=2, sort_keys=True))
                return 0
            rep = Reporter()
            check_shutdown_domain(state, rep)
            check_root_mode_domain(state, rep)
            check_suspend_domain(state, rep)
            check_early_startup_domain(state, rep)
            return rep.emit()
        if cmd == "compare-suspend":
            before = load_snapshot_file(args.before)
            after = load_snapshot_file(args.after)
            return cmd_compare_suspend(before, after)
        if cmd == "compare-reboot":
            before = load_snapshot_file(args.before)
            after = load_snapshot_file(args.after)
            return cmd_compare_reboot(before, after, args.expect_runlevel)
    except BrokenEnvironment as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
