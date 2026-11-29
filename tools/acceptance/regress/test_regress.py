"""Host tests for the on-phone regression runner, the tone detector and the loudspeaker check (fake devices).
python3 -I tools/acceptance/regress/test_regress.py"""
import fcntl
import json
import math
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tone_level

FAKE_PROBE = r'''#!/usr/bin/env python3
# A pretend combined probe: prints what the real one prints, according to FAKE_MODE.
import json, os, sys
mode = os.environ["FAKE_MODE"]
if mode == "silent-probe": sys.exit(0)
if mode == "garbage": print("probe starting"); print("{not json"); sys.exit(0)
result = {"speaker_heard": True, "clean_room": True, "tone_hz": 1000, "tone_level": 0.1834, "room_level": 0.000005}
if mode == "dead": result.update(speaker_heard=False, tone_level=0.000007)
if mode == "hum": result.update(speaker_heard=False, clean_room=False, room_level=0.05)
if mode == "liar": result.update(tone_level=0.000007)                 # says heard, numbers say silence
if mode == "missing-verdict": del result["speaker_heard"]
result.update(json.loads(os.environ["FAKE_LEVELS"]))
print("probe starting"); print(json.dumps(result))
sys.exit(1 if mode in ("dead", "hum", "heard-but-failed") else 0)
'''


def write_wave(path, seconds=1.0, tone=0, level=0.0, noise=0.01, rate=16000, width=2, clip=False):
    rng = random.Random(7)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1); out.setsampwidth(width); out.setframerate(rate)
        if width != 2:
            out.writeframes(bytes(int(rate * seconds))); return
        data = []
        for n in range(int(rate * seconds)):
            value = 32767 if clip else int(32767 * (level * math.sin(2 * math.pi * tone * n / rate) + rng.uniform(-noise, noise)))
            data.append(struct.pack("<h", max(-32768, min(32767, value))))
        out.writeframes(b"".join(data))


class Tone(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.wav = Path(self.tmp.name) / "r.wav"

    def tearDown(self):
        self.tmp.cleanup()

    def verdict(self, *extra):
        run = subprocess.run([sys.executable, "-I", str(HERE / "tone_level.py"), str(self.wav), "1000", *extra], capture_output=True, text=True)
        return run.returncode, run.stdout.strip()

    def test_a_tone_is_found_and_its_level_is_right(self):
        write_wave(self.wav, tone=1000, level=0.1)
        tone, others = tone_level.measure(str(self.wav), 1000)
        self.assertAlmostEqual(tone, 0.1, delta=0.01); self.assertLess(others, 0.005)
        self.assertEqual(self.verdict()[0], 0); self.assertIn("PRESENT", self.verdict()[1])

    def test_noise_another_frequency_and_a_faint_tone_are_absent(self):
        write_wave(self.wav, noise=0.2); self.assertEqual(self.verdict()[0], 1)              # loud noise is not a tone
        write_wave(self.wav, tone=1450, level=0.3); self.assertEqual(self.verdict()[0], 1)   # a different tone
        write_wave(self.wav, tone=1000, level=0.001, noise=0.0); self.assertEqual(self.verdict()[0], 1)   # below the level floor
        self.assertEqual(self.verdict("--min-level", "0.0005")[0], 0)                        # the floor is what decided
        write_wave(self.wav, tone=1000, level=0.02, noise=0.3); self.assertEqual(self.verdict()[0], 0)    # a real tone under loud noise IS found
        write_wave(self.wav, tone=1000, level=0.004, noise=0.3); self.assertEqual(self.verdict()[0], 1)   # one at the noise's own level is not

    def test_unusable_recordings_are_not_judged(self):
        self.assertEqual(self.verdict()[0], 2)                                               # missing
        self.wav.write_bytes(b"not a wave file"); self.assertEqual(self.verdict()[0], 2)
        write_wave(self.wav, seconds=0.1, tone=1000, level=0.5); self.assertEqual(self.verdict()[0], 2)   # too short
        write_wave(self.wav, width=1); self.assertEqual(self.verdict()[0], 2)                # not 16-bit
        write_wave(self.wav, clip=True); self.assertEqual(self.verdict()[0], 2)              # clipped throughout
        write_wave(self.wav, rate=2000, tone=900, level=0.5); self.assertEqual(self.verdict()[0], 2)      # rate too low for 1 kHz


class Speaker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); t = Path(self.tmp.name)
        self.probe = t / "probe"; self.probe.write_text(FAKE_PROBE); os.chmod(self.probe, 0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, mode, configured=True, conf_file=False, command=None, **levels):
        env = {k: v for k, v in os.environ.items() if not k.startswith("REGRESS_")}
        env.update(FAKE_MODE=mode, FAKE_LEVELS=json.dumps(levels), REGRESS_CONF=str(Path(self.tmp.name) / "regress.conf"))
        value = command or str(self.probe)
        if configured and conf_file:
            Path(env["REGRESS_CONF"]).write_text("OTHER=1\nREGRESS_SPEAKER_PROBE=%s\n" % value)
        elif configured:
            env["REGRESS_SPEAKER_PROBE"] = value
        run = subprocess.run([sys.executable, "-I", str(HERE / "checks/50-speaker.audible")], env=env, capture_output=True, text=True, timeout=90)
        return run.returncode, {line.split()[1]: line.split()[0] for line in run.stdout.splitlines()}, run.stdout

    def test_a_heard_loudspeaker_passes_with_its_numbers(self):
        for conf_file in (False, True):
            status, items, text = self.check("working", conf_file=conf_file)
            self.assertEqual((status, items), (0, {"loudspeaker": "PASS"}), text)
            self.assertIn("level 0.1834, room 5e-06", text)

    def test_a_silent_loudspeaker_fails(self):
        status, items, text = self.check("dead")
        self.assertEqual((status, items), (1, {"loudspeaker": "FAIL"}), text); self.assertIn("NOT heard", text)

    def test_invalid_audio_levels_fail(self):
        invalid = (True, False, math.nan, math.inf, -math.inf, -0.01, 1.01, "0.1", None)
        for field in ("tone_level", "room_level"):
            for value in invalid:
                with self.subTest(field=field, value=value):
                    status, items, text = self.check("working", **{field: value})
                    self.assertEqual((status, items), (1, {"loudspeaker": "FAIL"}), text)
                    self.assertIn("invalid audio levels", text)

    def test_unusable_room_verdict_still_requires_valid_levels(self):
        status, items, text = self.check("hum", room_level=math.nan)
        self.assertEqual((status, items), (1, {"loudspeaker": "FAIL"}), text)
        self.assertIn("invalid audio levels", text)

    def test_full_scale_and_zero_room_are_valid(self):
        status, items, text = self.check("working", tone_level=1, room_level=0)
        self.assertEqual((status, items), (0, {"loudspeaker": "PASS"}), text)

    def test_nothing_else_is_ever_a_pass(self):
        self.assertEqual(self.check("working", configured=False)[:2], (0, {"loudspeaker": "TODO"}))     # not configured: not checked
        self.assertEqual(self.check("hum")[:2], (0, {"loudspeaker": "TODO"}))                            # the room already has the tone
        for mode in ("liar", "heard-but-failed", "silent-probe", "garbage", "missing-verdict"):
            status, items, text = self.check(mode)
            self.assertEqual((status, items), (1, {"loudspeaker": "FAIL"}), mode + ": " + text)
        self.assertEqual(self.check("working", command="/nonexistent/probe")[:2], (1, {"loudspeaker": "FAIL"}))


