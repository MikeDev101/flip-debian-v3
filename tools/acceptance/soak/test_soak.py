#!/usr/bin/env python3
"""report.py judges a soak run: each defect it exists for is planted in synthetic samples and must FAIL; a clean
run must pass. The sampler's output format is exercised for real by running sample.sh on this host."""
import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("soak_report", HERE / "report.py")
report = importlib.util.module_from_spec(spec); spec.loader.exec_module(report)


def sample(epoch, uptime, avail=500000, procs=None, files=None):
    procs = procs if procs is not None else {100: (500, 4000, 12, "flip-ui"), 200: (600, 3000, 9, "flip-rild")}
    files = files if files is not None else {"/var/log/android-shim.log": 1000000, "/run/flip-modem.events": 100000}
    lines = ["T %d %.2f" % (epoch, uptime), "M 900000 %d" % avail]
    lines += ["P %d %d %d %d %s" % (pid, start, rss, fds, comm) for pid, (start, rss, fds, comm) in procs.items()]
    lines += ["F %d %s" % (size, path) for path, size in files.items()]
    return "\n".join(lines) + "\n"


def statuses(text):
    return {item: status for status, item, _ in report.judge(report.parse(text))}


class Report(unittest.TestCase):
    def test_clean_run_passes(self):
        got = statuses(sample(0, 600) + sample(3600, 4200) + "E 3600\n")
        self.assertEqual({k: v for k, v in got.items() if k != "window"},
                         {"no-reboot": "PASS", "no-restarts": "PASS", "no-growth": "PASS", "mem-available": "PASS",
                          "logs-bounded": "PASS"})

    def test_each_defect_fails(self):
        base = sample(0, 600)
        cases = {
            "no-reboot": sample(3600, 30),
            "no-restarts": sample(3600, 4200, procs={101: (900, 4000, 12, "flip-ui"), 200: (600, 3000, 9, "flip-rild")}),
            "no-growth": sample(3600, 4200, procs={100: (500, 9000, 12, "flip-ui"), 200: (600, 3000, 9, "flip-rild")}),
            "mem-available": sample(3600, 4200, avail=400000),
            "logs-bounded": sample(3600, 4200, files={"/var/log/android-shim.log": 3000000,
                                                      "/run/flip-modem.events": 100000}),
        }
        for item, later in cases.items():
            with self.subTest(item):
                self.assertEqual(statuses(base + later)[item], "FAIL")
        fds = sample(3600, 4200, procs={100: (500, 4000, 40, "flip-ui"), 200: (600, 3000, 9, "flip-rild")})
        self.assertEqual(statuses(base + fds)["no-growth"], "FAIL")
        grow = sample(3600, 4200, files={"/var/log/android-shim.log": 1000000, "/run/flip-modem.events": 100000,
                                         "/var/log/new-writer.log": 600 * 1024})
        self.assertEqual(statuses(base + grow)["logs-bounded"], "FAIL")       # an unbounded writer is caught
        props = sample(3600, 4200, files={"/var/log/android-shim.log": 1000000, "/run/flip-modem.events": 100000,
                                          "/run/android-props": 70 * 1024})
        self.assertEqual(statuses(base + props)["logs-bounded"], "FAIL")      # the property store past 64 KiB (M1-12)

    def test_transient_process_is_not_a_restart(self):
        later = sample(3600, 4200, procs={200: (600, 3000, 9, "flip-rild")})
        self.assertEqual(statuses(sample(0, 600) + later)["no-restarts"], "PASS")

    def test_a_new_process_at_every_sample_is_transient_but_a_restart_still_fails(self):
        def run(*sleeps):
            return "".join(sample(3600 * i, 600 + 3600 * i, procs={100: (500, 4000, 12, "flip-ui"),
                                                                    pid: (start, 100, 3, "sleep")})
                           for i, (pid, start) in enumerate(sleeps))
        self.assertEqual(statuses(run((10, 1), (11, 2), (12, 3)))["no-restarts"], "PASS")   # flip-deadman's sleep 60
        restarted = (sample(0, 600) + sample(3600, 4200) +
                     sample(7200, 7800, procs={101: (900, 4000, 12, "flip-ui"), 200: (600, 3000, 9, "flip-rild")}))
        self.assertEqual(statuses(restarted)["no-restarts"], "FAIL")             # persisted, then a new one

    def test_sampler_output_parses(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, "s.txt")
            subprocess.run(["sh", str(HERE / "sample.sh"), str(out), "0", "2"], check=True, timeout=120)
            samples = report.parse(out.read_text())
            self.assertEqual(len(samples), 2)
            self.assertIn(os.getpid(), samples[0]["procs"])
            self.assertTrue(out.read_text().rstrip().splitlines()[-1].startswith("E "))
            self.assertEqual(statuses(out.read_text())["no-reboot"], "PASS")


if __name__ == "__main__":
    unittest.main()
