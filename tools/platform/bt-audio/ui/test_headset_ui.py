#!/usr/bin/env python3
"""Calls on a Bluetooth headset, the real interface under qemu: headset.py is flip-hfp, the adapter's snapshot and journal are
written as in tools/ux/two-calls, keys are pressed; read back: what the headset was told and what the screen ran."""
import ast
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
RUN = "0123456789abcdef"
OK, END, LEFT, DOWN, LID, VOLUP = 28, 116, 139, 108, 252, 115
NOT_EMERGENCY = '{"candidate":false,"category":0,"routing":0,"radio_count":1,"property_count":0}\nOK\n'
LOG = "%s\tincoming\tMissed\t10:18 AM\t+15550100100\t\n%s\toutgoing\tAnswered\tYesterday\t+15550100101\t125\n" % ("a" * 32, "b" * 32)


@unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("arm-linux-gnueabihf-gcc"), "ARM tools required")
class Headset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["make", "-s", "-C", str(ROOT / "build/gui"), "-j8"], check=True)

    def run_ui(self, calls, keys="", said=(), seconds=6, refuse=False, mock=None, settings=None):
        """CALLS: (at seconds, {index: state}). Sets self.told (messages to the headset) and self.ran (flip-call and tones)."""
        with tempfile.TemporaryDirectory(prefix="flip-headset-") as directory:
            top = Path(directory)
            events, listed, jobs = top / "events", top / "calls", top / "jobs"
            events.touch()
            (top / "mock").mkdir(); (top / "settings").mkdir()
            answers = {"flip-call": "OK\n", "flip-modemd": NOT_EMERGENCY, "flip-call-log.list-ui": LOG,
                       "flip-settings-info": "carrier\tExample Mobile\n", **(mock or {})}
            for name, text in answers.items():
                (top / "mock" / name).write_text(text)
            for name, value in (settings or {}).items():
                (top / "settings" / name).write_text("%s\n" % value)
            env = dict(os.environ, FLIPUI_FAKEFB=str(top / "fb"), FLIPUI_FAKEFB1=str(top / "outer"), FLIPUI_MOCK=str(top / "mock"),
                       FLIPUI_EVENTS=str(events), FLIPUI_CALLS=str(listed), FLIPUI_JOB_LOG=str(jobs), FLIPUI_KEYSCRIPT=keys,
                       FLIPUI_EXIT_AFTER=str(seconds), FLIPUI_THEME="light", FLIP_CONTACTS=str(top / "contacts"),
                       FLIP_SETTINGS_DIR=str(top / "settings"), FLIPUI_BT_HANDSFREE_SOCK=str(top / "headset"))
            headset = subprocess.Popen([sys.executable, "-I", str(HERE / "headset.py"), str(top / "headset"), *said], stdout=subprocess.PIPE,
                                       text=True, env={**os.environ, **({"REFUSE_AUDIO": "1"} if refuse else {})})

            def radio():
                start = time.monotonic()
                for at, now in calls:
                    time.sleep(max(0, at - (time.monotonic() - start)))
                    lines = ['+FLIPCALL: %d,1,%d,"+1555010010%d"' % (state, index, index) for index, state in sorted(now.items())]
                    listed.write_text("%d\n%s\n" % (os.getpid(), "\n".join(lines or ["+FLIPCALL: idle"])))
                    with events.open("a") as journal:
                        for line, index in zip(lines, sorted(now)):
                            journal.write("%d +FLIPCALLID: %d,%s.%d\n%d %s\n" % (time.time(), index, RUN, index, time.time(), line))
                        if not lines:
                            journal.write("%d +FLIPCALL: idle\n" % time.time())
            writer = threading.Thread(target=radio); writer.start()
            result = subprocess.run(["qemu-arm", str(ROOT / "build/gui/flip-ui")], env=env, capture_output=True, timeout=seconds + 10)
            writer.join()
            self.told = [ast.literal_eval(line) for line in headset.communicate(timeout=5)[0].splitlines()]
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            ran = jobs.read_text().splitlines() if jobs.exists() else []
            self.ran = [line for line in ran if line.startswith("flip-call ")]
            self.all_jobs = ran
            self.saved = {p.name: p.read_text().strip() for p in (top / "settings").iterdir() if p.is_file()}

    def audio(self):
        return [text.split("\t")[1] for text in self.told if text.startswith("audio")]

    def done(self):
        return [int(text.split("\t")[1]) for text in self.told if text.startswith("done")]

    @staticmethod
    def call(*calls):
        return "calls\n" + "".join("%d\t0\t%d\t+1555010010%d\t\n" % (index, state, index) for index, state in calls)

    def test_a_call_goes_to_the_headset_once_it_is_answered(self):
        self.run_ui([(1.5, {1: 4}), (2.5, {1: 0}), (3.8, {})])
        self.assertTrue(self.told[0].startswith("phone\t"), self.told)
        self.assertTrue(any(text.endswith("\tExample Mobile") or text.split("\t")[1] == "0" for text in self.told if text.startswith("phone")))
        calls = [text for text in self.told if not text.startswith("phone")]
        self.assertEqual(calls, ["calls\n", self.call((1, 4)), self.call((1, 0)), "audio\ton", "volume\t10", "calls\n", "audio\toff"])

    def test_the_next_call_goes_there_again(self):
        self.run_ui([(1.5, {1: 0}), (3.4, {}), (4.2, {1: 0})], f"0:2300,{OK}:500,{OK}", seconds=6)      # Audio, Earpiece
        self.assertEqual(self.audio(), ["on", "off", "on"])

    def test_the_audio_choices(self):
        self.run_ui([(1.5, {1: 0})], f"0:2300,{OK}:500,{DOWN}:300,{OK}:900,{OK}:500,{OK}", seconds=7)       # Speaker, then Bluetooth
        self.assertEqual(self.audio(), ["on", "off", "on"])
        self.assertEqual(self.ran, ["flip-call speaker"])

    def test_audio_that_cannot_go_there_stays_on_the_phone(self):
        self.run_ui([(1.5, {1: 0}), (3, {1: 1})], refuse=True)
        self.assertEqual(self.audio(), ["on"])

    def test_the_headset_takes_the_sound_away_and_back(self):
        self.run_ui([(1.5, {1: 0}), (3.5, {1: 1})], said=["2.5:audio|off", "4.2:audio|on"])
        self.assertEqual(self.audio(), ["on"])

    def test_a_headset_that_comes_during_a_call_gets_it_and_one_that_leaves_does_not_matter(self):
        self.run_ui([(0, {1: 0})], said=["1.5:leave"])
        self.assertEqual(self.audio(), ["on"])
        self.assertEqual(self.ran, [])

    def test_the_lid_leaves_the_call_on_the_headset(self):
        self.run_ui([(1.5, {1: 0})], f"0:2600,{LID}=1")
        self.assertEqual(self.ran, [])

    def test_auto_speaker_is_not_for_a_headset(self):
        self.run_ui([(1.5, {1: 0})], settings={"auto_answer_with_handsfree": 1})
        self.assertEqual((self.ran, self.audio()), ([], ["on"]))

    def test_volume_both_ways(self):
        self.run_ui([(1.5, {1: 0})], f"0:3000,{VOLUP}", said=["2.2:volume|5"])
        self.assertEqual([text for text in self.told if text.startswith("volume")][-1], "volume\t6")
        self.assertEqual(self.saved["bt_call_volume"], "6")
        self.assertNotIn("volume", self.saved)                                              # the phone's own level is left alone

    def test_answer_and_hang_up_from_the_headset(self):
        self.run_ui([(1.5, {1: 4}), (3, {1: 0})], said=["0.5:do|answer", "2:do|answer", "4:do|hangup"])
        self.assertEqual(self.done(), [3, 0, 0])
        self.assertEqual(self.ran, [f"flip-call answer --call {RUN}.1", f"flip-call hangup --call {RUN}.1"])

    def test_a_waiting_call(self):
        both = [(1.5, {1: 0}), (2, {1: 0, 2: 5})]
        for action, ran in ((0, f"hangup --call {RUN}.2"), (1, f"answer --call {RUN}.2 --end {RUN}.1"), (2, f"answer --call {RUN}.2 --hold {RUN}.1")):
            self.run_ui(both, said=["3:do|chld|%d" % action], seconds=5)
            self.assertEqual((self.done(), self.ran), ([0], ["flip-call " + ran]))

    def test_a_held_call(self):
        both = [(1.5, {1: 0, 2: 1})]
        for action, ran in ((0, f"hangup --call {RUN}.2"), (1, f"hangup --call {RUN}.1 --resume {RUN}.2"), (2, f"swap --hold {RUN}.1 --resume {RUN}.2")):
            self.run_ui(both, said=["3:do|chld|%d" % action], seconds=5)
            self.assertEqual((self.done(), self.ran), ([0], ["flip-call " + ran]))
        self.run_ui([(1.5, {1: 0})], said=["3:do|chld|2"], seconds=5)
        self.assertEqual(self.ran, [f"flip-call hold --call {RUN}.1"])
        self.run_ui([(1.5, {1: 0})], said=["3:do|chld|0"], seconds=5)
        self.assertEqual((self.done(), self.ran), ([3], []))

    def test_dial_and_redial_from_the_headset(self):
        self.run_ui([], said=["1:do|dial|+15550100177"], seconds=4)
        self.assertEqual((self.done(), self.ran), ([0], ["flip-call dial +15550100177"]))
        self.assertIn("calls\n1\t1\t2\t+15550100177\t\n", self.told)
        self.run_ui([], said=["1:do|redial"], seconds=4)
        self.assertEqual((self.done(), self.ran), ([0], ["flip-call dial +15550100101"]))
        self.run_ui([], said=["1:do|redial"], seconds=4, mock={"flip-call-log.list-ui": ""})
        self.assertEqual((self.done(), self.ran), ([3], []))
        for refused in ("*21*5550100#", "5", "+", "55p5", ""):
            self.run_ui([], said=["1:do|dial|" + refused], seconds=3)
            self.assertEqual((self.done(), self.ran), ([3], []), refused)

    def test_airplane_mode_and_an_emergency_number(self):
        self.run_ui([], said=["1:do|dial|5550100177"], seconds=4, settings={"flight_mode": 1})
        self.assertEqual(self.ran, [])
        self.run_ui([], said=["1:do|dial|5550100177"], seconds=4, settings={"flight_mode": 1},
                    mock={"flip-modemd": NOT_EMERGENCY.replace("false", "true")})                  # the radio's word, no real number
        self.assertEqual(self.ran, ["flip-call dial 5550100177"])

    def test_tones_from_the_headset(self):
        self.run_ui([(1.5, {1: 0})], said=["2.5:do|dtmf|5", "3.5:do|dtmf|x"], mock={"flip-modemd": "+FLIPDTMF: 7\nOK\n"})
        self.assertEqual(self.done(), [0, 3])
        self.run_ui([], said=["1:do|dtmf|5"], seconds=3)
        self.assertEqual(self.done(), [3])


if __name__ == "__main__":
    unittest.main()
