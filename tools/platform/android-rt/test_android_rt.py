"""A partial Android runtime is never published by the extractor, packaged by configure-rootfs.sh, or accepted by
android-rt-check.py (issue #4). Host only.

Never writes the real build/android-rt: every test works on copies in a temporary directory, and the extractor and
configure-rootfs.sh run from temporary copies of the scripts, so even a regressed script cannot reach the real tree.
FLIP_TEST_ANDROID_RT: a built runtime to copy (default this checkout's build/android-rt; tests needing it skip
without it). FLIP_TEST_SUPER: a stock super image (default dump/super.img) and FLIP_TEST_LOGO: the same phone's logo
partition (default logo.img next to the super, as build/extract-android-rt.sh reads it); extractor tests skip without
either, naming the one that is missing (tools/test-inputs.sh: super, logo).
FLIP_TEST_TREE: take the scripts under test from another checkout (to show these tests fail on an older tree).
"""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CHECK = HERE / "android-rt-check.py"
RUNTIME = Path(os.environ.get("FLIP_TEST_ANDROID_RT", ROOT / "build/android-rt"))
SUPER = Path(os.environ.get("FLIP_TEST_SUPER", ROOT / "dump/super.img"))
TREE = Path(os.environ.get("FLIP_TEST_TREE", ROOT))
HAVE_RUNTIME = (RUNTIME / "vendor/bin/gsm0710muxd").is_file()
LOGO = Path(os.environ.get("FLIP_TEST_LOGO", SUPER.parent / "logo.img"))


def extractor_inputs(super_image, logo, have_runtime):
    """What the extractor tests need and do not have (empty: they can run): the stock super, the same phone's logo
    partition (the charging pictures; extract-android-rt.sh refuses without it) and a built runtime."""
    return [what for what, there in ((f"stock super {super_image}", super_image.is_file()),
                                     (f"stock logo {logo}", logo.is_file()),
                                     ("a built runtime", have_runtime)) if not there]


EXTRACTOR_MISSING = extractor_inputs(SUPER, LOGO, HAVE_RUNTIME)

spec = importlib.util.spec_from_file_location("android_rt_check", CHECK)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)
REAL_RENAME = os.rename


def manifest(tree):
    """Everything that would show a tree was touched: names, links, modes, sizes, inodes, modification times."""
    result = {}
    for path in sorted(Path(tree).rglob("*")):
        info = path.lstat()
        link = os.readlink(path) if path.is_symlink() else None
        result[str(path.relative_to(tree))] = (info.st_mode, info.st_size, info.st_ino, info.st_mtime_ns, link)
    return result


def run_check(*args, env=None):
    return subprocess.run([sys.executable, "-I", str(CHECK), *map(str, args)], capture_output=True, text=True,
                          env=env, timeout=120)


def path_without(directory, *names):
    """A PATH directory linking every program of the current PATH except names."""
    directory.mkdir()
    for entry in os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep):
        if not os.path.isdir(entry):
            continue
        for name in os.listdir(entry):
            target = os.path.join(entry, name)
            if name not in names and not (directory / name).exists() and os.access(target, os.X_OK):
                (directory / name).symlink_to(target)
    return str(directory)


class Fixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="flip-android-rt-")
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)

    def tree(self, name, marker):
        path = self.work / name
        (path / "vendor").mkdir(parents=True)
        (path / "vendor/marker").write_text(marker)
        return path


