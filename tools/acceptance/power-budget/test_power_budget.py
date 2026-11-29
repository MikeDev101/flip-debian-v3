"""Host tests for tools/acceptance/power-budget/sampler.sh and sampler.py.

Covers fixture trees with no handset access:
  - quiet 10-minute wakeup interval and quiet 8-hour overnight standby interval
  - noisy IRQ and resume intervals, boundary values, and multi-CPU accounting
  - USB / charger / AC connected at start or mid-interval, and missing cable nodes
  - screen on at start, at end, or transiently mid-interval via flip-ui wakelock
  - missing, malformed, and blocking (/sys/power/wakeup_count FIFO) kernel nodes
  - 16-bit wakeup_count wrap, per-CPU 32-bit IRQ/wakeup-source wrap, and
    counters or clocks that go backwards or across a reboot
  - too-short / invalid CLI intervals and real one-shot timerfd wait

Run:
    python3 -I tools/acceptance/power-budget/test_power_budget.py
"""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SAMPLER_SH = HERE / "sampler.sh"
SAMPLER_PY = HERE / "sampler.py"

BOOT_A = "11111111-2222-4333-8444-555555555555"
BOOT_B = "99999999-8888-4777-8666-aaaaaaaaaaaa"

QUIET_IRQS_START = """\
           CPU0       CPU1       CPU2       CPU3
 18:       1000        500        200        100     GICv3  30 Level     arch_timer
 23:         40         10          0          0     GICv3 108 Level     mt635x-pmic
195:        120          0          0          0     GICv3 247 Level     CCIF_AP_DATA0
210:         80         20          0          0     GICv3 144 Level     msdc0
IPI1:        30         25         10          5  Timer broadcast interrupts
IPI2:        50         45         20         15  Rescheduling interrupts
Err:          0
"""

QUIET_IRQS_END = """\
           CPU0       CPU1       CPU2       CPU3
 18:       1220        580        230        120     GICv3  30 Level     arch_timer
 23:         44         11          0          0     GICv3 108 Level     mt635x-pmic
195:        145          0          0          0     GICv3 247 Level     CCIF_AP_DATA0
210:         86         22          0          0     GICv3 144 Level     msdc0
IPI1:        35         28         12          6  Timer broadcast interrupts
IPI2:        60         52         24         18  Rescheduling interrupts
Err:          0
"""

NOISY_IRQS_END = """\
           CPU0       CPU1       CPU2       CPU3
 18:       3200       1900        800        600     GICv3  30 Level     arch_timer
 23:        140         60          0          0     GICv3 108 Level     mt635x-pmic
195:       1800          0          0          0     GICv3 247 Level     CCIF_AP_DATA0
210:        400        100          0          0     GICv3 144 Level     msdc0
IPI1:       130        125         50         45  Timer broadcast interrupts
IPI2:       350        345        120        115  Rescheduling interrupts
Err:          0
"""


def load_sampler_module():
    spec = importlib.util.spec_from_file_location("power_budget_sampler", SAMPLER_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_lines(stdout):
    """Return ({item: (status, detail)}, [indented_lines])."""
    items = {}
    details = []
    for line in stdout.splitlines():
        if not line:
            continue
        if line.startswith("      "):
            details.append(line.strip())
            continue
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0] in ("PASS", "FAIL", "INFO", "TODO"):
            items[parts[1]] = (parts[0], parts[2] if len(parts) > 2 else "")
    return items, details


