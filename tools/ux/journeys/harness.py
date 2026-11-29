#!/usr/bin/env python3
"""Use every screen the way a person can, on the host, and report what breaks.

    python3 -I tools/ux/journeys/harness.py [--screen NAME ...] [--checks keys,edges,home,mash] [--jobs N]
                                            [--binary build/gui/flip-ui] [--report FILE] [--seeds N]

The built interface runs under qemu-arm with the synthetic preview fixtures and mocked commands, each run in
its own unprivileged sandbox (bwrap: private /etc, /run, /var, no network) on its own copy of the fixtures, so
a run can change settings or delete files without touching the host or the next run. Nothing is built here
and the phone is not involved.

Screens are the plain routes of tools/ui-previews-all.sh (name + keys from Home). For every screen:

  keys   each of the 27 keys pressed once                -> the interface must not crash or stop responding
  edges  hold Down to the end, then Down once more        -> the picture must not change (a list stops at its end)
         hold Up to the start, then Up once more          -> the picture must not change
         hold Down, then hold Up                          -> the same picture as holding Up alone
  home   End                                              -> the Home screen
  mash   random presses, holds and lid closes (seeded)    -> must not crash or stop responding

A picture is the main display between the title bar and the softkeys. What this cannot see: sound, the far
end of a call, timing on the real keypad, anything the mocks do not model. Exit status: 0 nothing failed,
1 something failed, 2 could not run."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
KEYS = {"1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9, "9": 10, "0": 11, "star": 522, "pound": 523,
        "up": 103, "down": 108, "left": 105, "right": 106, "ok": 28, "soft-left": 139, "soft-right": 48, "back": 158,
        "call": 231, "end": 116, "messages": 30, "contacts": 138, "camera": 212, "volume-up": 115, "volume-down": 114}
LID = 252
END = "116=1:60,116=0:300"
SANDBOX = ["bwrap", "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--symlink", "usr/bin", "/bin",
           "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/run", "--tmpfs", "/etc", "--tmpfs", "/var", "--tmpfs", "/tmp", "--unshare-all", "--die-with-parent"]


def inventory():
    """(name, route) for every preview that is a plain route from Home; one screen per distinct route."""
    screens, seen = [], set()
    for line in (ROOT / "tools/ui-previews-all.sh").read_text().splitlines():
        found = re.match(r'^"\$P" (\S+) "([0-9,:=]*)" \d+\s*$', line)
        if found and found.group(2) not in seen:
            seen.add(found.group(2))
            screens.append((found.group(1), found.group(2)))
    return screens


def duration_ms(keys):
    total = 0
    for item in filter(None, keys.split(",")):
        total += int(item.split(":")[1]) if ":" in item else 200
    return total


def hold(code, ms):
    return "%d=1:%d,%d=0:300" % (code, ms, code)


SLOTS = int(os.environ.get("FLIP_HOST_SLOTS", "48"))      # interface runs allowed at once on this machine, all workers together
def slot_directory():
    """One directory per user, the same whatever the caller's environment looks like: a detached worker without
    XDG_RUNTIME_DIR or with its own TMPDIR must queue on the same locks as everybody else."""
    runtime = Path("/run/user/%d" % os.getuid())
    if runtime.is_dir() and os.access(runtime, os.W_OK):
        return runtime / "flip-host-slots"
    return Path("/tmp") / ("flip-host-slots-%d" % os.getuid())


SLOT_DIR = slot_directory()


class host_slot:
    """One of the machine's run slots, shared by every worker and tool that uses this harness (a lock file per
    slot). Several people's crawls, comparisons and fixtures at once exhausted the temp volume and the
    file-watch handles on 2026-11-17; with this the total is bounded however many are started."""
    def __enter__(self):
        SLOT_DIR.mkdir(mode=0o700, exist_ok=True)
        start = random.randrange(SLOTS)
        while True:
            for offset in range(SLOTS):
                handle = os.open(SLOT_DIR / ("slot%d" % ((start + offset) % SLOTS)), os.O_RDWR | os.O_CREAT, 0o600)
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.handle = handle
                    return self
                except OSError:
                    os.close(handle)
            time.sleep(0.2)

    def __exit__(self, *unused):
        os.close(self.handle)


def interface_build(gui_dir):
    """(cflags, sources) of the interface as its own Makefile builds it: CFLAGS with include paths made absolute,
    and every source it compiles (APPSRC, then the ones it takes from elsewhere: rules "obj/X.o: path/X.c"), as
    absolute paths. For test fixtures that link the interface's objects: one source of truth, so a new app or
    library is never missing from them."""
    gui_dir = Path(gui_dir)
    text = (gui_dir / "Makefile").read_text()
    flags = re.search(r"^CFLAGS\s*=\s*(.+)$", text, re.M).group(1).split()
    cflags = ["-I" + str((gui_dir / flag[2:]).resolve()) if flag.startswith("-I") else flag for flag in flags]
    sources = [(gui_dir / name).resolve() for name in re.search(r"^APPSRC\s*=\s*(.+)$", text, re.M).group(1).split()]
    for rule in re.finditer(r"^obj/\w+\.o:\s+([^\s%$]\S*\.c)\b", text, re.M):
        sources.append((gui_dir / rule.group(1)).resolve())
    return cflags, sources


def vterm_library(gui_dir, out_dir, cc="arm-linux-gnueabihf-gcc"):
    """The interface's libvterm (vendored in build/gui/vterm, the Terminal's emulation) built with `cc` into
    out_dir/libvterm.a, for fixtures that link the interface's objects themselves; its link also needs -lutil."""
    gui_dir, out_dir = Path(gui_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    vt = gui_dir / "vterm"
    library = out_dir / "libvterm.a"
    sources = sorted((vt / "src").glob("*.c"))
    objects = []
    for src in sources:
        obj = out_dir / f"vterm-{src.stem}.o"
        subprocess.run([cc, "-O2", "-std=c99", "-w", f"-I{vt / 'include'}", f"-I{vt / 'src'}", "-c", str(src), "-o", str(obj)],
                       check=True)
        objects.append(str(obj))
    library.unlink(missing_ok=True)
    subprocess.run(["ar" if cc == "cc" else cc.replace("gcc", "ar"), "rcs", str(library), *objects], check=True)
    return library


def build_interface(dest, prepare=None):
    """flip-ui built from this tree's current sources in a private copy under dest (build/gui, build/input, build/tools
    and tools/, which the interface includes from), never in the tree's own build/. LVGL's objects are reused from
    build/gui/obj when they are there (LVGL is not in Git). prepare(copy), if given, edits the copy before the build.
    Returns the binary. Tests use this rather than whatever build/gui/flip-ui happens to be: a stale binary proves
    nothing about the sources, a missing one proved nothing at all."""
    dest = Path(dest)
    ignore = shutil.ignore_patterns("obj", "flip-ui", "lvgl", "__pycache__", "*.pyc")
    for rel in ("build/gui", "build/input", "build/tools", "tools"):
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / rel, dest / rel, symlinks=True, ignore=ignore)
    (dest / "build/gui/lvgl").symlink_to(ROOT / "build/gui/lvgl")
    prebuilt = ROOT / "build/gui/obj"
    if (prebuilt / "liblvgl.a").is_file() and (prebuilt / "lvgl").is_dir():
        shutil.copytree(prebuilt / "lvgl", dest / "build/gui/obj/lvgl")
        shutil.copy2(prebuilt / "liblvgl.a", dest / "build/gui/obj/liblvgl.a")
        for item in (dest / "build/gui/obj").rglob("*.o"):
            os.utime(item)                     # newer than the copied lv_conf.h: make keeps them
        os.utime(dest / "build/gui/obj/liblvgl.a")
    if prepare:
        prepare(dest)
    subprocess.run(["make", "-s", "-C", str(dest / "build/gui"), "-j%d" % min(8, os.cpu_count() or 2)], check=True)
    return dest / "build/gui/flip-ui"