class Locate(Fixture):
    def test_links_resolve_inside_the_runtime_as_on_the_phone(self):
        root = self.work
        (root / "apex/rt/lib").mkdir(parents=True)
        (root / "apex/rt/lib/libc.so").write_bytes(b"x")
        (root / "system/lib").mkdir(parents=True)
        (root / "system/lib/libc.so").symlink_to("../../apex/rt/lib/libc.so")
        (root / "system/lib/abs.so").symlink_to("/apex/rt/lib/libc.so")       # / is the runtime, not the host
        (root / "system/vendor").symlink_to("../vendor")
        (root / "system/lib/loop.so").symlink_to("loop.so")
        expected = root / "apex/rt/lib/libc.so"
        self.assertEqual(checker.locate(root, "/system/lib/libc.so"), expected)
        self.assertEqual(checker.locate(root, "/system/lib/abs.so"), expected)
        self.assertIsNone(checker.locate(root, "/system/vendor/lib/libc.so"))
        self.assertIsNone(checker.locate(root, "/system/lib/loop.so"))
        self.assertIsNone(checker.locate(root, "/system/lib/none.so"))


@mock.patch.object(checker, "validate", return_value=([], ""))
class Publish(Fixture):
    """The swap itself, with the completeness check stubbed (the real check is exercised below)."""

    def stage_and_runtime(self):
        return self.tree(".android-rt.new.test", "new"), self.tree("android-rt", "old")

    def assert_published(self, stage, runtime):
        self.assertEqual((runtime / "vendor/marker").read_text(), "new")
        self.assertEqual(runtime.stat().st_mode & 0o777, 0o755)
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["android-rt"])

    def test_complete_stage_replaces_the_runtime(self, _):
        stage, runtime = self.stage_and_runtime()
        self.assertEqual(checker.publish(stage, runtime), [])
        self.assert_published(stage, runtime)

    def test_without_rename_exchange_two_renames_publish_it(self, _):
        stage, runtime = self.stage_and_runtime()
        with mock.patch.object(checker, "exchange", return_value=False):
            self.assertEqual(checker.publish(stage, runtime), [])
        self.assert_published(stage, runtime)

    def test_first_runtime_is_a_plain_rename(self, _):
        stage = self.tree(".android-rt.new.test", "new")
        self.assertEqual(checker.publish(stage, self.work / "android-rt"), [])
        self.assert_published(stage, self.work / "android-rt")

    def test_failed_swap_puts_the_previous_runtime_back(self, _):
        stage, runtime = self.stage_and_runtime()
        before = manifest(runtime)

        def rename(source, destination):
            if Path(source) == stage:
                raise OSError(28, "No space left on device (injected)")
            REAL_RENAME(source, destination)
        with mock.patch.object(checker, "exchange", return_value=False), mock.patch("os.rename", rename):
            with self.assertRaises(OSError):
                checker.publish(stage, runtime)
        self.assertEqual(manifest(runtime), before)
        self.assertEqual((stage / "vendor/marker").read_text(), "new")   # left for the caller's cleanup

    def test_incomplete_stage_is_never_published(self, validate):
        validate.return_value = (["missing libmtkcutils.so, needed by radio: /vendor/bin/gsm0710muxd"], "")
        stage, runtime = self.stage_and_runtime()
        before = manifest(runtime), manifest(stage)
        self.assertEqual(checker.publish(stage, runtime), validate.return_value[0])
        self.assertEqual((manifest(runtime), manifest(stage)), before)

    def test_stage_must_sit_next_to_the_runtime(self, _):
        (self.work / "elsewhere").mkdir()
        stage = self.tree("elsewhere/stage", "new")
        runtime = self.tree("android-rt", "old")
        self.assertIn("not next to", checker.publish(stage, runtime)[0])
        self.assertEqual((runtime / "vendor/marker").read_text(), "old")