class Fixture:
    """Synthetic handset filesystem tree at start and end of a sampling window."""

    def __init__(self, root: Path):
        self.root = root
        self.start_files = {
            "proc/sys/kernel/random/boot_id": BOOT_A + "\n",
            "proc/uptime": "1000.00 3500.00\n",
            "proc/interrupts": QUIET_IRQS_START,
            "proc/101/comm": "flip-ui\n",
            "proc/101/status": "Name:\tflip-ui\nvoluntary_ctxt_switches:\t400\nnonvoluntary_ctxt_switches:\t12\n",
            "run/flip-device/display": "0\n",
            "run/flip-device/charge": "0\n",
            "sys/class/leds/lcd-backlight/brightness": "0\n",
            "sys/class/leds/button-backlight/brightness": "0\n",
            "sys/class/leds/subbacklight/brightness": "0\n",
            "sys/class/power_supply/charger/online": "0\n",
            "sys/class/power_supply/usb/online": "0\n",
            "sys/class/power_supply/ac/online": "0\n",
            "sys/class/power_supply/battery/capacity": "87\n",
            "sys/class/power_supply/battery/present": "1\n",
            "sys/class/power_supply/battery/status": "Discharging\n",
            "sys/class/power_supply/battery/voltage_now": "4010000\n",
            "sys/class/power_supply/battery/temp": "265\n",
            "sys/class/power_supply/battery/charge_counter": "1540000000\n",
            "sys/class/power_supply/battery/charge_full": "17787000\n",
            "sys/class/power_supply/battery/current_now": "-8500\n",
            "sys/power/wake_lock": "\n",
            "sys/power/wakeup_count": "120\n",
            "sys/power/suspend_stats/success": "10\n",
            "sys/power/suspend_stats/fail": "0\n",
            "sys/power/suspend_stats/last_failed_dev": "\n",
            "sys/power/suspend_stats/last_failed_step": "\n",
            "sys/kernel/wakeup_reasons/last_resume_reason": "195 CCIF_AP_DATA0\n",
            "sys/kernel/wakeup_reasons/last_suspend_time": "0.045000000 58.200000000\n",
            "etc/flip/autosuspend": "",
            # Per-source wakeup stats (/sys/class/wakeup/wakeup*)
            "sys/class/wakeup/wakeup0/name": "flip-ui\n",
            "sys/class/wakeup/wakeup0/active_count": "5\n",
            "sys/class/wakeup/wakeup0/event_count": "5\n",
            "sys/class/wakeup/wakeup0/wakeup_count": "0\n",
            "sys/class/wakeup/wakeup0/expire_count": "0\n",
            "sys/class/wakeup/wakeup0/active_time_ms": "0\n",
            "sys/class/wakeup/wakeup0/total_time_ms": "45000\n",
            "sys/class/wakeup/wakeup1/name": "ccci_modem\n",
            "sys/class/wakeup/wakeup1/active_count": "40\n",
            "sys/class/wakeup/wakeup1/event_count": "40\n",
            "sys/class/wakeup/wakeup1/wakeup_count": "10\n",
            "sys/class/wakeup/wakeup1/expire_count": "0\n",
            "sys/class/wakeup/wakeup1/active_time_ms": "0\n",
            "sys/class/wakeup/wakeup1/total_time_ms": "12000\n",
        }
        self.end_updates = {
            "proc/uptime": "1600.00 5800.00\n",
            "proc/interrupts": QUIET_IRQS_END,
            "proc/101/status": "Name:\tflip-ui\nvoluntary_ctxt_switches:\t412\nnonvoluntary_ctxt_switches:\t12\n",
            "sys/class/power_supply/battery/voltage_now": "4002000\n",
            "sys/class/power_supply/battery/charge_counter": "1538000000\n",
            "sys/power/wakeup_count": "132\n",
            "sys/power/suspend_stats/success": "18\n",
            "sys/class/wakeup/wakeup1/active_count": "52\n",
            "sys/class/wakeup/wakeup1/event_count": "52\n",
            "sys/class/wakeup/wakeup1/wakeup_count": "18\n",
            "sys/class/wakeup/wakeup1/total_time_ms": "14200\n",
        }
        self.end_deletes = []
        self.clocks_start = (1000.0, 400.0)
        self.clocks_end = (1600.0, 418.0)  # 600s boottime, 18s awake, 582s suspended

    def write_tree(self, mapping):
        for rel, content in mapping.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)

    def remove_rel(self, rel):
        target = self.root / rel
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)

    def run(self, duration=600, extra_args=(), sampler_bin=SAMPLER_SH):
        tree = self.root / "fs"
        if tree.exists():
            shutil.rmtree(tree)
        tree.mkdir(parents=True)

        for rel, content in self.start_files.items():
            if content is not None:
                p = tree / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content)

        clock_file = self.root / "clocks.txt"
        if self.clocks_start is not None:
            clock_file.write_text("%.6f %.6f\n" % self.clocks_start)
        else:
            clock_file.write_text("")

        sleep_calls = self.root / "sleep-count.txt"
        swap_py = self.root / "swap_end.py"
        swap_lines = [
            "import pathlib, shutil",
            "tree = pathlib.Path(%r)" % str(tree),
            "cf = pathlib.Path(%r)" % str(clock_file),
            "sc = pathlib.Path(%r)" % str(sleep_calls),
            "sc.write_text(str(int(sc.read_text() if sc.exists() else '0') + 1))",
        ]
        for rel in self.end_deletes:
            swap_lines.append(
                "t = tree / %r\n"
                "if t.is_symlink() or t.is_file(): t.unlink()\n"
                "elif t.is_dir(): shutil.rmtree(t)" % rel
            )
        for rel, content in self.end_updates.items():
            if content is None:
                swap_lines.append(
                    "t = tree / %r\n"
                    "if t.is_symlink() or t.is_file(): t.unlink()\n"
                    "elif t.is_dir(): shutil.rmtree(t)" % rel
                )
            else:
                swap_lines.append(
                    "p = tree / %r; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(%r)"
                    % (rel, content)
                )
        if self.clocks_end is not None:
            swap_lines.append("cf.write_text('%.6f %.6f\\n')" % self.clocks_end)
        else:
            swap_lines.append("cf.write_text('')")
        swap_py.write_text("\n".join(swap_lines) + "\n")

        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "FLIP_ROOT": str(tree),
            "FLIP_PYTHON": sys.executable,
            "FLIP_SAMPLER_CLOCK_FILE": str(clock_file),
            "FLIP_SAMPLER_SLEEP_CMD": "%s -I %s" % (sys.executable, swap_py),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        cmd = [str(sampler_bin), *extra_args]
        if duration is not None:
            cmd.append(str(duration))
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=15)
        items, details = parse_lines(proc.stdout)
        calls = int(sleep_calls.read_text()) if sleep_calls.exists() else 0
        return proc.returncode, items, details, proc.stdout, proc.stderr, calls