def copy_local_headers(source, directory):
    """Copy every header the source includes with quotes, and theirs, to the same place under directory. Found from
    the source itself: a hand-kept list missed flip-audiod-ringback.h (9ffe360) and broke the
    Music and audio-session builds."""
    pending, seen = [Path(source)], set()
    while pending:
        current = pending.pop()
        for name in re.findall(r'^\s*#\s*include\s+"([^"]+)"', current.read_text(), re.M):
            copy = (current.parent / name).resolve()
            original = ROOT / copy.relative_to(Path(directory).resolve())
            if copy in seen or not original.is_file():
                continue                       # a header the tree does not have fails the build, with its name
            seen.add(copy)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(original, copy)
            pending.append(copy)


def share_or_copy(source, target):
    """Each run gets its own fixture tree, but the big files in it (the interface binary, camera frames,
    photos: about 100 MB) are never rewritten in place, so they are hard links, not copies. Small files, which
    a run may edit, are real copies. Without this a few dozen parallel runs fill the temporary volume."""
    if os.path.getsize(source) >= 256 * 1024:
        try:
            os.link(source, target)
            return target
        except OSError:
            pass
    return shutil.copy2(source, target)


class Bench:
    def __init__(self, binary, keep=None):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-journeys-")
        self.base = Path(self.tmp.name)
        self.fixtures = self.base / "fixtures"
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(self.fixtures)], check=True, capture_output=True)
        shutil.copy(binary, self.fixtures / "flip-ui")
        self.dictionary = ROOT / "build/rootfs-overlay/usr/share/flip"
        self.serial = itertools.count(1)

    def run(self, keys):
        """One life of the interface: start at Home, the keys, a settle time, exit. Returns (status, picture)."""
        return self.trace(keys)[:2]

    def trace(self, keys):
        """The same, plus the state dumps (one before each key and one at exit) when the interface has them."""
        work = self.base / ("run%d" % next(self.serial))                          # next() is atomic: runs are threaded
        shutil.copytree(self.fixtures, work, symlinks=True, copy_function=share_or_copy)
        seconds = math.ceil(1 + duration_ms(keys) / 1000 + 2.5)
        values = {"FLIPUI_FAKEFB": work / "fb0", "FLIPUI_FAKEFB1": work / "fb1", "FLIPUI_MOCK": work / "mock", "FLIP_CONTACTS": work / "contacts",
                  "FLIP_FILE_ROOT": work / "files", "FLIP_FILE_MOUNTS": work / "mounts", "FLIPUI_EVENTS": work / "events",
                  "FLIP_T9_DICT": self.dictionary / "t9-en.tsv", "FLIPUI_JOB_LOG": work / "jobs.log", "FLIPUI_STATE_DUMP": work / "state.jsonl",
                  "FLIPUI_KEYSCRIPT": keys, "FLIPUI_EXIT_AFTER": seconds}
        command = SANDBOX + ["--bind", str(work), str(work), "--ro-bind", str(self.dictionary), str(self.dictionary)]
        for name, value in values.items():
            command += ["--setenv", name, str(value)]
        try:
            with host_slot():
                done = subprocess.run(command + ["qemu-arm", str(work / "flip-ui")], capture_output=True, timeout=seconds + 25)
            status = "ok" if done.returncode == 0 else "exit %d" % done.returncode
        except subprocess.TimeoutExpired:
            status = "stopped responding"
        picture = None
        frame = work / "fb0"
        if frame.exists():
            raw = frame.read_bytes()
            picture = hashlib.sha256(b"".join(raw[y * 1024:y * 1024 + 960] for y in range(40, 290))).hexdigest()[:12]
        states = []
        try:
            states = [json.loads(line) for line in (work / "state.jsonl").read_text().splitlines()]
        except (OSError, ValueError):
            pass
        if status == "exit 10":
            # Status 10 is the interface handing the display to the terminal session (opening Terminal), which
            # is intended. It is believed only when the state dump's last record says so; without that record
            # (an interface built without the dump) it stays visible as unverified, never as a pass.
            status = "ok" if states and states[-1].get("reason") == "terminal" else "unverified: exit 10 without the terminal marker"
        elif status.startswith("exit"):
            status = "crash (status %s)" % status.split()[1]
        shutil.rmtree(work, ignore_errors=True)
        return status, picture, states