class Runner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); t = Path(self.tmp.name)
        self.checks, self.state = t / "checks", t / "state"; self.checks.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, name, body):
        path = self.checks / name; path.write_text("#!/bin/sh\n" + body + "\n"); os.chmod(path, 0o755)

    def run_suite(self, *extra):
        run = subprocess.run([sys.executable, "-I", str(HERE / "regress.py"), "--checks", str(self.checks), "--state", str(self.state), *extra], capture_output=True, text=True, timeout=200)
        return run.returncode, run.stdout

    def test_a_pass_that_becomes_a_fail_is_a_regression_and_a_fix_is_named(self):
        self.check("10-radio.silent", "echo 'PASS registered on the network'; echo 'INFO operator not printed'")
        self.check("20-sound.silent", "echo 'FAIL mixer speaker amp off'; exit 1")
        status, text = self.run_suite("--build", "b1")
        self.assertEqual(status, 1); self.assertIn("FAIL   20-sound.silent mixer: speaker amp off", text); self.assertNotIn("REGRESSION", text)
        self.check("10-radio.silent", "echo 'FAIL registered no service'; exit 1")
        self.check("20-sound.silent", "echo 'PASS mixer ok'")
        status, text = self.run_suite("--build", "b2")
        self.assertEqual(status, 1)
        self.assertIn("REGRESSION 10-radio.silent registered: was PASS, now FAIL: no service", text)
        self.assertIn("fixed      20-sound.silent mixer", text)
        self.check("10-radio.silent", "echo 'PASS registered ok'")
        self.assertEqual(self.run_suite()[0], 0)
        history = (self.state / "history.tsv").read_text().splitlines()
        self.assertEqual(len(history), 7); self.assertIn("\tb2\t10-radio.silent\tregistered\tFAIL", history[3])
        self.assertTrue((self.state / "previous.tsv").exists())

    def test_an_item_that_stops_being_reported_is_a_regression(self):
        self.check("10-a.silent", "echo 'PASS one x'; echo 'PASS two y'")
        self.assertEqual(self.run_suite()[0], 0)
        self.check("10-a.silent", "echo 'PASS one x'")
        status, text = self.run_suite()
        self.assertEqual(status, 1); self.assertIn("REGRESSION 10-a.silent two: was PASS, no longer reported", text)

    def test_a_missing_check_keeps_failing_until_coverage_returns(self):
        self.check("10-a.silent", "echo 'PASS one x'")
        self.assertEqual(self.run_suite()[0], 0)
        (self.checks / "10-a.silent").unlink()
        status, text = self.run_suite()
        self.assertEqual(status, 1)
        self.assertIn("REGRESSION 10-a.silent one: was PASS, no longer reported", text)
        self.assertEqual(self.run_suite()[0], 1)
        self.check("10-a.silent", "echo 'PASS one x'")
        self.assertEqual(self.run_suite()[0], 0)

    def test_a_pass_that_turns_into_todo_or_info_keeps_failing(self):
        for change in ("TODO", "INFO"):
            with self.subTest(change=change):
                self.check("10-a.silent", "echo 'PASS one x'")
                self.assertEqual(self.run_suite()[0], 0)
                self.check("10-a.silent", f"echo '{change} one evidence unavailable'")
                status, text = self.run_suite()
                self.assertEqual(status, 1)
                self.assertIn("REGRESSION 10-a.silent one: was PASS, now UNVERIFIED", text)
                self.assertEqual(self.run_suite()[0], 1)

    def test_empty_selection_and_busy_state_cannot_pass(self):
        self.check("10-a.silent", "echo 'PASS one x'")
        self.assertEqual(self.run_suite("--only", "missing")[0], 2)
        with (self.state / ".lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.run_suite()[0], 2)
        self.assertFalse((self.state / "last.tsv").exists())
        self.assertEqual(self.run_suite()[0], 0)

    def test_a_check_that_misbehaves_is_broken_not_passed(self):
        self.check("10-silent-exit.silent", "exit 0")                                      # says nothing
        self.check("11-crash.silent", "echo 'PASS thing ok'; exit 3")                       # status without a FAIL line
        self.check("12-liar.silent", "echo 'FAIL thing bad'; exit 0")                       # FAIL line with status 0
        self.check("13-twice.silent", "echo 'PASS thing a'; echo 'PASS thing b'")
        self.check("14-todo.silent", "echo 'TODO earpiece needs ears'")
        status, text = self.run_suite()
        self.assertEqual(status, 1)
        for name in ("10-silent-exit.silent", "11-crash.silent", "12-liar.silent", "13-twice.silent"):
            self.assertIn("BROKEN %s (check)" % name, text)
        self.assertIn("TODO   14-todo.silent earpiece: needs ears", text)                  # shown, and not a pass:
        self.assertIn("1 TODO", text)

    def test_stored_results_and_history_are_bounded(self):
        self.check("10-a.silent", "echo 'PASS one " + "x" * 500 + "'")
        self.state.mkdir()
        (self.state / "history.tsv").write_text("".join("old\tb\tc\titem%d\tPASS\n" % n for n in range(8001)))
        self.assertEqual(self.run_suite("--build", "new")[0], 0)
        history = (self.state / "history.tsv").read_text().splitlines()
        self.assertEqual(len(history), 4000)                                       # cut back to the newest 4000...
        self.assertIn("\tnew\t10-a.silent\tone\tPASS", history[-1])                 # ...which include this run
        self.assertEqual(history[0], "old\tb\tc\titem4002\tPASS")
        self.assertEqual(len((self.state / "last.tsv").read_text().split("\t")[3].strip()), 200)   # text capped
        (self.state / "history.tsv").write_text("".join("old\tb\tc\titem%d\tPASS\n" % n for n in range(7000)))
        self.run_suite(); self.assertEqual(len((self.state / "history.tsv").read_text().splitlines()), 7001)   # below the limit: untouched
        self.check("20-flood.silent", "i=0; while [ $i -lt 201 ]; do echo \"PASS item$i ok\"; i=$((i+1)); done")
        status, text = self.run_suite()
        self.assertEqual(status, 1); self.assertIn("BROKEN 20-flood.silent (check): printed 201 result lines, more than 200", text)

    def test_tiers_nothing_audible_or_on_the_network_unless_asked(self):
        log = Path(self.tmp.name) / "ran"
        for name in ("10-quiet.silent", "20-beep.audible", "30-call.radio"):
            self.check(name, "echo %s >> %s; echo 'PASS it ok'" % (name, log))
        (self.checks / "README").write_text("not a check"); self.check("40-other.txt", "echo 'PASS it ok'")
        status, text = self.run_suite()
        self.assertEqual(log.read_text().split(), ["10-quiet.silent"])
        self.assertIn("NOT RUN this time (2): 20-beep.audible 30-call.radio", text)
        self.assertEqual(self.run_suite("--tier", "silent,audible")[0], 0)
        self.assertEqual(log.read_text().split(), ["10-quiet.silent", "10-quiet.silent", "20-beep.audible"])
        self.assertEqual(self.run_suite("--tier", "audible", "--only", "20-beep")[0], 0)
        self.assertEqual(len((self.state / "last.tsv").read_text().splitlines()), 2)       # the silent result is kept, not forgotten
        self.assertEqual(self.run_suite("--tier", "loud")[0], 2)
        self.assertEqual(subprocess.run([sys.executable, "-I", str(HERE / "regress.py"), "--checks", str(self.checks / "none"), "--state", str(self.state)], capture_output=True).returncode, 2)


if __name__ == "__main__":
    unittest.main()
