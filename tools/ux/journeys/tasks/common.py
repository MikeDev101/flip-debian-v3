"""Shared bench and state-dump helpers for host task journeys (sandboxed, mocked)."""
from collections import namedtuple
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
JOURNEYS_DIR = Path(__file__).resolve().parents[1]
if str(JOURNEYS_DIR) not in sys.path:
    sys.path.insert(0, str(JOURNEYS_DIR))
import harness

CONTENT_TOP = 40         # shell.c STATUS_H (18) + TITLE_H (22)
CONTENT_BOTTOM = 290     # shell.c SCR_H (320) - SOFT_H (30)
PROBE = "0=0:0"          # no-op release so the final step is dumped right after its wait, before toasts expire
KEYS = harness.KEYS
# backlight: levels of a mainline kernel's backlight for the run; the level it was left at ends the job log
Journey = namedtuple("Journey", ("app", "name", "steps", "verify", "expected_fail", "backlight"), defaults=(None, 0))


class Bench(harness.Bench):
    """Subclass of harness.Bench that also returns FLIPUI_JOB_LOG lines and mounts /etc/flip."""

    def journey(self, keys, backlight=0):
        work = self.base / ("run%d" % next(self.serial))
        shutil.copytree(self.fixtures, work, symlinks=True, copy_function=harness.share_or_copy)
        seconds = math.ceil(1 + harness.duration_ms(keys) / 1000 + 2.5)
        values = {
            "FLIPUI_FAKEFB": work / "fb0", "FLIPUI_FAKEFB1": work / "fb1",
            "FLIPUI_MOCK": work / "mock", "FLIP_CONTACTS": work / "contacts",
            "FLIP_FILE_ROOT": work / "files", "FLIP_FILE_MOUNTS": work / "mounts",
            "FLIPUI_EVENTS": work / "events", "FLIP_T9_DICT": self.dictionary / "t9-en.tsv",
            "FLIPUI_JOB_LOG": work / "jobs.log", "FLIPUI_STATE_DUMP": work / "state.jsonl",
            "FLIPUI_KEYSCRIPT": keys, "FLIPUI_EXIT_AFTER": seconds,
        }
        light = work / "backlight"
        if backlight:
            light.mkdir()
            (light / "max_brightness").write_text("%d\n" % backlight)
            (light / "brightness").write_text("")
            values["FLIPUI_BACKLIGHT"] = light
        command = harness.SANDBOX + ["--dir", "/etc/flip", "--bind", str(work), str(work),
                                     "--ro-bind", str(self.dictionary), str(self.dictionary)]
        for name, value in values.items():
            command += ["--setenv", name, str(value)]
        try:
            with harness.host_slot():
                done = subprocess.run(command + ["qemu-arm", str(work / "flip-ui")],
                                      capture_output=True, timeout=seconds + 25)
            status = "ok" if done.returncode == 0 else "exit %d" % done.returncode
        except subprocess.TimeoutExpired:
            status = "stopped responding"
        states, jobs = [], []
        try:
            states = [json.loads(line) for line in (work / "state.jsonl").read_text().splitlines()]
        except (OSError, ValueError):
            pass
        try:
            jobs = (work / "jobs.log").read_text().splitlines()
        except OSError:
            pass
        if backlight:
            jobs.append("backlight " + (light / "brightness").read_text())
        if status == "exit 10":
            status = "ok" if states and states[-1].get("reason") == "terminal" else "unverified: exit 10 without the terminal marker"
        elif status.startswith("exit"):
            status = "crash (status %s)" % status.split()[1]
        shutil.rmtree(work, ignore_errors=True)
        return status, states, jobs


def run_journey(binary, steps, bench=None, backlight=0):
    own = bench or Bench(binary)
    keys = ",".join(list(steps) + [PROBE]) if isinstance(steps, (list, tuple)) else steps
    return own.journey(keys, backlight)


def tap(name, wait=400):
    code = KEYS[name]
    return "%d=1:60,%d=0:%d" % (code, code, wait)


def hold(name, ms, wait=400):
    code = KEYS[name]
    return "%d=1:%d,%d=0:%d" % (code, ms, code, wait)


def taps(*names, wait=400):
    return [tap(name, wait=wait) for name in names]


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def settled(states, step_count):
    """State at Home before step 0, then the settled state after each two-event gesture."""
    check(len(states) == 2 * step_count + 2, "expected %d state dumps, got %d" % (2 * step_count + 2, len(states)))
    return [states[0]] + [states[2 * index] for index in range(1, step_count + 1)]


def title(state):
    page = state.get("page", {})
    return "Home" if page.get("home") else page.get("title", "")


def softkeys(state):
    by_role = {item["role"]: item.get("text", "") for item in state["items"]
               if item.get("role") in ("soft-left", "soft-middle", "soft-right") and item["kind"] == "text"}
    return (by_role.get("soft-left", ""), by_role.get("soft-middle", ""), by_role.get("soft-right", ""))


def toast(state):
    if not state.get("toast"):
        return ""
    return next((item.get("text", "") for item in state["items"] if item.get("role") == "toast"), "")


def content_items(state, kind=None):
    return [item for item in state["items"]
            if item.get("cut") != "all" and not item.get("role")
            and CONTENT_TOP <= item["box"][1] < CONTENT_BOTTOM
            and (kind is None or item["kind"] == kind)]


def texts(state, focused=None):
    out = []
    for item in content_items(state, "text"):
        value = item.get("text", "")
        if value and "\ue000" <= value[0] <= "\uf8ff":
            continue
        if focused is None or bool(item.get("focused")) == focused:
            out.append(value)
    return out


def fields(state):
    return [item.get("text", "") for item in content_items(state, "field")]


def choices(state):
    keys = ("selected", "options", "open", "text")
    return [{key: item[key] for key in keys if key in item} for item in content_items(state, "choice")]


def switches(state):
    return [item.get("on") for item in content_items(state, "switch")]


def sliders(state):
    return [{"value": item.get("value"), "range": item.get("range")} for item in content_items(state, "slider")]


def info_rows(state):
    by_y = {}
    for item in content_items(state, "text"):
        by_y.setdefault(item["box"][1], []).append((item["box"][0], item.get("text", "")))
    rows = []
    for _, entries in sorted(by_y.items()):
        entries.sort()
        if len(entries) == 2:
            rows.append((entries[0][1], entries[1][1]))
    return rows
