#!/usr/bin/env python3
"""Host-only refusal controls for this one fixture's package/entry boundary."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("durable_phone_packager", HERE / "check.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


class Packaging(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="sqlite-durable-host-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        package.stage(self.directory)
        self.data = self.directory / "data"
        self.data.mkdir(mode=0o700)

    def invoke(self, *arguments, root=True):
        env = os.environ.copy()
        env.pop("CAL_TEST_TMPDIR", None)
        if root:
            env["CAL_TEST_TMPDIR"] = str(self.data)
        return subprocess.run([sys.executable, "-B", str(self.directory / "sqlite-durable-acceptance"), *arguments],
                              capture_output=True, text=True, env=env, timeout=30)

    def refused(self, result, reason):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stderr)
        self.assertNotIn("SQLITE_DURABLE_ACCEPTANCE", result.stdout)

    def test_missing_data_root(self):
        self.refused(self.invoke("--host", root=False), "CAL_TEST_TMPDIR is required")
        self.assertEqual(list(self.data.iterdir()), [])

    def test_phone_mode_refuses_host_data(self):
        self.refused(self.invoke(), "phone fixture requires uid10100")
        self.assertEqual(list(self.data.iterdir()), [])

    def test_nonempty_data_is_never_cleaned_or_used(self):
        marker = self.data / "keep"
        marker.write_text("synthetic untouched marker")
        self.refused(self.invoke("--host"), "owned by this uid and empty")
        self.assertEqual(marker.read_text(), "synthetic untouched marker")
        self.assertEqual(list(self.data.iterdir()), [marker])

    def test_changed_snapshot_is_refused_before_open(self):
        path = self.directory / "message_store.py"
        path.write_bytes(path.read_bytes() + b"\n# synthetic mismatch\n")
        self.refused(self.invoke("--host"), "staged source closure does not match")
        self.assertEqual(list(self.data.iterdir()), [])

    def test_native_mode_requires_checked_interposer(self):
        self.refused(self.invoke("--host", "--native"), "hash-checked staged interposer")
        self.assertEqual(list(self.data.iterdir()), [])

    def test_controller_requires_explicit_execution_mode(self):
        output = self.directory / "never-created.json"
        result = subprocess.run([sys.executable, "-B", str(HERE / "check.py"), "--output", str(output)],
                                capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("one of the arguments --host --run is required", result.stderr)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