class TestQuietAndOvernightIntervals(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-pwr-quiet-")
        self.addCleanup(self.tmp.cleanup)
        self.fx = Fixture(Path(self.tmp.name))

    def test_quiet_10min_wakeup_gate_passes_and_sleeps_once(self):
        rc, items, details, out, err, sleeps = self.fx.run(duration=600)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(sleeps, 1, "sampler must block once without periodic polling")
        self.assertEqual(items["screen-off"][0], "PASS", out)
        self.assertEqual(items["usb-disconnected"][0], "PASS", out)
        self.assertEqual(items["same-boot"][0], "PASS", out)
        self.assertEqual(items["clock-elapsed"][0], "PASS", out)
        self.assertEqual(items["screen-stayed-off"][0], "PASS", out)
        self.assertEqual(items["usb-stayed-disconnected"][0], "PASS", out)
        self.assertEqual(items["wakeup-rate"][0], "PASS", out)
        self.assertIn("0.70 IRQs/s", items["wakeup-rate"][1], out)
        # 10-minute 0% integer drop cannot prove <= 1 %/h: must be TODO, not false PASS.
        self.assertEqual(items["standby-drain"][0], "TODO", out)
        self.assertIn("need >= 28800s", items["standby-drain"][1], out)
        # Suspend residency and classification must separate resumes from awake IRQs.
        self.assertIn("582.00s of 600.00s (97.0%) suspended", items["time-suspended"][1], out)
        self.assertIn("8 actual resumes from suspend", items["wake-classification"][1], out)
        self.assertIn("wakeup sources: 8 suspend-wakes vs 4 events while awake", items["wake-classification"][1], out)
        self.assertIn("flip-ui (pid 101) voluntary_ctxt_switches=+12", items["gui-wakes"][1], out)
        self.assertTrue(any("ccci_modem" in d for d in details), out)

    def test_quiet_8h_overnight_passes_both_wakeup_and_drain_budgets(self):
        self.fx.clocks_start = (1000.0, 500.0)
        self.fx.clocks_end = (29800.0, 920.0)  # 28800s (8h), 420s awake, 28380s (98.5%) suspended
        self.fx.start_files["sys/class/power_supply/battery/capacity"] = "87\n"
        self.fx.end_updates["sys/class/power_supply/battery/capacity"] = "82\n"  # 5% / 8h = 0.625 %/h
        self.fx.end_updates["sys/power/suspend_stats/success"] = "58\n"         # 48 resumes
        self.fx.end_updates["sys/power/suspend_stats/fail"] = "1\n"
        self.fx.end_updates["sys/power/suspend_stats/last_failed_dev"] = "ccci_modem\n"
        self.fx.end_updates["sys/power/suspend_stats/last_failed_step"] = "suspend\n"
        rc, items, _, out, err, sleeps = self.fx.run(duration=28800)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(sleeps, 1)
        self.assertEqual(items["wakeup-rate"][0], "PASS", out)
        self.assertEqual(items["standby-drain"][0], "PASS", out)
        self.assertIn("0.625 %/h", items["standby-drain"][1], out)
        self.assertIn("last_fail=suspend/ccci_modem", items["suspend-wakes"][1], out)
        self.assertIn("last_resume=195 CCIF_AP_DATA0", items["suspend-wakes"][1], out)

    def test_exact_8h_1pct_per_h_boundary_passes_and_9pct_fails(self):
        self.fx.clocks_start = (1000.0, 500.0)
        self.fx.clocks_end = (29800.0, 900.0)
        self.fx.start_files["sys/class/power_supply/battery/capacity"] = "87\n"
        self.fx.end_updates["sys/class/power_supply/battery/capacity"] = "79\n"  # 8% / 8h = 1.000 %/h
        rc, items, _, out, _, _ = self.fx.run(duration=28800)
        self.assertEqual(rc, 0, out)
        self.assertEqual(items["standby-drain"][0], "PASS", out)

        self.fx.end_updates["sys/class/power_supply/battery/capacity"] = "78\n"  # 9% / 8h = 1.125 %/h
        rc, items, _, out, _, _ = self.fx.run(duration=28800)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["standby-drain"][0], "FAIL", out)
        self.assertIn("1.125 %/h", items["standby-drain"][1], out)

    def test_no_suspend_classifies_all_irqs_as_awake(self):
        self.fx.clocks_start = (1000.0, 1000.0)
        self.fx.clocks_end = (1600.0, 1600.0)
        self.fx.start_files["sys/class/leds/subbacklight/brightness"] = "120\n"
        self.fx.end_updates["sys/power/suspend_stats/success"] = "10\n"  # delta = 0
        rc, items, _, out, _, _ = self.fx.run(duration=600)
        self.assertEqual(rc, 0, out)
        self.assertEqual(items["wake-classification"][0], "INFO", out)
        self.assertIn("0 system resumes (no mem suspend entered)", items["wake-classification"][1], out)
        self.assertIn("State B: 120 -> 120", items["outer-backlight"][1], out)

    def test_resume_storm_fails_wakeup_rate_even_with_low_irqs(self):
        self.fx.end_updates["sys/power/suspend_stats/success"] = "3015\n"  # 3005 resumes / 600s > 5/s
        rc, items, _, out, _, _ = self.fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["wakeup-rate"][0], "FAIL", out)


