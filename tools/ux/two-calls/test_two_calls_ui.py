"""The call screen with two calls, the real GUI under qemu: the adapter's snapshot (FLIPUI_CALLS) and its
journal records (FLIPUI_EVENTS) are written as the adapter writes them, keys are pressed, and the flip-call actions
the screen runs are read from the job log. One call stays as it was (its own tests: tests/test_ui_navigation.py)."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[3]
RUN = "0123456789abcdef"
A, B, W = f"{RUN}.1", f"{RUN}.2", f"{RUN}.3"
CALL, OK, BACK, END, LEFT, DOWN, LID, HOOK = 231, 28, 158, 116, 139, 108, 252, 164
NUMBERS = {1: "+15550100101", 2: "+15550100102", 3: "+15550100103"}
IDS = {1: A, 2: B, 3: W}


@unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("arm-linux-gnueabihf-gcc"), "ARM tools required")
class TwoCalls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["make", "-s", "-C", str(ROOT / "build/gui"), "-j8"], check=True)

    def run_ui(self, steps, keys, seconds=7, mock=None, identities=True, settings=None):
        """STEPS: (at seconds, {index: state}); each writes the snapshot, then the journal records of every call."""
        with tempfile.TemporaryDirectory(prefix="flip-two-calls-") as directory:
            root = Path(directory)
            events, calls, jobs = root / "events", root / "calls", root / "jobs"
            events.touch()
            (root / "mock").mkdir()
            (root / "mock/flip-call").write_text("OK\n")
            for name, text in (mock or {}).items():
                (root / "mock" / name).write_text(text)
            if steps and steps[0][0] == 0:        # listed before the interface starts (its startup snapshot)
                calls.write_text(self.snapshot(steps[0][1]))
                steps = steps[1:]
            env = dict(os.environ, FLIPUI_FAKEFB=str(root / "fb"), FLIPUI_FAKEFB1=str(root / "outer"),
                       FLIPUI_MOCK=str(root / "mock"), FLIPUI_EVENTS=str(events), FLIPUI_CALLS=str(calls),
                       FLIPUI_JOB_LOG=str(jobs), FLIPUI_KEYSCRIPT=keys, FLIPUI_EXIT_AFTER=str(seconds),
                       FLIPUI_THEME="light", FLIP_CONTACTS=str(root / "contacts"))
            if settings is not None:                  # the person's settings (Answer options), as files
                (root / "settings").mkdir()
                for name, value in settings.items():
                    (root / "settings" / name).write_text(f"{value}\n")
                env["FLIP_SETTINGS_DIR"] = str(root / "settings")

            def adapter():
                start = time.monotonic()
                for at, listed in steps:
                    time.sleep(max(0, at - (time.monotonic() - start)))
                    calls.write_text(self.snapshot(listed))
                    stamp = int(time.time())
                    with events.open("a") as journal:
                        for index, state in sorted(listed.items()):
                            if identities:
                                journal.write(f"{stamp} +FLIPCALLID: {index},{IDS[index]}\n")
                            journal.write(f'{stamp} +FLIPCALL: {state},1,{index},"{NUMBERS[index]}"\n')
                        if not listed:
                            journal.write(f"{stamp} +FLIPCALL: idle\n")
            writer = threading.Thread(target=adapter); writer.start()
            result = subprocess.run(["qemu-arm", str(ROOT / "build/gui/flip-ui")], env=env, capture_output=True,
                                    timeout=seconds + 10)
            writer.join()
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            ran = jobs.read_text().splitlines() if jobs.exists() else []
            self.all_jobs = ran
            return [line for line in ran if line.startswith("flip-call ")]

    @staticmethod
    def snapshot(listed):
        lines = [f'+FLIPCALL: {state},1,{index},"{NUMBERS[index]}"' for index, state in sorted(listed.items())]
        return f"{os.getpid()}\n" + "\n".join(lines or ["+FLIPCALL: idle"]) + "\n"

    WAITING = [(1.2, {1: 0}), (2.0, {1: 0, 3: 5})]
    HELD = [(1.2, {1: 0, 2: 1})]

    def test_a_waiting_call_is_answered_by_holding_the_active_one(self):
        self.assertEqual(self.run_ui(self.WAITING, f"0:3200,{CALL}"),
                         [f"flip-call answer --call {W} --hold {A}"])

    def test_a_waiting_call_is_declined_alone(self):
        self.assertEqual(self.run_ui(self.WAITING, f"0:3200,{BACK}"), [f"flip-call hangup --call {W}"])

    def test_end_ends_the_active_call_and_the_waiting_one_rings_on(self):
        self.assertEqual(self.run_ui(self.WAITING, f"0:3200,{END}"), [f"flip-call hangup --call {A}"])

    def test_answering_with_a_held_call_ends_the_held_one_first(self):
        steps = [(1.2, {1: 0, 2: 1}), (2.0, {1: 0, 2: 1, 3: 5})]
        self.assertEqual(self.run_ui(steps, f"0:3200,{CALL}"),
                         [f"flip-call answer --call {W} --end {B} --hold {A}"])

    def test_swap_from_options(self):
        self.assertEqual(self.run_ui(self.HELD, f"0:2600,{LEFT}:500,{DOWN}:300,{OK}"),
                         [f"flip-call swap --hold {A} --resume {B}"])

    def test_end_takes_the_lone_held_call_back(self):
        self.assertEqual(self.run_ui(self.HELD, f"0:2600,{END}"), [f"flip-call hangup --call {A} --resume {B}"])

    def test_the_headset_button_swaps_and_its_long_press_ends(self):
        # a wired headset in (switch 4100, its microphone), then the button: short, or held past 400 ms
        self.assertEqual(self.run_ui(self.HELD, f"4100=1:2600,{HOOK}"), [f"flip-call swap --hold {A} --resume {B}"])
        self.assertEqual(self.run_ui(self.HELD, f"4100=1:2600,{HOOK}=1:700,{HOOK}=0"),
                         [f"flip-call hangup --call {A} --resume {B}"])

    def test_the_lid_ends_every_call_ringing_first(self):
        self.assertEqual(self.run_ui(self.WAITING, f"0:3200,{LID}=1"), [f"flip-call hangup --call {W} --call {A}"])

    def test_add_call_dials_beside_the_held_call(self):
        not_emergency = '{"candidate":false,"category":0,"routing":0,"radio_count":1,"property_count":0}\nOK\n'
        ran = self.run_ui([(1.2, {1: 0})], f"0:2600,{LEFT}:500,{DOWN}:300,{DOWN}:300,{OK}:800,"
                          "3:150,4:150,5:150,6:150,7:150,8:150,9:150,2:150,3:150,4:300," f"{CALL}", seconds=9,
                          mock={"flip-modemd": not_emergency})
        self.assertEqual(ran, [f"flip-call dial 2345678123 --hold {A}"])

    # Answer options (stock AnswerOptionSettings, CallsManager flip open/close, AnswerFragment any key).
    def test_any_key_answers_a_ringing_call_unless_turned_off(self):
        self.assertEqual(self.run_ui([(1.2, {1: 4})], "0:2600,6"), [f"flip-call answer --call {A}"])           # 5
        self.assertEqual(self.run_ui([(1.2, {1: 4})], f"0:2600,{DOWN}"), [f"flip-call answer --call {A}"])
        self.assertEqual(self.run_ui([(1.2, {1: 4})], "0:2600,6", settings={"any_key_to_answer_call": 0}), [])
        self.assertEqual(self.run_ui([(1.2, {1: 4})], "0:2600,115"), [])        # volume up silences, it does not answer

    def test_flip_open_answers_unless_turned_off(self):
        steps = [(0, {}), (2.0, {1: 4})]                                # the call rings while the lid is closed
        self.assertEqual(self.run_ui(steps, f"{LID}=1:3500,{LID}=0"), [f"flip-call answer --call {A}"])
        self.assertEqual(self.run_ui(steps, f"{LID}=1:3500,{LID}=0", settings={"flip_open_to_answer_call": 0}), [])

    def test_closing_the_lid_keeps_a_call_on_the_speaker(self):
        # stock CallsManager: only a call on the earpiece is ended when the lid closes
        self.assertEqual(self.run_ui([(1.2, {1: 0})], f"0:2600,{LID}=1"), [f"flip-call hangup --call {A}"])
        self.assertEqual(self.run_ui([(1.2, {1: 0})], f"0:2600,{OK}:800,{LID}=1"), ["flip-call speaker"])

    def test_auto_with_handsfree_puts_a_connected_call_on_the_speaker(self):
        self.assertEqual(self.run_ui([(1.2, {1: 0})], "0:2600", settings={"auto_answer_with_handsfree": 1}),
                         ["flip-call speaker"])
        self.assertEqual(self.run_ui([(1.2, {1: 0})], "0:2600"), [])

    def test_two_calls_listed_before_any_identity_are_never_ended_together(self):
        self.assertEqual(self.run_ui([(0, {1: 0, 2: 1})], f"0:2600,{END}"), [])

    def test_one_call_is_unchanged(self):
        self.assertEqual(self.run_ui([(1.2, {1: 0})], f"0:2600,{END}"), [f"flip-call hangup --call {A}"])
        self.assertEqual(self.run_ui([(1.2, {1: 4})], f"0:2600,{CALL}"), [f"flip-call answer --call {A}"])


if __name__ == "__main__":
    unittest.main()