@unittest.skipUnless(HAVE_RUNTIME, f"no built runtime at {RUNTIME} (FLIP_TEST_ANDROID_RT)")
class RealRuntime(Fixture):
    def copy(self):
        target = self.work / "android-rt"
        shutil.copytree(RUNTIME, target, symlinks=True)
        return target

    def refused(self, runtime, *expected, args=(), env=None):
        result = run_check(*args, runtime, env=env)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("REFUSED", result.stderr)
        for text in expected:
            self.assertIn(text, result.stderr)
        return result.stderr

    def test_working_runtime_is_complete(self):
        runtime = self.copy()
        for args in ((), ("--extracted",)):
            result = run_check(*args, runtime)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("complete", result.stdout)

    def test_without_libmtkcutils_gsm0710muxd_cannot_start(self):
        runtime = self.copy()
        (runtime / "vendor/lib/libmtkcutils.so").unlink()
        self.refused(runtime, "missing libmtkcutils.so, needed by radio: /vendor/bin/gsm0710muxd")

    def test_empty_tree_names_what_is_missing(self):
        (self.work / "empty").mkdir()
        self.refused(self.work / "empty", "missing radio: /vendor/bin/gsm0710muxd",
                     "missing radio: /vendor/bin/hw/mtkfusionrild", "missing audio: /vendor/lib/hw/audio.primary",
                     "missing or invalid stock media in media/alerts")
        self.refused(self.work / "absent", "missing runtime")

    def test_missing_executable(self):
        runtime = self.copy()
        (runtime / "vendor/bin/gsm0710muxd").unlink()
        stderr = self.refused(runtime, "missing radio: /vendor/bin/gsm0710muxd")
        self.assertIn("1 problem(s)", stderr)

    def test_the_modem_thermal_bridge_and_its_own_library_are_required(self):
        """Native init's "thermal" service (stock init.thermal.rc): the executable and the library only it needs."""
        runtime = self.copy()
        (runtime / "vendor/lib/libifcutils_mtk.so").unlink()
        self.refused(runtime, "missing libifcutils_mtk.so, needed by thermal: /vendor/bin/thermal")
        (runtime / "vendor/bin/thermal").unlink()
        self.refused(runtime, "missing thermal: /vendor/bin/thermal")

    @unittest.skipUnless(SUPER.is_file(), f"no stock super at {SUPER} (FLIP_TEST_SUPER)")
    def test_the_thermal_extractor_brings_the_bridge_and_its_closure_from_stock(self):
        runtime = self.copy()
        for gone in ("vendor/bin/thermal", "vendor/lib/libifcutils_mtk.so"):
            (runtime / gone).unlink(missing_ok=True)
        subprocess.run([sys.executable, "-I", str(TREE / "tools/lpsuper.py"), "extract", str(SUPER), "vendor",
                        str(self.work / "vendor.img")], check=True, capture_output=True, timeout=300)
        done = subprocess.run([sys.executable, "-I", str(TREE / "tools/extract-stock-thermal.py")], capture_output=True,
                              text=True, timeout=300, env=dict(os.environ, FLIP_ANDROID_RT=str(runtime),
                                                               FLIP_STOCK_VENDOR=str(self.work / "vendor.img"),
                                                               FLIP_STOCK_SYSTEM=str(self.work / "no-system.img")))
        self.assertEqual(done.returncode, 0, done.stderr)
        header = subprocess.run(["readelf", "-hld", str(runtime / "vendor/bin/thermal")], capture_output=True,
                                text=True, check=True).stdout
        for fact in ("DYN", "Machine:                           ARM", "[Requesting program interpreter: /system/bin/linker]",
                     "Shared library: [libifcutils_mtk.so]"):
            self.assertIn(fact, header)
        self.assertTrue(os.access(runtime / "vendor/bin/thermal", os.X_OK))
        result = run_check(runtime)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_dlopen_library(self):
        runtime = self.copy()
        (runtime / "vendor/lib/libmtk-ril.so").unlink()
        self.refused(runtime, "missing radio: /vendor/lib/libmtk-ril.so")

    def test_cut_short_library(self):
        runtime = self.copy()
        library = runtime / "vendor/lib/libmtkcutils.so"
        library.write_bytes(library.read_bytes()[:library.stat().st_size // 2])
        self.refused(runtime, "damaged /vendor/lib/libmtkcutils.so")

    def test_executable_without_execute_permission(self):
        runtime = self.copy()
        (runtime / "vendor/bin/gsm0710muxd").chmod(0o644)
        self.refused(runtime, "not executable: radio: /vendor/bin/gsm0710muxd")

    def test_compiled_preload_is_required_only_after_the_build(self):
        runtime = self.copy()
        (runtime / "system/lib/libpropshim.so").unlink()
        self.refused(runtime, "missing properties: libpropshim.so")
        self.assertEqual(run_check("--extracted", runtime).returncode, 0)

    def test_silent_or_absent_readelf_is_never_a_pass(self):
        runtime = self.copy()
        fake = self.work / "fake-bin"
        fake.mkdir()
        (fake / "readelf").write_text("#!/bin/sh\nexit 0\n")
        (fake / "readelf").chmod(0o755)
        env = dict(os.environ, PATH=f"{fake}{os.pathsep}{os.environ.get('PATH', '')}")
        self.refused(runtime, "damaged /vendor/bin/gsm0710muxd", env=env)
        bare = path_without(self.work / "bare-bin", "readelf", "arm-linux-gnueabihf-readelf", "llvm-readelf")
        result = run_check(runtime, env=dict(os.environ, PATH=bare))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("readelf not found", result.stderr)

    def test_configure_rootfs_refuses_before_touching_the_rootfs(self):
        if os.geteuid() == 0:
            self.skipTest("runs configure-rootfs.sh only as an unprivileged user")
        repo = self.work / "repo"
        for name in ("build/configure-rootfs.sh", "build/provision-rootfs-access.py", "tools/extract-alert-tones.py",
                     "tools/extract-ui-tones.py", "tools/extract-charger-images.py", "tools/extract-regulatory.py",
                     "tools/platform/android-rt/android-rt-check.py"):
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(TREE / name if (TREE / name).exists() else ROOT / name, repo / name)
        shutil.copytree(RUNTIME, repo / "build/android-rt", symlinks=True)
        (repo / "build/android-rt/vendor/lib/libmtkcutils.so").unlink()
        rootfs = self.work / "rootfs"
        for directory in ("sbin", "etc/ssh/sshd_config.d", "root"):
            (rootfs / directory).mkdir(parents=True)
        (rootfs / "sbin/init").write_text("#!/bin/sh\n")
        (rootfs / "sbin/init").chmod(0o755)
        (rootfs / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/bash\n")
        (rootfs / "etc/shadow").write_text("root:*:20000:0:99999:7:::\n")
        (rootfs / "etc/ssh/sshd_config").write_text("Include /etc/ssh/sshd_config.d/*.conf\n")
        before = manifest(rootfs)
        env = dict(os.environ, FLIP_NO_REMOTE_ACCESS="1", HOME=str(self.work))
        env.pop("FLIP_ROOT_AUTHORIZED_KEYS", None)
        result = subprocess.run(["bash", str(repo / "build/configure-rootfs.sh"), str(rootfs)], capture_output=True,
                                text=True, env=env, timeout=120)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing libmtkcutils.so", result.stderr)
        self.assertEqual(manifest(rootfs), before)


class ExtractorAdmission(unittest.TestCase):
    def test_a_super_without_its_logo_does_not_admit_the_extractor_tests(self):
        with tempfile.TemporaryDirectory() as d:
            super_image, logo = Path(d) / "super.img", Path(d) / "logo.img"
            super_image.write_bytes(b"super")
            self.assertEqual(extractor_inputs(super_image, logo, True), [f"stock logo {logo}"])
            logo.write_bytes(b"logo")
            self.assertEqual(extractor_inputs(super_image, logo, True), [])
            self.assertEqual(extractor_inputs(super_image, logo, False), ["a built runtime"])


@unittest.skipIf(EXTRACTOR_MISSING, "needs " + ", ".join(EXTRACTOR_MISSING))
class Extractor(Fixture):
    """build/extract-android-rt.sh against the real super, from a private copy of the scripts."""
    SCRIPTS = ("build/extract-android-rt.sh", "build/extract-radio-rt.py",
               "build/rootfs-overlay/usr/share/flip/models/shared-exclude.txt", "tools/lpsuper.py",
               "tools/extract-alert-tones.py", "tools/extract-ui-tones.py", "tools/extract-charger-images.py", "tools/extract-regulatory.py",
               "tools/extract-stock-audio.py",
               "tools/extract-stock-thermal.py", "tools/extract-stock-camera.py",
               "tools/platform/android-rt/android-rt-check.py",
               # every other family's own data (FLIP_MODEL_DUMPS: their stock supers; tools/platform/multi-model)
               "tools/platform/multi-model/model-data.py", "tools/platform/multi-model/sources.tsv",
               "tools/platform/multi-model/overlays.sha256")

    def setUp(self):
        super().setUp()
        self.repo = self.work / "repo"
        for name in self.SCRIPTS:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(TREE / name if (TREE / name).exists() else ROOT / name, self.repo / name)
        self.runtime = self.repo / "build/android-rt"
        shutil.copytree(RUNTIME, self.runtime, symlinks=True)
        (self.runtime / "previous-marker").write_text("previous")
        self.before = manifest(self.runtime)

    def extract(self, path=None):
        env = dict(os.environ, TMPDIR=str(self.work))
        env.pop("FLIP_ANDROID_RT", None)
        if path:
            env["PATH"] = path
        return subprocess.run(["bash", str(self.repo / "build/extract-android-rt.sh"), str(SUPER), str(LOGO)],
                              capture_output=True, text=True, env=env, timeout=600)

    def assert_previous_runtime_kept(self, result, *expected):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        for text in expected:
            self.assertIn(text, result.stderr)
        self.assertEqual(manifest(self.runtime), self.before)
        self.assertEqual(sorted(p.name for p in (self.repo / "build").iterdir()),
                         ["android-rt", "extract-android-rt.sh", "extract-radio-rt.py", "rootfs-overlay"])

    def fake(self, name, script):
        directory = self.work / "fake-bin"
        directory.mkdir(exist_ok=True)
        (directory / name).write_text(script)
        (directory / name).chmod(0o755)
        return f"{directory}{os.pathsep}{os.environ.get('PATH', '')}"

    def test_host_without_ffmpeg_is_refused_before_anything(self):
        result = self.extract(path_without(self.work / "bare-bin", "ffmpeg"))
        self.assert_previous_runtime_kept(result, "missing host tools: ffmpeg")

    def test_failing_ffmpeg_keeps_the_previous_runtime(self):
        self.assert_previous_runtime_kept(self.extract(self.fake("ffmpeg", "#!/bin/sh\nexit 1\n")))

    def test_super_without_a_library_never_replaces_the_runtime(self):
        debugfs = shutil.which("debugfs") or "/usr/sbin/debugfs"
        shim = f'#!/bin/sh\ncase "$*" in *libmtkcutils.so*) exit 0;; esac\nexec {debugfs} "$@"\n'
        self.assert_previous_runtime_kept(self.extract(self.fake("debugfs", shim)), "libmtkcutils.so")

    def test_complete_extraction_replaces_the_runtime(self):
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.runtime / "previous-marker").exists())
        self.assertEqual(self.runtime.stat().st_mode & 0o777, 0o755)
        self.assertEqual(sorted(p.name for p in (self.repo / "build").iterdir()),
                         ["android-rt", "extract-android-rt.sh", "extract-radio-rt.py", "rootfs-overlay"])
        check = run_check("--extracted", self.runtime)
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertEqual((self.runtime / "models/base").read_text(), "4058G\n")
        for family in ("4058R", "4058E", "4058L", "T408DL"):
            self.assertTrue((self.runtime / f"models/{family}/vendor/lib/libmtk-ril.so").is_file(), family)


if __name__ == "__main__":
    unittest.main()