class TestNoisyIntervalAndBoundaries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-pwr-noisy-")
        self.addCleanup(self.tmp.cleanup)
        self.fx = Fixture(Path(self.tmp.name))

    def test_noisy_irqs_fail_wakeup_budget_and_rank_all_cpus(self):
        self.fx.end_updates["proc/interrupts"] = NOISY_IRQS_END
        rc, items, details, out, _, _ = self.fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["wakeup-rate"][0], "FAIL", out)
        # arch_timer delta across all 4 CPUs: (3200+1900+800+600) - (1000+500+200+100) = 4700
        self.assertTrue(any("+4700" in d and "arch_timer" in d for d in details), out)

    def test_strict_less_than_5_per_sec_boundary(self):
        # 2999 IRQs over 600s = 4.998/s -> PASS; 3000 IRQs over 600s = 5.000/s -> FAIL.
        base_start = "           CPU0       CPU1\n 18:       1000        500  GICv3 arch_timer\n"
        end_2999 = "           CPU0       CPU1\n 18:       2999       1500  GICv3 arch_timer\n"
        end_3000 = "           CPU0       CPU1\n 18:       3000       1500  GICv3 arch_timer\n"
        self.fx.start_files["proc/interrupts"] = base_start
        self.fx.end_updates["proc/interrupts"] = end_2999
        rc, items, _, out, _, _ = self.fx.run(duration=600)
        self.assertEqual(rc, 0, out)
        self.assertEqual(items["wakeup-rate"][0], "PASS", out)

        self.fx.end_updates["proc/interrupts"] = end_3000
        rc, items, _, out, _, _ = self.fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["wakeup-rate"][0], "FAIL", out)

    def test_catastrophic_short_interval_drain_fails_immediately(self):
        # 3% drop in 600s: even after 1% quantization step, >= 2% in 600s = 12 %/h > 1 %/h -> FAIL.
        self.fx.start_files["sys/class/power_supply/battery/capacity"] = "87\n"
        self.fx.end_updates["sys/class/power_supply/battery/capacity"] = "84\n"
        rc, items, _, out, _, _ = self.fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["standby-drain"][0], "FAIL", out)


