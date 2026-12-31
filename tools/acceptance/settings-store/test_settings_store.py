#!/usr/bin/env python3
"""Host acceptance suite for GUI user-setting and wallpaper durability under faults.

Exercises:
  1. Real flip-ui binary under tools/ux/journeys/harness.py sandbox (bwrap + qemu-arm + FLIPUI_MOCK):
     - clean atomic persistence (mode 0600, exact content, no .flipw leftovers) across toggles,
       coupled emergency alerts, Display controls, Time format, Volume keys, Shortcuts, and Wallpaper preset;
     - FLIPUI_WRITE_FAIL=1 hook (platform.c:73): "Could not save" toast, files untouched, UI controls reverted,
       no side-effect helper spawned;
     - FLIPUI_FILE_SYNC_FAIL=1 hook boundary (files.c:101 vs platform.c:71-78): affects Files storage sync
       ("Storage sync failed"), not plat_write_file settings;
     - missing /etc/flip parent directory in bare sandbox: direct plat_write_file callers fail cleanly while
       settings_write_int creates /etc/flip (0755) and succeeds.
  2. Native ARM C fixture (settings_store_fixture.c) linked against a private build of the real GUI modules
     under bwrap + qemu-arm + FLIPUI_MOCK:
     - write, partial-write, fchmod, staging-fsync, close, renameat, and post-rename directory-fsync faults
       across all 13 settings.c toggles, Display, Time format, Sound/Volume, Shortcuts, Wallpaper preset/photo,
       and Speed dial;
     - leftover staging cleanup, symlink refusal, bounded lock contention, async apply failures, and
       corrupt/mismatched read-back states.
  3. End-to-end flip-media wallpaper decoder/publisher with real flip_atomic.py + syscall-faulted native
     flip_write_file.h (write ENOSPC, staging fsync EIO, renameat EACCES, post-rename dir fsync EIO -> exit 3,
     corrupt/non-image inputs).
  4. Read-only acceptance checker (settings_store.py) and 32-stores.silent wallpaper validation on
     synthetic FLIP_ROOT trees.

Set FLIP_SETTINGS_TEST_REPO=<path> to build and test against a mutated private copy of the repository.
"""
import sys

sys.dont_write_bytecode = True

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HARNESS = load_module("flip_journeys_harness", ROOT / "tools/ux/journeys/harness.py")
REGRESS = ROOT / "tools/acceptance/regress"
CHECKER = load_module("flip_settings_checker", REGRESS / "settings_store.py")


FAULT_ATOMIC_C = r"""
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

static int short_step;
static const char *fault_kind(void)
{
    const char *v = getenv("FLIP_TEST_ATOMIC_FAULT");
    return v ? v : "";
}

static ssize_t t_write(int fd, const void *buf, size_t n)
{
    if (!strcmp(fault_kind(), "write")) { errno = ENOSPC; return -1; }
    if (!strcmp(fault_kind(), "short-write")) {
        if (++short_step == 1 && n > 64) return write(fd, buf, 64);
        errno = EIO;
        return -1;
    }
    return write(fd, buf, n);
}

static int t_fsync(int fd)
{
    struct stat st;
    if (!fstat(fd, &st)) {
        if (!strcmp(fault_kind(), "file-fsync") && S_ISREG(st.st_mode)) { errno = EIO; return -1; }
        if (!strcmp(fault_kind(), "dir-fsync") && S_ISDIR(st.st_mode)) { errno = EIO; return -1; }
    }
    return fsync(fd);
}

static int t_renameat(int a, const char *p, int b, const char *q)
{
    if (!strcmp(fault_kind(), "rename")) { errno = EACCES; return -1; }
    return renameat(a, p, b, q);
}

#define write t_write
#define fsync t_fsync
#define renameat t_renameat
#include "flip_write_file.h"
#undef write
#undef fsync
#undef renameat

int flip_atomic_write_file(const char *path, const void *bytes, size_t size, unsigned mode)
{
    short_step = 0;
    return flip_write_file(path, bytes, size, (mode_t)mode);
}

int flip_atomic_rewrite_file(const char *path, const void *bytes, size_t size)
{
    short_step = 0;
    return flip_rewrite_file(path, bytes, size);
}
"""


