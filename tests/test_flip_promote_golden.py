"""tools/flip-promote-golden.py and tools/install/phone_steps.py on the host: the image's room before the stage-1 root,
which drift findings refuse, and that a reboot into a root commits that boot (the watchdog reboots an uncommitted
boot after 600 s, golden too). The phone steps run on the phone (docs/platform/golden-promotion.md)."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/install"))
import phone_steps  # noqa: E402
spec = importlib.util.spec_from_file_location("flip_promote_golden", ROOT / "tools/flip-promote-golden.py")
promote = importlib.util.module_from_spec(spec); spec.loader.exec_module(promote)

SUPER = 2048 * 2048                                     # a 2 GiB super, in 512-byte sectors

# A stand-in for tools/flip: "reboot" moves to the next boot (a new boot id; the root the attempt count picks, as
# build/initramfs/init does: 1-3 main, 4-6 golden); "commit" logs and answers like flip-commit.
FAKE = textwrap.dedent("""\
    #!/bin/sh
    S=$FAKE_STATE
    case "$1" in
    reboot) n=$(( $(cat $S/attempts) + 1 )); echo $n > $S/attempts; echo $(( $(cat $S/boot) + 1 )) > $S/boot
            if [ $n -le 3 ]; then echo main > $S/root; else echo golden > $S/root; fi
            echo reboot >> $S/log ;;
    commit) echo 0 > $S/attempts; echo commit-$(cat $S/root) >> $S/log; echo "committed: root=$(cat $S/root)" ;;
    ssh) case "$2" in
         "cat /proc/sys/kernel/random/boot_id") cat $S/boot ;;
         "cat /run/flip-root") cat $S/root ;;
         "echo "*" > /state/attempts && sync") set -- $2; echo $2 > $S/attempts ;;
         *) echo "unexpected: $2" >&2; exit 9 ;;
         esac ;;
    esac
""")


class Room(unittest.TestCase):
    def test_the_image_ends_before_the_stage1_root(self):
        self.assertTrue(promote.fits(1 << 30, SUPER))                          # 1024 MiB of 1612
        self.assertTrue(promote.fits(1612 << 20, SUPER))                       # exactly up to it
        self.assertFalse(promote.fits((1612 << 20) + 1, SUPER))                # one byte into it
        self.assertFalse(promote.fits(1 << 30, 0))                             # super not read


class BuiltFromHead(unittest.TestCase):
    def test_the_uuid_is_build_alls(self):
        # build/make-images.sh's ext4() (build-all.sh and assemble.sh run it): seed = sha256("label:rev:epoch"), laid out as a version-4 UUID; run its own lines
        script = (ROOT / "build/make-images.sh").read_text()
        lines = [l.strip() for l in script.splitlines() if "seed=$(printf" in l or "-U \"${seed" in l]
        self.assertEqual(len(lines), 2, "make-images.sh's UUID lines changed: update expected_uuid")
        shell = ('seed=$(printf "%s:%s:%s" flip-root abc123 1700000000 | sha256sum | cut -d" " -f1); '
                 'echo "${seed:0:8}-${seed:8:4}-4${seed:13:3}-8${seed:17:3}-${seed:20:12}"')
        want = subprocess.run(["bash", "-c", shell], capture_output=True, text=True).stdout.strip()
        self.assertEqual(promote.expected_uuid("flip-root", "abc123", "1700000000"), want)


class Drift(unittest.TestCase):
    def test_files_refuse_partitions_do_not(self):
        self.assertEqual(promote.drift_refusals({"partition": [["recovery", "differs"]], "match": [["a", ""]]}), [])
        found = promote.drift_refusals({"differs": [["/usr/local/bin/flip-ui", ""]], "unknown": [["/etc/x", ""]],
                                        "package-extra": [["vim", ""]]})
        self.assertEqual(found, ["differs /usr/local/bin/flip-ui", "unknown /etc/x", "package-extra vim"])

    def test_every_drift_kind_is_known(self):
        spec = importlib.util.spec_from_file_location("drift", ROOT / "tools/acceptance/phone-drift/drift.py")
        drift = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "argv", ["drift.py"]):
            spec.loader.exec_module(drift)
        self.assertEqual(set(promote.FILE_DRIFT) | {"partition"}, set(drift.DRIFT))


class RebootCommits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        for name, value in (("attempts", "0"), ("boot", "1"), ("root", "main")):
            (self.state / name).write_text(value + "\n")
        fake = self.state / "flip"; fake.write_text(FAKE); fake.chmod(0o755)
        self.enterContext(mock.patch.dict(os.environ, FAKE_STATE=str(self.state)))
        self.enterContext(mock.patch.object(phone_steps, "FLIP", fake))
        self.enterContext(mock.patch.object(phone_steps.time, "sleep", lambda s: None))

    def log(self):
        return (self.state / "log").read_text().split()

    def test_golden_then_main_each_committed(self):
        self.assertIn("root=golden", phone_steps.reboot_and_wait("golden", attempts=phone_steps.MAIN_LIMIT))
        self.assertEqual(self.log(), ["reboot", "commit-golden"])             # committed at once, not left to the watchdog
        self.assertIn("root=main", phone_steps.reboot_and_wait("main", attempts=0))
        self.assertEqual(self.log(), ["reboot", "commit-golden", "reboot", "commit-main"])

    def test_the_wrong_root_is_never_committed(self):
        with self.assertRaises(phone_steps.Stop):
            phone_steps.reboot_and_wait("golden", attempts=0)                  # attempt 1 boots main
        self.assertEqual(self.log(), ["reboot"])


if __name__ == "__main__":
    unittest.main()