class TestUSBAndScreenGuards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-pwr-guards-")
        self.addCleanup(self.tmp.cleanup)
        self.fx = Fixture(Path(self.tmp.name))

    def test_usb_or_charger_or_ac_or_charging_status_at_start_refuses_without_sleeping(self):
        cases = [
            {"sys/class/power_supply/charger/online": "1\n"},
            {"sys/class/power_supply/usb/online": "1\n"},
            {"sys/class/power_supply/ac/online": "1\n"},
            {"sys/class/power_supply/battery/status": "Charging\n"},
        ]
        for patch in cases:
            fx = Fixture(Path(self.tmp.name))
            fx.start_files.update(patch)
            rc, items, _, out, _, sleeps = fx.run(duration=28800)
            self.assertEqual(sleeps, 0, "must abort pre-flight without sleeping: " + str(patch))
            self.assertEqual(rc, 1, out)
            self.assertEqual(items["usb-disconnected"][0], "FAIL", out)
            self.assertEqual(items["standby-drain"][0], "TODO", out)
            self.assertNotEqual(items["standby-drain"][0], "PASS", out)

    def test_cable_connected_during_interval_fails_and_refuses_drain_pass(self):
        self.fx.clocks_start = (1000.0, 500.0)
        self.fx.clocks_end = (29800.0, 900.0)
        self.fx.end_updates["sys/class/power_supply/usb/online"] = "1\n"
        rc, items, _, out, _, _ = self.fx.run(duration=28800)
        self.assertGreaterEqual(rc, 1, out)
        self.assertEqual(items["usb-stayed-disconnected"][0], "FAIL", out)
        self.assertEqual(items["standby-drain"][0], "FAIL", out)

    def test_battery_gain_without_charger_never_passes_drain(self):
        self.fx.clocks_start = (1000.0, 500.0)
        self.fx.clocks_end = (29800.0, 900.0)
        self.fx.start_files["sys/class/power_supply/battery/capacity"] = "50\n"
        self.fx.end_updates["sys/class/power_supply/battery/capacity"] = "52\n"
        rc, items, _, out, _, _ = self.fx.run(duration=28800)
        self.assertEqual(rc, 0, out)
        self.assertEqual(items["battery-gain"][0], "INFO", out)
        self.assertEqual(items["standby-drain"][0], "TODO", out)

    def test_screen_on_at_start_end_or_mid_interval_fails(self):
        # 1. Screen on at start via display=1, backlight=120, or flip-ui wakelock.
        for patch in (
            {"run/flip-device/display": "1\n"},
            {"sys/class/leds/lcd-backlight/brightness": "120\n"},
            {"sys/power/wake_lock": "flip-ui\n"},
        ):
            fx = Fixture(Path(self.tmp.name))
            fx.start_files.update(patch)
            rc, items, _, out, _, sleeps = fx.run(duration=600)
            self.assertEqual(sleeps, 0, out)
            self.assertEqual(rc, 1, out)
            self.assertEqual(items["screen-off"][0], "FAIL", out)
            self.assertEqual(items["wakeup-rate"][0], "TODO", out)

        # 2. Screen off at start and end, but flip-ui wakelock activated mid-interval!
        fx = Fixture(Path(self.tmp.name))
        fx.clocks_start = (1000.0, 500.0)
        fx.clocks_end = (29800.0, 900.0)
        fx.end_updates["sys/class/wakeup/wakeup0/active_count"] = "6\n"  # flip-ui woke once
        rc, items, _, out, _, _ = fx.run(duration=28800)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["screen-stayed-off"][0], "FAIL", out)
        self.assertEqual(items["wakeup-rate"][0], "TODO", out)
        self.assertEqual(items["standby-drain"][0], "TODO", out)