def mash_script(seed, count=120):
    random_source = random.Random(seed)
    codes, items = list(KEYS.values()), []
    for _ in range(count):
        roll = random_source.random()
        code = random_source.choice(codes)
        if roll < 0.04:
            items.append("%d=1:250,%d=0:250" % (LID, LID))                         # close and open the lid
        elif roll < 0.14:
            items.append("%d=1:%d,%d=0:40" % (code, random_source.choice((500, 900, 1500)), code))
        else:
            items.append("%d:%d" % (code, random_source.choice((0, 30, 60, 200))))
    return ",".join(items)


def plan(screens, checks, seeds):
    """Every run that is needed, as (screen, check, label, keys)."""
    runs = [("", "home", "baseline", "")]
    for name, route in screens:
        prefix = route + "," if route else ""
        if "keys" in checks:
            runs += [(name, "keys", key, prefix + ("%d=1:60,%d=0" % (code, code))) for key, code in KEYS.items()]
        if "edges" in checks:
            down, up = hold(KEYS["down"], 6000), hold(KEYS["up"], 6000)
            runs += [(name, "edges", "down-held", prefix + down), (name, "edges", "down-held+down", prefix + down + ",108:300"),
                     (name, "edges", "up-held", prefix + up), (name, "edges", "up-held+up", prefix + up + ",103:300"),
                     (name, "edges", "down-held,up-held", prefix + down + "," + up)]
        if "home" in checks:
            runs.append((name, "home", "end", prefix + END))
        if "mash" in checks:
            runs += [(name, "mash", "seed %d" % seed, prefix + mash_script("%s/%d" % (name, seed))) for seed in range(seeds)]
    return runs