def compile_arm_objects(repo, build_dir, include_platform=False):
    gui_dir = repo / "build/gui"
    lvgl_archive = gui_dir / "obj/liblvgl.a"
    if not lvgl_archive.is_file():
        lvgl_archive = ROOT / "build/gui/obj/liblvgl.a"
    if not lvgl_archive.is_file():
        raise RuntimeError("liblvgl.a is required to link ARM GUI fixtures")

    # The interface's own CFLAGS and sources from its Makefile (harness.interface_build): one source of truth, so a
    # new app or library (clock.c, alarm_rules.c) is never missing here. main.c and platform.c only when asked.
    cflags, all_sources = HARNESS.interface_build(gui_dir)
    # numbered: two sources are named links.c (the interface's and the text library's)
    sources = [("%d-%s.o" % (number, src.stem), src) for number, src in enumerate(all_sources)
               if include_platform or src.name not in ("main.c", "platform.c")]

    obj_dir = build_dir / "obj"
    obj_dir.mkdir(parents=True, exist_ok=True)

    def build_one(item):
        out_name, src = item
        out_path = obj_dir / out_name
        subprocess.run(
            ["arm-linux-gnueabihf-gcc", *cflags, "-c", str(src), "-o", str(out_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        return out_path

    with ThreadPoolExecutor(min(8, os.cpu_count() or 2)) as pool:
        objects = list(pool.map(build_one, sources))
    objects.append(HARNESS.vterm_library(gui_dir, build_dir / "vterm"))      # the Terminal's libvterm (archive)
    return objects, lvgl_archive, cflags


def state_toasts(states):
    found = []
    for record in states:
        for item in record.get("items", ()):
            if item.get("role") == "toast" and item.get("text"):
                found.append(item["text"])
    return found


def last_items_by_kind(states, kind):
    if not states:
        return []
    return [item for item in states[-1].get("items", ()) if item.get("kind") == kind]


def state_texts(record):
    return [item.get("text", "") for item in record.get("items", ()) if item.get("kind") == "text"]


class SettingsStoreCheckerTests(unittest.TestCase):
    """Fast read-only checker controls; no GUI build, emulator or privileged chown.

    Only the settings directory's uid/gid are simulated where specified. Mode, entry type,
    contents, group lookup and every other filesystem result are real private fixture data.
    """

    @staticmethod
    def checked(root, uid=0, gid=None):
        real_lstat = os.lstat
        target = root / "etc/flip"

        def lstat(path, *args, **kwargs):
            result = real_lstat(path, *args, **kwargs)
            if Path(path) == target:
                fields = list(result)
                fields[4], fields[5] = uid, result.st_gid if gid is None else gid
                return os.stat_result(fields)
            return result

        with mock.patch.object(CHECKER.os, "lstat", side_effect=lstat):
            return CHECKER.run_checks(str(root))

    def directory_verdict(self, mode=0o3775, uid=0, gid=10100, group="10100"):
        with tempfile.TemporaryDirectory(prefix="flip-settings-policy-") as raw:
            root = Path(raw); etc = root / "etc/flip"; etc.mkdir(parents=True)
            etc.chmod(mode)
            (root / "etc/group").write_text("" if group is None else f"flip-ui:x:{group}:\n")
            return {item: status for status, item, _ in self.checked(root, uid, gid)}["settings-dir"]

    def test_00_settings_directory_rule(self):
        """The real deployed root:10100 0755 must fail; only the documented 3775 passes."""
        self.assertEqual(self.directory_verdict(), "PASS")
        for mode in (0o755, 0o775, 0o1775, 0o2775, 0o3755, 0o3770, 0o3777, 0o7775, 0o700):
            with self.subTest(mode=oct(mode)):
                self.assertEqual(self.directory_verdict(mode), "FAIL")

    def test_01_directory_owner_and_group(self):
        for uid, gid in ((10100, 10100), (1000, 10100), (0, 0), (0, 1001)):
            with self.subTest(uid=uid, gid=gid):
                self.assertEqual(self.directory_verdict(uid=uid, gid=gid), "FAIL")

    def test_02_group_must_be_resolved(self):
        for group in (None, "invalid", "10101"):
            with self.subTest(group=group):
                self.assertEqual(self.directory_verdict(group=group), "FAIL")
        self.assertEqual(self.directory_verdict(gid=12345, group="12345"), "PASS")

    def test_03_directory_missing_or_not_real(self):
        with tempfile.TemporaryDirectory(prefix="flip-settings-type-") as raw:
            root = Path(raw); etc = root / "etc"; etc.mkdir()
            directory = etc / "flip"
            for kind in ("absent", "file", "symlink"):
                with self.subTest(kind=kind):
                    if kind == "file":
                        directory.write_bytes(b"")
                    elif kind == "symlink":
                        directory.unlink(); target = etc / "other"; target.mkdir(); directory.symlink_to(target)
                    rows = {item: status for status, item, _ in CHECKER.run_checks(str(root))}
                    self.assertEqual(rows["settings-dir"], "FAIL")
                    self.assertEqual(rows["settings-files"], "TODO")

    def test_04_settings_store_acceptance_checker_and_regress_wallpaper(self):
        """Verify settings_store.py catches corrupt, wrong-mode, symlink, coupled-split, and leftover states,
        and verify 32-stores.silent's wallpaper-store check on synthetic FLIP_ROOT fixtures."""
        with tempfile.TemporaryDirectory(prefix="flip-ss-check-") as raw_dir:
            root = Path(raw_dir)
            etc = root / "etc/flip"
            var = root / "var/lib/flip"
            run = root / "run/flip-media"
            etc.mkdir(parents=True, mode=0o3775)
            etc.chmod(0o3775)
            (root / "etc/group").write_text(f"flip-ui:x:{os.getgid()}:\n")
            var.mkdir(parents=True, mode=0o700)
            run.mkdir(parents=True, mode=0o700)

            def put(rel, content, mode=0o600):
                p = root / rel
                p.write_bytes(content if isinstance(content, bytes) else content.encode())
                p.chmod(mode)
                return p

            # Valid baseline passes with 0 FAILs.
            put("etc/flip/brightness", b"120\n")
            put("etc/flip/screen_timeout", b"60\n")
            put("etc/flip/volume", b"75\n")
            put("etc/flip/call_sound", b"3\n")
            put("etc/flip/theme", b"dark\n")
            put("etc/flip/time_format", b"24\n")
            put("etc/flip/shortcuts", b"Phone\nMessages\n")
            put("etc/flip/alert_extreme", b"0\n")
            put("etc/flip/alert_severe", b"0\n")
            put("var/lib/flip/wallpaper", bytes([32]) * (240 * 272 * 4))

            results = dict((item, status) for status, item, _ in self.checked(root))
            self.assertTrue(all(st == "PASS" for st in results.values()), results)
            put("var/lib/flip/wallpaper", b"6\n")
            results = dict((item, status) for status, item, _ in self.checked(root))
            self.assertEqual(results["wallpaper-record"], "PASS")

            # Corrupt values, coupled alert mismatch, wrong mode, symlink, undimmed wallpaper, and leftover staging.
            put("etc/flip/brightness", b"400\n")
            put("etc/flip/screen_timeout", b"45\n")
            put("etc/flip/time_format", b"24 extra\n")
            put("etc/flip/theme", b"dark\n", mode=0o644)
            put("etc/flip/alert_severe", b"1\n")
            put("etc/flip/.volume.flipw", b"partial")
            put("var/lib/flip/contacts.Ab12Cd", b"partial")
            put("var/lib/flip/wallpaper", bytes([200]) * (240 * 272 * 4))

            bad = dict((item, status) for status, item, _ in self.checked(root))
            for expected_fail in ("settings-staging", "settings-files", "settings-values", "alert-coupling", "wallpaper-record", "state-staging"):
                self.assertEqual(bad[expected_fail], "FAIL", f"{expected_fail} did not FAIL: {bad}")

            # Subprocess CLI exit status equals FAIL count.
            proc = subprocess.run(
                [str(REGRESS / "checks/33-settings.silent")],
                env=dict(os.environ, FLIP_ROOT=str(root), PYTHONDONTWRITEBYTECODE="1"),
                capture_output=True,
                text=True,
                timeout=10,
            )
            # The subprocess sees the real fixture owner: non-root tests cannot chown it to root.
            # Keep all six content failures, plus the independently required directory-owner failure.
            self.assertEqual(proc.returncode, 6 + (os.getuid() != 0), proc.stdout)
            cli = {line.split()[1]: line.split()[0] for line in proc.stdout.splitlines()}
            self.assertEqual(cli["settings-dir"], "PASS" if os.getuid() == 0 else "FAIL", proc.stdout)
            for item in ("settings-staging", "settings-files", "settings-values", "alert-coupling",
                         "wallpaper-record", "state-staging"):
                self.assertEqual(cli[item], "FAIL", proc.stdout)

            # Verify existing 32-stores.silent catches invalid wallpaper preset/mode/symlink on FLIP_ROOT.
            (root / "var/lib/flip/contacts.Ab12Cd").unlink()
            put("var/lib/flip/wallpaper", b"9\n", mode=0o600)
            stores_check = ROOT / "tools/acceptance/regress/checks/32-stores.silent"
            res = subprocess.run(
                ["sh", str(stores_check)],
                env=dict(os.environ, FLIP_ROOT=str(root), PYTHONDONTWRITEBYTECODE="1"),
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertIn("FAIL  wallpaper-store", res.stdout)



@unittest.skipUnless(
    all(shutil.which(tool) for tool in ("arm-linux-gnueabihf-gcc", "cc", "qemu-arm", "bwrap")),
    "arm-linux-gnueabihf-gcc, cc, qemu-arm, and bwrap are required",
)
class SettingsStoreDurabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="flip-settings-store-")
        cls.base = Path(cls.tmp.name)
        custom_repo = os.environ.get("FLIP_SETTINGS_TEST_REPO")
        cls.repo = Path(custom_repo).resolve() if custom_repo else ROOT

        # Shared synthetic preview fixtures (never touches the host or handset).
        cls.fixtures = cls.base / "fixtures"
        subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "tools/ui-preview-fixtures.py"), str(cls.fixtures)],
            check=True,
            capture_output=True,
            text=True,
        )
        cls.dictionary = ROOT / "build/rootfs-overlay/usr/share/flip"

        # Build private C fault-injection fixture (and private flip-ui when testing a mutated repo).
        build_dir = cls.base / "build"
        objects, lvgl_archive, cflags = compile_arm_objects(cls.repo, build_dir, include_platform=bool(custom_repo))
        if custom_repo:
            cls.ui_binary = build_dir / "flip-ui"
            subprocess.run(
                ["arm-linux-gnueabihf-gcc", "-static", "-o", str(cls.ui_binary), *(str(o) for o in objects), str(lvgl_archive), "-lutil", "-lm"],
                check=True,
                capture_output=True,
                text=True,
            )
            app_objects = [o for o in objects if o.name not in ("main.o", "platform.o")]
        else:
            cls.ui_binary = cls.repo / "build/gui/flip-ui"
            if not cls.ui_binary.is_file():
                main_objs, _, _ = compile_arm_objects(cls.repo, build_dir / "ui", include_platform=True)
                cls.ui_binary = build_dir / "flip-ui"
                subprocess.run(
                    ["arm-linux-gnueabihf-gcc", "-static", "-o", str(cls.ui_binary), *(str(o) for o in main_objs), str(lvgl_archive), "-lutil", "-lm"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
            app_objects = objects

        cls.c_fixture = build_dir / "settings-store-fixture"
        subprocess.run(
            [
                "arm-linux-gnueabihf-gcc",
                "-static",
                *cflags,
                "-Wl,--wrap=fsync",
                "-Wl,--wrap=rename",
                "-o",
                str(cls.c_fixture),
                str(HERE / "settings_store_fixture.c"),
                *(str(o) for o in app_objects),
                str(lvgl_archive),
                "-lutil",
                "-lm",
            ],
            check=True,
            capture_output=True,
            text=True,
        )

        # Build fault-injectable native atomic library for flip-media wallpaper tests.
        atomic_src = build_dir / "fault_atomic.c"
        atomic_src.write_text(FAULT_ATOMIC_C)
        cls.atomic_so = build_dir / "libflip-atomic-fault.so"
        subprocess.run(
            [
                "cc",
                "-shared",
                "-fPIC",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{cls.repo / 'tools/platform/atomic-file'}",
                str(atomic_src),
                "-o",
                str(cls.atomic_so),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

        # Stage flip-media and flip_atomic.py in their exact rootfs relative layout (/usr/local/{sbin,lib/flip}).
        cls.stage_usr = cls.base / "usr/local"
        (cls.stage_usr / "sbin").mkdir(parents=True)
        (cls.stage_usr / "lib/flip").mkdir(parents=True)
        shutil.copy2(cls.repo / "build/rootfs-overlay/usr/local/sbin/flip-media", cls.stage_usr / "sbin/flip-media")
        shutil.copy2(cls.repo / "tools/platform/atomic-file/flip_atomic.py", cls.stage_usr / "lib/flip/flip_atomic.py")
        shutil.copy2(cls.repo / "build/rootfs-overlay/usr/local/lib/flip/media_parser.py",
                     cls.stage_usr / "lib/flip/media_parser.py")       # its decoder, run directly (FLIP_FFMPEG)

        # Host stand-in for flip-ffmpeg on the parser's interface (media_parser: the file as the first -fd, the
        # output as the second); a small native program keeps the fault injection below to flip-media's own calls.
        ffmpeg_src = build_dir / "fake_ffmpeg.c"
        ffmpeg_src.write_text(
            r"""
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
    int fds[2] = {-1, -1}, found = 0;
    for (int i = 1; i + 1 < argc && found < 2; i++) if (!strcmp(argv[i], "-fd")) fds[found++] = atoi(argv[++i]);
    if (found != 2 || strcmp(argv[argc - 1], "fd:")) return 1;
    int fd = fds[0];
    unsigned char hdr[8];
    if (read(fd, hdr, 8) != 8) return 1;
    if (memcmp(hdr, "\x89PNG\r\n\x1a\n", 8) != 0) return 1;
    size_t sz = 240 * 272 * 4;
    unsigned char *buf = malloc(sz);
    if (!buf) return 1;
    memset(buf, 252, sz); /* dimmed // 4 by flip-media -> 63 */
    int ofd = fds[1];
    size_t off = 0;
    while (off < sz) { ssize_t n = write(ofd, buf + off, sz - off); if (n <= 0) { close(ofd); free(buf); return 1; } off += (size_t)n; }
    close(ofd); free(buf);
    return 0;
}
"""
        )
        cls.ffmpeg_bin = str(build_dir / "fake-ffmpeg")
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(ffmpeg_src), "-o", cls.ffmpeg_bin], check=True)

        cls.run_counter = 0

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_ui_sandbox(self, keys, *, bind_etc_flip=True, preset_etc=None, preset_wallpaper=None, extra_env=None):
        """Run the real flip-ui binary inside harness.SANDBOX with FLIPUI_MOCK always set."""
        type(self).run_counter += 1
        work = self.base / ("ui-run-%d" % self.run_counter)
        shutil.copytree(self.fixtures, work, symlinks=True, copy_function=HARNESS.share_or_copy)
        HARNESS.share_or_copy(self.ui_binary, work / "flip-ui")

        etc_flip = work / "etc-flip"
        if bind_etc_flip:
            etc_flip.mkdir(mode=0o755)
            for name, content in (preset_etc or {}).items():
                target = etc_flip / name
                target.write_bytes(content if isinstance(content, bytes) else content.encode())
                target.chmod(0o600)

        wp_dir = work / "var-flip"
        wp_dir.mkdir(mode=0o700)
        wp_file = wp_dir / "wallpaper"
        if preset_wallpaper is not None:
            wp_file.write_bytes(preset_wallpaper if isinstance(preset_wallpaper, bytes) else preset_wallpaper.encode())
            wp_file.chmod(0o600)

        seconds = math.ceil(1 + HARNESS.duration_ms(keys) / 1000 + 1.6)
        env_values = {
            "FLIPUI_FAKEFB": work / "fb0",
            "FLIPUI_FAKEFB1": work / "fb1",
            "FLIPUI_MOCK": work / "mock",
            "FLIP_CONTACTS": work / "contacts",
            "FLIP_FILE_ROOT": work / "files",
            "FLIP_FILE_MOUNTS": work / "mounts",
            "FLIPUI_EVENTS": work / "events",
            "FLIP_T9_DICT": self.dictionary / "t9-en.tsv",
            "FLIPUI_JOB_LOG": work / "jobs.log",
            "FLIPUI_STATE_DUMP": work / "state.jsonl",
            "FLIP_WALLPAPER_STATE": wp_file,
            "FLIPUI_KEYSCRIPT": keys,
            "FLIPUI_EXIT_AFTER": seconds,
        }
        if extra_env:
            env_values.update(extra_env)

        cmd = list(HARNESS.SANDBOX) + ["--bind", str(work), str(work), "--ro-bind", str(self.dictionary), str(self.dictionary)]
        if bind_etc_flip:
            cmd += ["--bind", str(etc_flip), "/etc/flip"]
        for k, v in env_values.items():
            if v is not None:
                cmd += ["--setenv", k, str(v)]

        with HARNESS.host_slot():
            done = subprocess.run(cmd + ["qemu-arm", str(work / "flip-ui")], capture_output=True, text=True, timeout=seconds + 25)

        states = []
        state_file = work / "state.jsonl"
        if state_file.is_file():
            states = [json.loads(line) for line in state_file.read_text().splitlines() if line.strip()]
        jobs = (work / "jobs.log").read_text().splitlines() if (work / "jobs.log").is_file() else []
        return done.returncode, states, jobs, etc_flip, wp_file, work

    def test_01_c_fixture_syscall_fault_and_readback_matrix(self):
        """Run settings_store_fixture inside bwrap + qemu-arm + FLIPUI_MOCK across all GUI settings."""
        work = self.base / "c-fixture-run"
        shutil.copytree(self.fixtures, work, symlinks=True, copy_function=HARNESS.share_or_copy)
        HARNESS.share_or_copy(self.c_fixture, work / "fixture-bin")
        wp_dir = work / "wp-state"
        wp_dir.mkdir(mode=0o700)

        env_values = {
            "FLIPUI_FAKEFB": work / "fb0",
            "FLIPUI_FAKEFB1": work / "fb1",
            "FLIPUI_MOCK": work / "mock",
            "FLIP_CONTACTS": work / "contacts",
            "FLIP_FILE_ROOT": work / "files",
            "FLIP_FILE_MOUNTS": work / "mounts",
            "FLIPUI_EVENTS": work / "events",
            "FLIP_T9_DICT": self.dictionary / "t9-en.tsv",
            "FLIPUI_JOB_LOG": work / "jobs.log",
            "FLIP_WALLPAPER_STATE": wp_dir / "wallpaper",
        }
        cmd = list(HARNESS.SANDBOX) + ["--bind", str(work), str(work), "--ro-bind", str(self.dictionary), str(self.dictionary)]
        for k, v in env_values.items():
            cmd += ["--setenv", k, str(v)]

        with HARNESS.host_slot():
            done = subprocess.run(cmd + ["qemu-arm", str(work / "fixture-bin")], capture_output=True, text=True, timeout=60)

        self.assertEqual(done.returncode, 0, f"C fixture failed:\nstdout: {done.stdout}\nstderr: {done.stderr}")
        match = re.search(r"^(\d+)/(\d+) checks passed$", done.stdout.strip(), re.M)
        self.assertIsNotNone(match, f"unexpected C fixture output: {done.stdout!r}")
        passed, total = int(match.group(1)), int(match.group(2))
        self.assertEqual(passed, total)
        self.assertGreaterEqual(total, 250)

    def test_02_flip_ui_harness_clean_saves_and_hooks(self):
        """Exercise the real flip-ui binary via harness.py sandbox for clean saves, FLIPUI_WRITE_FAIL,
        FLIPUI_FILE_SYNC_FAIL, and missing /etc/flip parent directory."""
        cases = {
            # Clean persistence across distinct writers: settings_write_int, coupled alert_extreme,
            # Display controls + theme, Time format, Volume key, Shortcuts, and Wallpaper preset.
            "clean_display_and_wallpaper": dict(
                keys="28,7,28,108,108,108,108,108,28,106,108,28,108,28,108,28,108,28,108,28,108,28",
                bind_etc_flip=True,
                preset_etc={},
                preset_wallpaper=None,
                extra_env=None,
            ),
            "clean_alerts_shortcuts_volume": dict(
                # Sound & vibration: Call vibration is row 2; then Notifications: Emergency alerts is row 3
                keys="115:300,48,28,28,116:300,28,7,28,108,108,108,28,108,108,28,158,108,28,108,108,108,28,108,28",
                bind_etc_flip=True,
                preset_etc={},
                preset_wallpaper=None,
                extra_env=None,
            ),
            "clean_time_format": dict(                 # Date & time: Down past the automatic rows to "Use 24-hour format"
                keys="28,7,28,108,108,108,108,108,108,108,28,28,108,108,28",
                bind_etc_flip=True,
                preset_etc={},
                preset_wallpaper=None,
                extra_env=None,
            ),
            # FLIPUI_WRITE_FAIL=1 on Display (brightness, timeout, theme) + Wallpaper + Volume key.
            "write_fail_display_and_volume": dict(
                keys="115:350,28,7,28,108,108,108,108,108,28,106:350,108,28,108,28:350,108,28,108,28:350,108,28,108,28:350,108:350",
                bind_etc_flip=True,
                preset_etc={
                    "brightness": b"120\n",
                    "screen_timeout": b"60\n",
                    "theme": b"light\n",
                    "volume": b"70\n",
                },
                preset_wallpaper=b"1\n",
                extra_env={"FLIPUI_WRITE_FAIL": "1"},
            ),
            # FLIPUI_WRITE_FAIL=1 on Notifications toggle + Shortcuts.
            "write_fail_toggle_and_shortcuts": dict(
                keys="48,28,28:350,116:300,28,7,28,108,108,108,28,108,108,28:350,108:350",   # Sound & vibration, Call vibration
                bind_etc_flip=True,
                preset_etc={"call_vibration": b"1\n"},
                preset_wallpaper=None,
                extra_env={"FLIPUI_WRITE_FAIL": "1"},
            ),
            # FLIPUI_FILE_SYNC_FAIL=1 does NOT trigger on plat_write_file (/etc/flip/theme),
            # DOES trigger "Storage sync failed" on Files delete (files.c:101).
            "file_sync_fail_boundary": dict(
                keys="28,7,28,108,108,108,108,108,28,108,108,28,108,28:350,116:300,28,6,28,28,108:350,139:350,108,108,108,108,28,139:350,108:350",
                bind_etc_flip=True,
                preset_etc={"theme": b"light\n"},
                preset_wallpaper=None,
                extra_env={"FLIPUI_FILE_SYNC_FAIL": "1"},
            ),
            # Bare sandbox without /etc/flip: Appearance fails ("Could not save") before mkdir("/etc/flip"),
            # then Brightness (settings_write_int) creates /etc/flip, after which Appearance succeeds.
            "bare_sandbox_missing_etc_flip": dict(
                keys="28,7,28,108,108,108,108,108,28,108,108,28,108,28:350,103,103,106:350,108,108,28,108,28:350",
                bind_etc_flip=False,
                preset_etc=None,
                preset_wallpaper=None,
                extra_env=None,
            ),
        }

        items = list(cases.items())
        with ThreadPoolExecutor(min(4, len(items))) as pool:
            outcomes = dict(zip([k for k, _ in items], pool.map(lambda kv: self.run_ui_sandbox(**kv[1]), items)))

        # 1. Clean Display + Wallpaper preset save.
        rc, states, _, etc_flip, wp_file, _ = outcomes["clean_display_and_wallpaper"]
        self.assertEqual(rc, 0)
        self.assertEqual((etc_flip / "brightness").read_bytes(), b"140\n")   # one Right from 120 (step 4) = step 5, stock level 140
        self.assertEqual((etc_flip / "screen_timeout").read_bytes(), b"120\n")
        self.assertEqual((etc_flip / "theme").read_bytes(), b"dark\n")
        self.assertEqual(wp_file.read_bytes(), b"1\n")
        for path in (etc_flip / "brightness", etc_flip / "screen_timeout", etc_flip / "theme", wp_file):
            self.assertEqual(stat.S_IMODE(path.lstat().st_mode), 0o600)
        self.assertFalse([p.name for p in etc_flip.iterdir() if p.name.startswith(".")])

        # 2. Clean Volume, Shortcuts, Call vibration, and coupled Extreme/Severe alert toggles.
        rc, _, jobs, etc_flip, _, _ = outcomes["clean_alerts_shortcuts_volume"]
        self.assertEqual(rc, 0)
        self.assertEqual((etc_flip / "volume").read_bytes(), b"80\n")   # one Right from 70 (step 11): step 12
        self.assertEqual((etc_flip / "shortcuts").read_bytes(), b"Phone\n")
        self.assertEqual((etc_flip / "call_vibration").read_bytes(), b"0\n")
        self.assertEqual((etc_flip / "alert_extreme").read_bytes(), b"0\n")
        self.assertEqual((etc_flip / "alert_severe").read_bytes(), b"0\n")
        self.assertIn("flip-audio-native volume 80", jobs)
        self.assertIn("flip-alert apply", jobs)

        # 3. Clean Time format.
        rc, _, _, etc_flip, _, _ = outcomes["clean_time_format"]
        self.assertEqual(rc, 0)
        self.assertEqual((etc_flip / "time_format").read_bytes(), b"24\n")
        self.assertEqual(stat.S_IMODE((etc_flip / "time_format").lstat().st_mode), 0o600)

        # 4. FLIPUI_WRITE_FAIL=1 on Display, Volume, and Wallpaper.
        rc, states, jobs, etc_flip, wp_file, _ = outcomes["write_fail_display_and_volume"]
        self.assertEqual(rc, 0)
        toasts = state_toasts(states)
        self.assertIn("Could not save", toasts)
        self.assertNotIn("Volume 75%", toasts)
        self.assertEqual((etc_flip / "brightness").read_bytes(), b"120\n")
        self.assertEqual((etc_flip / "screen_timeout").read_bytes(), b"60\n")
        self.assertEqual((etc_flip / "theme").read_bytes(), b"light\n")
        self.assertEqual((etc_flip / "volume").read_bytes(), b"70\n")
        self.assertEqual(wp_file.read_bytes(), b"1\n")
        self.assertFalse([j for j in jobs if j.startswith("flip-audio-native volume")])
        # Verify Display controls reverted before opening Wallpaper (check display snapshots in states).
        display_records = [r for r in states if r.get("page", {}).get("title") == "Display & Home"]
        self.assertTrue(display_records)
        last_disp = display_records[-1]
        sliders = [it for it in last_disp["items"] if it.get("kind") == "slider"]
        choices = [it for it in last_disp["items"] if it.get("kind") == "choice"]
        self.assertEqual(sliders[0]["value"], 4)          # the stock step of the stored 120
        self.assertEqual([c["selected"] for c in choices], [2, 0])   # timeout, appearance

        # 5. FLIPUI_WRITE_FAIL=1 on Notifications toggle and Shortcuts.
        rc, states, _, etc_flip, _, _ = outcomes["write_fail_toggle_and_shortcuts"]
        self.assertEqual(rc, 0)
        self.assertIn("Could not save", state_toasts(states))
        self.assertEqual((etc_flip / "call_vibration").read_bytes(), b"1\n")
        self.assertFalse((etc_flip / "shortcuts").exists())
        switches = last_items_by_kind(states, "switch")
        self.assertTrue(switches and switches[0]["on"] is True)

        # 6. FLIPUI_FILE_SYNC_FAIL=1 boundary: theme write succeeds quietly; Files delete shows "Storage sync failed".
        rc, states, _, etc_flip, _, work = outcomes["file_sync_fail_boundary"]
        self.assertEqual(rc, 0)
        self.assertEqual((etc_flip / "theme").read_bytes(), b"dark\n")
        toasts = state_toasts(states)
        self.assertNotIn("Settings sync failed", toasts)
        self.assertIn("Storage sync failed", toasts)

        # 7. Bare sandbox without /etc/flip: first Appearance attempt fails ("Could not save"), then
        # Brightness creates /etc/flip, then second Appearance attempt succeeds (dropdown selected == 1).
        rc, states, _, _, _, _ = outcomes["bare_sandbox_missing_etc_flip"]
        self.assertEqual(rc, 0)
        self.assertIn("Could not save", state_toasts(states))
        final_choices = last_items_by_kind(states, "choice")
        self.assertEqual(len(final_choices), 2)                  # timeout, appearance
        self.assertEqual(final_choices[1]["selected"], 1)

        for _, _, _, _, _, run_work in outcomes.values():
            shutil.rmtree(run_work, ignore_errors=True)

    def test_03_flip_media_photo_wallpaper_atomic_faults(self):
        """Exercise flip-media wallpaper end-to-end with real flip_atomic.py and syscall fault injection."""
        work = self.base / "flip-media-wallpaper"
        media_root = work / "media"
        cache_dir = work / "cache"
        state_dir = work / "state"
        media_root.mkdir(parents=True, mode=0o700)
        cache_dir.mkdir(parents=True, mode=0o700)
        state_dir.mkdir(parents=True, mode=0o700)

        photo = media_root / "Photo.png"
        shutil.copy2(self.fixtures / "sample.png", photo)
        bad_image = media_root / "Corrupt.png"
        bad_image.write_bytes(b"not-a-valid-png")
        note = media_root / "Note.txt"
        note.write_text("plain text")

        wp = state_dir / "wallpaper"
        wp.write_bytes(b"1\n")
        wp.chmod(0o600)

        def run_wallpaper(source_path, fault=""):
            env = dict(
                os.environ,
                PYTHONDONTWRITEBYTECODE="1",
                FLIP_MEDIA_ROOT=str(media_root),
                FLIP_MEDIA_CACHE=str(cache_dir),
                FLIP_WALLPAPER_STATE=str(wp),
                FLIP_FFMPEG=self.ffmpeg_bin,
                FLIP_ATOMIC_LIBRARY=str(self.atomic_so),
                FLIP_TEST_ATOMIC_FAULT=fault,
            )
            return subprocess.run(
                [sys.executable, "-I", "-B", str(self.stage_usr / "sbin/flip-media"), "wallpaper", str(source_path)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )

        # Pre-publication faults and invalid inputs leave previous preset "1\n" untouched and clean up temp files.
        for fault in ("write", "short-write", "file-fsync", "rename"):
            res = run_wallpaper(photo, fault=fault)
            self.assertEqual(res.returncode, 1, f"fault {fault} unexpectedly succeeded")
            self.assertEqual(wp.read_bytes(), b"1\n")
            self.assertEqual([p.name for p in state_dir.iterdir()], ["wallpaper"])
            self.assertFalse([p.name for p in cache_dir.iterdir() if p.name.startswith("wallpaper-")])

        for invalid in (bad_image, note, media_root / "Missing.png"):
            res = run_wallpaper(invalid)
            self.assertEqual(res.returncode, 1)
            self.assertEqual(wp.read_bytes(), b"1\n")

        # Clean publication: 261120 dimmed bytes, mode 0600, exit 0.
        res = run_wallpaper(photo)
        self.assertEqual(res.returncode, 0, res.stderr)
        data = wp.read_bytes()
        self.assertEqual(len(data), 240 * 272 * 4)
        self.assertLessEqual(max(data), 63)
        self.assertEqual(stat.S_IMODE(wp.lstat().st_mode), 0o600)
        self.assertEqual([p.name for p in state_dir.iterdir()], ["wallpaper"])

        # Post-rename directory fsync failure: new photo raster IS in place, exit status is 3 (unconfirmed).
        wp.write_bytes(b"2\n")
        wp.chmod(0o600)
        res = run_wallpaper(photo, fault="dir-fsync")
        self.assertEqual(res.returncode, 3, f"expected exit 3 on dir-fsync fault, got {res.returncode}: {res.stderr}")
        self.assertEqual(len(wp.read_bytes()), 240 * 272 * 4)
        self.assertEqual(stat.S_IMODE(wp.lstat().st_mode), 0o600)



if __name__ == "__main__":
    unittest.main()