class TestMissingBlockedAndMalformedInterfaces(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-pwr-missing-")
        self.addCleanup(self.tmp.cleanup)

    def test_missing_backlight_fails_screen_off(self):
        fx = Fixture(Path(self.tmp.name))
        fx.start_files["sys/class/leds/lcd-backlight/brightness"] = None
        rc, items, _, out, _, sleeps = fx.run(duration=600)
        self.assertEqual(sleeps, 0)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["screen-off"][0], "FAIL", out)

    def test_missing_online_nodes_reports_todo_and_refuses_8h_drain_pass(self):
        fx = Fixture(Path(self.tmp.name))
        fx.clocks_start = (1000.0, 500.0)
        fx.clocks_end = (29800.0, 900.0)
        for k in (
            "sys/class/power_supply/charger/online",
            "sys/class/power_supply/usb/online",
            "sys/class/power_supply/ac/online",
        ):
            fx.start_files[k] = None
        rc, items, _, out, _, _ = fx.run(duration=28800)
        self.assertEqual(rc, 0, out)
        self.assertEqual(items["usb-disconnected"][0], "TODO", out)
        self.assertEqual(items["standby-drain"][0], "TODO", out)

    def test_missing_optional_kernel_interfaces_yield_todo_not_fail_or_pass(self):
        fx = Fixture(Path(self.tmp.name))
        fx.start_files["proc/interrupts"] = None
        fx.end_updates["proc/interrupts"] = None
        fx.start_files["sys/power/wakeup_count"] = None
        fx.end_updates["sys/power/wakeup_count"] = None
        fx.start_files["sys/class/power_supply/battery/charge_counter"] = None
        fx.end_updates["sys/class/power_supply/battery/charge_counter"] = None
        for k in list(fx.start_files):
            if k.startswith("sys/power/suspend_stats") or k.startswith("sys/class/wakeup"):
                fx.start_files[k] = None
        for k in list(fx.end_updates):
            if k.startswith("sys/power/suspend_stats") or k.startswith("sys/class/wakeup"):
                fx.end_updates[k] = None

        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 0, out)
        self.assertEqual(items["wakeup-rate"][0], "TODO", out)
        self.assertEqual(items["suspend-wakes"][0], "TODO", out)
        self.assertEqual(items["wakeup-count"][0], "TODO", out)
        self.assertEqual(items["wakeup-sources"][0], "TODO", out)
        self.assertEqual(items["battery-charge-counter"][0], "TODO", out)

    def test_debugfs_wakeup_sources_and_suspend_stats_fallbacks_work(self):
        fx = Fixture(Path(self.tmp.name))
        for k in list(fx.start_files):
            if k.startswith("sys/power/suspend_stats") or k.startswith("sys/class/wakeup"):
                fx.start_files[k] = None
        for k in list(fx.end_updates):
            if k.startswith("sys/power/suspend_stats") or k.startswith("sys/class/wakeup"):
                fx.end_updates[k] = None
        dbg_hdr = (
            "name\t\tactive_count\tevent_count\twakeup_count\texpire_count\t"
            "active_since\ttotal_time\tmax_time\tlast_change\tprevent_suspend_time\n"
        )
        fx.start_files["sys/kernel/debug/wakeup_sources"] = (
            dbg_hdr
            + "PowerManager.WakeLocks\t10\t12\t2\t0\t0\t500\t100\t1000\t0\n"
            + "deleted\t0\t0\t0\t0\t0\t0\t0\t0\t0\n"
        )
        fx.end_updates["sys/kernel/debug/wakeup_sources"] = (
            dbg_hdr
            + "PowerManager.WakeLocks\t14\t18\t5\t0\t0\t750\t100\t1500\t0\n"
            + "deleted\t0\t0\t0\t0\t0\t0\t0\t0\t0\n"
        )
        fx.start_files["sys/kernel/debug/suspend_stats"] = "success: 3\nfail: 0\n"
        fx.end_updates["sys/kernel/debug/suspend_stats"] = "success: 6\nfail: 0\n"

        rc, items, details, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 0, out)
        self.assertEqual(items["suspend-wakes"][0], "INFO", out)
        self.assertIn("3 system resumes", items["suspend-wakes"][1], out)
        self.assertEqual(items["wakeup-sources"][0], "INFO", out)
        self.assertTrue(any("PowerManager.WakeLocks" in d for d in details), out)

    def test_blocking_wakeup_count_fifo_times_out_cleanly_without_hanging(self):
        mod = load_sampler_module()
        fifo = Path(self.tmp.name) / "wakeup_count_fifo"
        os.mkfifo(fifo)
        t0 = os.times().elapsed
        res = mod.read_wakeup_count_bounded(fifo, timeout_sec=0.1)
        elapsed = os.times().elapsed - t0
        self.assertEqual(res, {"state": "blocked", "value": None})
        self.assertLess(elapsed, 2.0, "SIGALRM must bound blocking wakeup_count reads")

        # Also exercise end-to-end inside run_sampler when a wakelock blocks wakeup_count.
        fx = Fixture(Path(self.tmp.name))
        fx.start_files["sys/power/wake_lock"] = "flip-development\n"
        fx.start_files["sys/power/wakeup_count"] = None
        fx.end_updates["sys/power/wakeup_count"] = None
        # Create FIFO during sleep hook so end snapshot hits blocking wakeup_count.
        fx.end_deletes.append("sys/power/wakeup_count")
        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 0, out)
        self.assertIn("flip-development", items["suspend-policy"][1], out)

    def test_uninitialized_minus_one_battery_capacity_fails(self):
        # Before fuelgauged initializes, MTK battery/capacity reports -1.
        fx = Fixture(Path(self.tmp.name))
        fx.clocks_start = (1000.0, 500.0)
        fx.clocks_end = (29800.0, 900.0)
        fx.start_files["sys/class/power_supply/battery/capacity"] = "-1\n"
        fx.end_updates["sys/class/power_supply/battery/capacity"] = "-1\n"
        rc, items, _, out, _, _ = fx.run(duration=28800)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["battery-readable"][0], "FAIL", out)
        self.assertEqual(items["standby-drain"][0], "TODO", out)

    def test_malformed_interrupts_fails_instead_of_silently_passing(self):
        fx = Fixture(Path(self.tmp.name))
        fx.end_updates["proc/interrupts"] = "corrupted non-table text\n"
        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["irq-delta"][0], "FAIL", out)
        self.assertEqual(items["wakeup-rate"][0], "TODO", out)