def judge(results, earlier_homes=()):
    """Failures as (screen, check, what happened). earlier_homes: Home pictures from earlier passes; an End run
    is right when it shows the Home of any pass (the clock's minute may differ between passes)."""
    failures = []
    by = {(screen, check, label): outcome for (screen, check, label, _), outcome in results.items()}
    homes = {by[("", "home", "baseline")][1], *earlier_homes}
    for (screen, check, label), (status, picture) in sorted(by.items()):
        if status != "ok":
            failures.append((screen or "Home", check, "%s: %s" % (label, status)))
    for screen in sorted({key[0] for key in by if key[0]}):
        def picture(label, check="edges"):
            found = by.get((screen, check, label))
            return found[1] if found and found[0] == "ok" else None
        if picture("down-held") and picture("down-held+down") and picture("down-held") != picture("down-held+down"):
            failures.append((screen, "edges", "Down after holding Down to the end changes the screen"))
        if picture("up-held") and picture("up-held+up") and picture("up-held") != picture("up-held+up"):
            failures.append((screen, "edges", "Up after holding Up to the start changes the screen"))
        if picture("up-held") and picture("down-held,up-held") and picture("up-held") != picture("down-held,up-held"):
            failures.append((screen, "edges", "holding Down then Up does not come back to where holding Up ends"))
        if picture("end", "home") and picture("end", "home") not in homes:
            failures.append((screen, "home", "End does not show the Home screen"))
    return failures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", default=str(ROOT / "build/gui/flip-ui"))
    parser.add_argument("--screen", action="append")
    parser.add_argument("--checks", default="keys,edges,home,mash")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 4))
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--report")
    options = parser.parse_args()
    if not shutil.which("qemu-arm") or not shutil.which("bwrap") or not Path(options.binary).is_file():
        print("qemu-arm, bwrap and a built interface are needed", file=sys.stderr)
        return 2
    screens = [item for item in inventory() if not options.screen or item[0] in options.screen]
    if not screens:
        print("no such screen", file=sys.stderr)
        return 2
    checks = set(options.checks.split(","))
    bench, runs = Bench(options.binary), plan(screens, checks, options.seeds)
    with ThreadPoolExecutor(options.jobs) as pool:
        outcomes = list(pool.map(lambda item: bench.run(item[3]), runs))
    results = dict(zip(runs, outcomes))
    failures = judge(results)
    # A clock minute can pass between the baseline and an End run: judge those again against a fresh baseline.
    suspects = [failure for failure in failures if failure[1] == "home" and failure[2].startswith("End does not")]
    if suspects:
        first_home = next(outcome[1] for run, outcome in results.items() if run[:3] == ("", "home", "baseline"))
        again = [run for run in runs if run[1] == "home" and (run[0] in {s[0] for s in suspects} or not run[0])]
        with ThreadPoolExecutor(options.jobs) as pool:
            results.update(zip(again, pool.map(lambda item: bench.run(item[3]), again)))
        failures = judge(results, earlier_homes=(first_home,))
    lines = ["# User-journey harness report", "",
             "Binary `%s` (sha256 %s), %d screens, checks: %s, %d runs." % (
                 Path(options.binary).name, hashlib.sha256(Path(options.binary).read_bytes()).hexdigest()[:12], len(screens), ", ".join(sorted(checks)), len(runs)),
             "", "%d failures on %d screens." % (len(failures), len({failure[0] for failure in failures})), ""]
    if failures:
        lines += ["| screen | check | what happened |", "|---|---|---|"] + ["| %s | %s | %s |" % failure for failure in failures]
    text = "\n".join(lines) + "\n"
    if options.report:
        Path(options.report).write_text(text)
    print(text, end="")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
