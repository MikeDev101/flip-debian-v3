"""Settings > Calls, the real GUI under qemu with the radio adapter's AT+FLIPSS answers as a fixture
(flip-modemd -c-): what the screen asks and sends, in stock's order, is read from the mocked jobs' standard input.
Forwarding reads the four reasons one after the other; Turn on sends the number and reads it back; a refusal stops
the reading (stock); Call waiting reads and flips; a carrier that hides forwarding has no row for it."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
OK, DOWN, LEFT, BACK = 28, 108, 139, 158
SETTINGS = "28:900,7:300,28:1200"                         # Menu, Settings (key 6), Open
CALL_SETTINGS = SETTINGS + "," + ",".join(["108:120"] * 2) + ",28:1200"   # Calls, the third row
ANSWERS = ("+FLIPSS: cf,0,0,1,0,\n+FLIPSS: cf,1,0,1,0,\n+FLIPSS: cf,2,1,1,20,+15550100123\n+FLIPSS: cf,3,0,1,0,\n"
           "+FLIPSS: cw,1\nOK\n")


@unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("arm-linux-gnueabihf-gcc"), "ARM tools required")
class CallSettings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["make", "-s", "-C", str(ROOT / "build/gui"), "-j8"], check=True)

    def run_ui(self, keys, answers=ANSWERS, carrier=None, seconds=9, screen=False, delay=0):
        with tempfile.TemporaryDirectory(prefix="flip-call-settings-") as directory:
            root = Path(directory)
            (root / "mock").mkdir(); (root / "events").touch()
            (root / "mock/flip-modemd").write_text(answers)
            extra = {"FLIPUI_MOCK_DELAY_MS": str(delay)} if delay else {}
            if carrier is not None:
                (root / "carrier.json").write_text(carrier); extra["FLIP_CARRIER_CONFIG"] = str(root / "carrier.json")
            env = dict(os.environ, FLIPUI_FAKEFB=str(root / "fb"), FLIPUI_FAKEFB1=str(root / "outer"),
                       FLIPUI_MOCK=str(root / "mock"), FLIPUI_EVENTS=str(root / "events"),
                       FLIPUI_JOB_INPUT_LOG=str(root / "input"), FLIPUI_KEYSCRIPT=keys,
                       FLIPUI_EXIT_AFTER=str(seconds), FLIPUI_THEME="light", FLIPUI_STATE_DUMP=str(root / "dump"),
                       **extra)
            result = subprocess.run(["qemu-arm", str(ROOT / "build/gui/flip-ui")], env=env, capture_output=True,
                                    timeout=seconds + 10)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            if screen:                                  # what is on the screen at the end
                return json.loads((root / "dump").read_text().splitlines()[-1])["items"]
            given = (root / "input").read_text() if (root / "input").exists() else ""
            return [line for line in given.splitlines() if line.startswith("AT+FLIPSS")]

    def test_forwarding_reads_the_four_reasons_in_order(self):
        asked = self.run_ui(f"{CALL_SETTINGS},{DOWN}:120,{DOWN}:120,{DOWN}:200,{OK}:2500")
        self.assertEqual(asked, ["AT+FLIPSS=cf?0", "AT+FLIPSS=cf?1", "AT+FLIPSS=cf?2", "AT+FLIPSS=cf?3"])

    def test_turn_on_sends_the_number_and_reads_it_back(self):
        digits = ",".join(f"{k}:150" for k in (6, 6, 6, 11, 2, 11, 11))          # 5550100
        asked = self.run_ui(f"{CALL_SETTINGS},{DOWN}:120,{DOWN}:120,{DOWN}:200,{OK}:2500,{OK}:1200,{digits},{OK}:2500", seconds=12)
        self.assertIn("AT+FLIPSS=cf,3,0,5550100", asked)
        self.assertEqual(asked[asked.index("AT+FLIPSS=cf,3,0,5550100") + 1], "AT+FLIPSS=cf?0")

    def test_unanswered_turns_off_from_its_page(self):
        asked = self.run_ui(f"{CALL_SETTINGS},{DOWN}:120,{DOWN}:120,{DOWN}:200,{OK}:2500,{DOWN}:150,{DOWN}:150,{OK}:1200,{LEFT}:2500",
                            seconds=12)
        self.assertIn("AT+FLIPSS=cf,0,2", asked)

    def test_a_refusal_stops_the_reading(self):
        asked = self.run_ui(f"{CALL_SETTINGS},{DOWN}:120,{DOWN}:120,{DOWN}:200,{OK}:2500,{OK}:1200", answers="ERROR ss 3\n")
        self.assertEqual(asked, ["AT+FLIPSS=cf?0"])                    # and the rows cannot be opened

    def test_call_waiting_reads_and_flips(self):
        asked = self.run_ui(f"{CALL_SETTINGS},{DOWN}:120,{DOWN}:120,{DOWN}:120,{DOWN}:200,{OK}:2500,{OK}:2500", seconds=12)
        self.assertEqual(asked, ["AT+FLIPSS=cw?", "AT+FLIPSS=cw,0", "AT+FLIPSS=cw?"])

    def test_a_carrier_that_hides_forwarding_has_no_row(self):
        asked = self.run_ui(f"{CALL_SETTINGS},{DOWN}:120,{DOWN}:120,{DOWN}:200,{OK}:2500",
                            carrier='{"call_forwarding_visibility_bool": false}')   # the fourth row is Call waiting then
        self.assertEqual(asked, ["AT+FLIPSS=cw?"])                      

    # Truthful states (phone 2026-11-23: a refused Call waiting drew an Off switch, a dead Change and a clipped error).
    FORWARDING = f"{CALL_SETTINGS},{DOWN}:120,{DOWN}:120,{DOWN}:200,{OK}:2500"
    WAITING = f"{CALL_SETTINGS},{DOWN}:120,{DOWN}:120,{DOWN}:120,{DOWN}:200,{OK}:2500"

    @staticmethod
    def middle(items):
        return next(i["text"] for i in items if i.get("role") == "soft-middle")

    def assert_refused(self, items):
        error = [i for i in items if i.get("text") == "Network or SIM card error"]
        self.assertEqual(len(error), 1, items)                       # once, in place of the rows
        self.assertNotIn("cut", error[0])                            # whole, never clipped
        self.assertEqual(self.middle(items), "")                     # nothing to change
        texts = [i.get("text") for i in items]
        self.assertNotIn("Off", texts)

    def test_refused_forwarding_shows_the_whole_error_and_no_change(self):
        self.assert_refused(self.run_ui(self.FORWARDING, answers="ERROR ss 38\n", screen=True))

    def test_refused_call_waiting_shows_the_whole_error_and_no_change(self):
        items = self.run_ui(self.WAITING, answers="ERROR ss 38\n", screen=True)
        self.assert_refused(items)
        self.assertNotIn("During a call, notify me of incoming calls", [i.get("text") for i in items])   # no row with an unknown switch

    def test_call_waiting_without_its_value_is_not_off(self):
        self.assert_refused(self.run_ui(self.WAITING, answers="OK\n", screen=True))
        self.assert_refused(self.run_ui(self.WAITING, answers="+FLIPSS: cw,x\nOK\n", screen=True))

    def test_forwarding_answered_with_no_entry_is_off(self):
        # RIL 33 may succeed with an empty list: stock reads no voice entry as disabled (not unavailable)
        items = self.run_ui(self.FORWARDING, answers="OK\n", screen=True)
        self.assertEqual([i.get("text") for i in items].count("Off"), 4, items)
        self.assertEqual(self.middle(items), "Change")

    def test_an_unreadable_forwarding_line_is_not_off(self):
        self.assert_refused(self.run_ui(self.FORWARDING, answers="+FLIPSS: cf,0,7,1,0,\nOK\n", screen=True))
        self.assert_refused(self.run_ui(self.FORWARDING, answers="+FLIPSS: cf,0,x\nOK\n", screen=True))

    def test_while_reading_there_is_nothing_to_change(self):
        for keys in (self.FORWARDING, self.WAITING):
            items = self.run_ui(keys, answers="#hang\n", screen=True)
            self.assertIn("Reading settings...", [i.get("text") for i in items])
            self.assertEqual(self.middle(items), "")

    # Texts the person needs whole (phone 2026-12-29: "During a call, notify me..."; "Forwarding all calls to +15555...").
    def assert_whole(self, items, *texts):
        for text in texts:
            found = [i for i in items if i.get("text") == text]
            self.assertTrue(found, (text, items))
            for item in found:
                self.assertNotIn("truncated", item); self.assertNotIn("cut", item)

    def test_call_waiting_says_its_whole_sentence(self):
        for answer in ("+FLIPSS: cw,1\nOK\n", "+FLIPSS: cw,0\nOK\n"):
            self.assert_whole(self.run_ui(self.WAITING, answers=answer, screen=True),
                              "During a call, notify me of incoming calls")

    @staticmethod
    def forwarded_to(number):
        return "".join(f"+FLIPSS: cf,{r},1,1,0,{number}\n" for r in range(4)) + "OK\n"

    def test_forwarding_shows_the_whole_number(self):
        items = self.run_ui(self.FORWARDING, answers=self.forwarded_to("+15555550123"), screen=True)
        self.assert_whole(items, "Forwarding all calls to +15555550123", "Forwarding to +15555550123")
        self.assertEqual([i.get("text") for i in items].count("Forwarding to +15555550123"), 3)

    def test_the_longest_number_is_whole_and_the_focused_row_stays_in_view(self):
        longest = "+" + "555012355501235550123555012355501235550"         # 40 characters, the most a row can hold
        # down to the lowest row at once, while the network has still to answer
        keys = f"{CALL_SETTINGS},{DOWN}:120,{DOWN}:120,{DOWN}:200,{OK}:300,{DOWN}:100,{DOWN}:100,{DOWN}:2500"
        items = self.run_ui(keys, answers=self.forwarded_to(longest), screen=True, delay=600)
        focused = [i for i in items if i.get("focused")]
        self.assert_whole(focused, "When unreachable", "Forwarding to " + longest)

    def test_read_settings_offer_change(self):
        self.assertEqual(self.middle(self.run_ui(self.FORWARDING, screen=True)), "Change")
        self.assertEqual(self.middle(self.run_ui(self.WAITING, screen=True)), "Change")


if __name__ == "__main__":
    unittest.main()