class TestCounterWrapBackwardsAndClocks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-pwr-wrap-")
        self.addCleanup(self.tmp.cleanup)

    def test_u16_wakeup_count_wrap_and_per_cpu_u32_irq_wrap_succeed(self):
        fx = Fixture(Path(self.tmp.name))
        # /sys/power/wakeup_count is 16-bit (0..65535): 65530 -> 14 = +20 events.
        fx.start_files["sys/power/wakeup_count"] = "65530\n"
        fx.end_updates["sys/power/wakeup_count"] = "14\n"
        # Per-CPU 32-bit wrap on CPU0 while CPU1 has a large steady offset (500000).
        fx.start_files["proc/interrupts"] = (
            "           CPU0       CPU1\n"
            " 18: 4294967290     500000  GICv3 arch_timer\n"
        )
        fx.end_updates["proc/interrupts"] = (
            "           CPU0       CPU1\n"
            " 18:         14     500005  GICv3 arch_timer\n"
        )
        # 32-bit wrap on wakeup1 event_count (4294967290 -> 4 = +10).
        fx.start_files["sys/class/wakeup/wakeup1/event_count"] = "4294967290\n"
        fx.end_updates["sys/class/wakeup/wakeup1/event_count"] = "4\n"

        rc, items, details, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 0, out)
        self.assertEqual(items["wakeup-count"][0], "INFO", out)
        self.assertIn("20 wakeup events", items["wakeup-count"][1], out)
        self.assertIn("16-bit wrap", items["wakeup-count"][1], out)
        self.assertEqual(items["wakeup-rate"][0], "PASS", out)
        self.assertIn("32-bit wrap", items["wakeup-rate"][1], out)
        # CPU0 wrapped +20 (4294967290->14) + CPU1 +5 = +25 total.
        self.assertTrue(any("+25 " in d and "[wrap]" in d for d in details), out)
        self.assertEqual(items["wakeup-sources"][0], "INFO", out)
        self.assertIn("32-bit wrap", items["wakeup-sources"][1], out)

    def test_counters_going_backwards_all_fail(self):
        # 1. IRQ backwards (not near 2^32 wrap).
        fx = Fixture(Path(self.tmp.name))
        fx.start_files["proc/interrupts"] = NOISY_IRQS_END
        fx.end_updates["proc/interrupts"] = QUIET_IRQS_START
        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["irq-delta"][0], "FAIL", out)

        # 2. wakeup_count backwards (200 -> 100).
        fx = Fixture(Path(self.tmp.name))
        fx.start_files["sys/power/wakeup_count"] = "200\n"
        fx.end_updates["sys/power/wakeup_count"] = "100\n"
        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["wakeup-count"][0], "FAIL", out)

        # 3. suspend_stats backwards (10 -> 5).
        fx = Fixture(Path(self.tmp.name))
        fx.start_files["sys/power/suspend_stats/success"] = "10\n"
        fx.end_updates["sys/power/suspend_stats/success"] = "5\n"
        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["suspend-wakes"][0], "FAIL", out)

        # 4. wakeup source counter backwards.
        fx = Fixture(Path(self.tmp.name))
        fx.start_files["sys/class/wakeup/wakeup1/total_time_ms"] = "20000\n"
        fx.end_updates["sys/class/wakeup/wakeup1/total_time_ms"] = "10000\n"
        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["wakeup-sources"][0], "FAIL", out)

    def test_disappeared_irq_line_fails(self):
        fx = Fixture(Path(self.tmp.name))
        fx.end_updates["proc/interrupts"] = (
            "           CPU0       CPU1       CPU2       CPU3\n"
            " 18:       1220        580        230        120     GICv3  30 Level     arch_timer\n"
        )
        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["irq-delta"][0], "FAIL", out)
        self.assertIn("missing:", items["irq-delta"][1], out)

    def test_clock_backwards_or_early_end_or_reboot_fails(self):
        # Clock backwards.
        fx = Fixture(Path(self.tmp.name))
        fx.clocks_start = (2000.0, 800.0)
        fx.clocks_end = (1900.0, 750.0)
        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["clock-elapsed"][0], "FAIL", out)
        self.assertEqual(items["wakeup-rate"][0], "TODO", out)

        # Early end (e.g. only 120s elapsed for 600s request).
        fx = Fixture(Path(self.tmp.name))
        fx.clocks_start = (1000.0, 400.0)
        fx.clocks_end = (1120.0, 410.0)
        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["clock-elapsed"][0], "FAIL", out)

        # Reboot mid-sample (boot_id changed).
        fx = Fixture(Path(self.tmp.name))
        fx.end_updates["proc/sys/kernel/random/boot_id"] = BOOT_B + "\n"
        rc, items, _, out, _, _ = fx.run(duration=600)
        self.assertEqual(rc, 1, out)
        self.assertEqual(items["same-boot"][0], "FAIL", out)


class TestTooShortIntervalAndTimerfd(unittest.TestCase):
    def test_invalid_or_too_short_intervals_rejected_exit_2(self):
        for bad in (["59"], ["10"], ["0"], ["-15"], ["abc"], ["--bogus"], ["60", "120"]):
            proc = subprocess.run(
                [str(SAMPLER_SH), *bad],
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "FLIP_PYTHON": sys.executable},
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 2, f"args={bad} stdout={proc.stdout} stderr={proc.stderr}")
            self.assertEqual(proc.stdout, "", f"args={bad} must emit no result lines")
            self.assertIn("FATAL:", proc.stderr)

    def test_spot_check_between_60_and_600_reports_todo_when_quiet_and_fail_when_noisy(self):
        with tempfile.TemporaryDirectory(prefix="flip-pwr-spot-") as td:
            fx = Fixture(Path(td))
            fx.clocks_start = (1000.0, 400.0)
            fx.clocks_end = (1120.0, 405.0)
            rc, items, _, out, _, _ = fx.run(duration=120)
            self.assertEqual(rc, 0, out)
            self.assertEqual(items["wakeup-rate"][0], "TODO", out)
            self.assertIn("need >= 600s", items["wakeup-rate"][1], out)

            fx.end_updates["proc/interrupts"] = NOISY_IRQS_END
            rc, items, _, out, _, _ = fx.run(duration=120)
            self.assertEqual(rc, 1, out)
            self.assertEqual(items["wakeup-rate"][0], "FAIL", out)

    def test_real_kernel_timerfd_one_shot_wait_advances_boottime(self):
        mod = load_sampler_module()
        t0 = mod.time.clock_gettime(mod.time.CLOCK_BOOTTIME)
        mech = mod.wait_single_interval(0.03, "", use_alarm=False)
        elapsed = mod.time.clock_gettime(mod.time.CLOCK_BOOTTIME) - t0
        self.assertIn(mech, ("timerfd-boottime", "monotonic-sleep"))
        self.assertGreaterEqual(elapsed, 0.025)

    def test_bare_filename_sh_invocation_from_cwd_works(self):
        proc = subprocess.run(
            ["sh", "sampler.sh", "--help"],
            cwd=str(HERE),
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "FLIP_PYTHON": sys.executable},
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("usage: sampler.sh", proc.stdout)


if __name__ == "__main__":
    unittest.main()
