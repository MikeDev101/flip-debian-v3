#!/usr/bin/env python3
"""The phone lock screen on the real ARM interface (build/gui/flip-ui, qemu-arm) with a stand-in
flip-lock: a credential on disk locks the phone at start before anything is asked; a right code unlocks, a wrong one
says "Wrong PIN" and empties the field; while wrong tries make it wait nothing typed reaches flip-lock; closing
and opening the lid locks it again; the secret
goes on flip-lock's standard input, never in its arguments; no credential, no lock; Emergency stays reachable."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BINARY = ROOT / "build/gui/flip-ui"


def after_last_key(keys):
    """Seconds to exit about 1.2 s after the last key: a toast it causes is still shown (the keyscript starts 1 s in,
    200 ms per key unless a key says :ms)."""
    waits = [int(k.split(":")[1]) if ":" in k else 200 for k in keys.split(",") if k]
    return str(-(-(1000 + sum(waits[:-1]) + 1200) // 1000))


def run(keys, check="OK\n", credential=True, status="pin\n", seconds="5", extra=None, events=(), settings=None,
        texts=None):
    with tempfile.TemporaryDirectory(prefix="lock-screen-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir(); (work / "lock").mkdir()
        if credential:
            (work / "lock/credential").write_text("{}\n")
        (work / "mock/flip-lock.status").write_text(status); (work / "mock/flip-lock.check").write_text(check)
        for name, text in (extra or {}).items():
            (work / "mock" / name).write_text(text)
        for name, value in (settings or {}).items():
            (work / "settings" / name).write_text(f"{value}\n")
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIPUI_JOB_LOG=str(work / "jobs"),
                   FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"),
                   FLIPUI_EVENTS=str(work / "events"))
        (work / "events").touch()

        def produce():                                   # radio events at their times (seconds after start)
            start = time.time()
            for at, line, *files in events:                 # files: stand-in answers changed just before
                time.sleep(max(0, start + at - time.time()))
                for name, text in (files[0] if files else {}).items():
                    (work / "mock" / name).write_text(text)
                with (work / "events").open("a") as file:
                    file.write(f"{int(time.time())} {line}\n")
        writer = threading.Thread(target=produce); writer.start()
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        writer.join()
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        roles = {i["role"]: i.get("text", "") for i in final["items"] if i.get("role")}
        if texts is not None:                            # every text drawn on either display, at every dump
            for line in (work / "dump").read_text().splitlines():
                state = json.loads(line)
                texts.extend(i["text"] for i in state["items"] + state.get("outer", []) if i.get("text"))
        jobs = [l for l in (work / "jobs").read_text().splitlines() if l.startswith("flip-lock")] \
            if (work / "jobs").exists() else []
        return final.get("page", {}).get("title"), roles, jobs


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class LockScreen(unittest.TestCase):
    def test_locked_at_start_and_the_right_code_unlocks(self):
        title, roles, jobs = run("")
        self.assertEqual(title, "Lock code"); self.assertEqual(roles.get("soft-left"), "Emergency")
        self.assertEqual(jobs, ["flip-lock status"])
        title, roles, jobs = run("3,4,5,6,28:900")                    # 2345, OK: right
        self.assertNotEqual(title, "Lock code")
        self.assertEqual(jobs, ["flip-lock status", "flip-lock check"])   # the code is not in the arguments

    def test_a_wrong_code_is_said_and_the_screen_stays(self):
        title, roles, jobs = run("3,4,5,6,28:900", check="#exit 1\n")
        self.assertEqual(title, "Lock code"); self.assertEqual(roles.get("toast"), "Wrong PIN")

    def test_nothing_is_tried_while_wrong_tries_wait(self):
        title, roles, jobs = run("3,4,5,6,28:900,3,4,5,6,28:900", check="#exit 1\nwait 30\n", seconds="6")
        self.assertEqual(title, "Lock code")
        self.assertEqual(jobs.count("flip-lock check"), 1)                # the second try never left the screen

    def test_a_failing_tool_keeps_it_locked(self):
        title, roles, jobs = run("3,4,5,6,28:900", check="#exit 70\n")
        self.assertEqual(title, "Lock code"); self.assertEqual(roles.get("toast"), "Screen lock unavailable")

    def test_closing_and_opening_the_lid_locks_again(self):
        title, _, jobs = run("3,4,5,6,28:900,252=1:800,252=0:800", seconds="6")      # unlocked, lid (key 252) closed, opened
        self.assertEqual(title, "Lock code")
        self.assertEqual(jobs, ["flip-lock status", "flip-lock check"])
        title, _, _ = run("3,4,5,6,28:900,30:800", seconds="5")                    # unlocked: Messages opens
        self.assertEqual(title, "Messages")

    def test_a_call_rings_over_the_lock_and_the_lock_is_there_after(self):
        ring = (1.5, '+FLIPCALL: 4,1,1,"+15550100100"')
        title, _, _ = run("", events=(ring,), seconds="4")
        self.assertNotEqual(title, "Lock code")                         # the incoming call is shown
        title, _, _ = run("", events=(ring, (3.0, "+FLIPCALL: idle")), seconds="5")
        self.assertEqual(title, "Lock code")

    def test_a_message_notice_opens_only_after_the_unlock(self):
        thread, mid = "a" * 64, "b" * 32
        row = f"{thread}\t{mid}\t1\t10:30 AM\t+15550100199\tSee you at noon\t{int(time.time())}\n"
        arrive = (2.0, "+FLIPSMS: received", {"flip-message.notifications-ui": row})
        title, roles, jobs = run("108:2600,28:1200", events=(arrive,), seconds="6")   # OK on the notice
        self.assertEqual(title, "Lock code")
        title, _, _ = run("108:2600,28:1200,3,4,5,6,28:1500", events=(arrive,), seconds="9")   # then unlocked
        self.assertEqual(title, "+15550100199")                         # stock: the chosen one opens after the unlock
        title, _, _ = run("108:2600,28:1200,252=1:800,252=0:800,3,4,5,6,28:1500", events=(arrive,), seconds="10")
        self.assertNotEqual(title, "+15550100199")                      # a dark spell in between: forgotten

    def test_what_notifications_show_while_locked(self):
        """Settings > Notifications "On the lock screen" and "Sensitive notifications" (stock, both on by default)."""
        lid = "252=1:40,108:1500"            # lid closed: the outer display shows (and is dumped 40 ms later)
        shown = []; run(lid, texts=shown)
        self.assertIn("Photo from our walk", shown)                     # the default shows all, as stock
        shown = []; run(lid, settings={"lock_sensitive": 0}, texts=shown)
        self.assertIn("New message", shown); self.assertNotIn("Photo from our walk", shown)
        self.assertNotIn("Alex Rivera", shown)
        shown = []; run(lid, settings={"lock_notifications": 0}, texts=shown)
        self.assertNotIn("Photo from our walk", shown); self.assertNotIn("New message", shown)
        shown = []; run(lid, settings={"lock_notifications": 0}, credential=False, texts=shown)
        self.assertIn("Photo from our walk", shown)                     # no lock: the settings change nothing
        thread, mid = "a" * 64, "b" * 32                                 # a notice while locked, none shown
        row = f"{thread}\t{mid}\t1\t10:30 AM\t+15550100199\tSee you at noon\t{int(time.time())}\n"
        arrive = (2.0, "+FLIPSMS: received", {"flip-message.notifications-ui": row})
        shown = []; run("108:2600", events=(arrive,), seconds="4", settings={"lock_notifications": 0}, texts=shown)
        self.assertNotIn("See you at noon", shown)
        shown = []; run("108:2600", events=(arrive,), seconds="4", texts=shown)
        self.assertIn("See you at noon", shown)

    def test_a_failed_status_is_asked_again(self):
        title, _, jobs = run("", status="#exit 70\n", seconds="8")
        self.assertEqual(title, "Lock code")                            # locked meanwhile (fail closed)
        self.assertGreaterEqual(jobs.count("flip-lock status"), 2)

    def test_no_credential_no_lock(self):
        title, roles, jobs = run("", credential=False)
        self.assertNotEqual(title, "Lock code"); self.assertEqual(jobs, [])

    def test_the_apps_are_closed_and_emergency_opens_the_dialer(self):
        title, _, _ = run("30:800,138:800")                            # Messages and Contacts keys: refused
        self.assertEqual(title, "Lock code")
        title, _, _ = run("139:1200")                                  # Emergency
        self.assertEqual(title, "Emergency call")


SECURITY = "28,7,28:900," + "108," * 6 + "28:900"      # Settings, Security (seventh row)
PIN = "3,4,5,6:600"                                      # 2345


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Settings(unittest.TestCase):
    """Settings > Security > Screen lock (stock "Choose screen lock": None, PIN, Password)."""
    def test_set_a_pin_from_none(self):
        keys = SECURITY + ",28:900,108,28:900," + PIN + ",28:900," + PIN + ",28:1500"     # Screen lock, PIN, new, confirm
        title, _, jobs = run(keys, credential=False, seconds="16")
        self.assertEqual(jobs, ["flip-lock set pin"])                  # the codes on its standard input only
        self.assertEqual(title, "Security")

    def test_set_a_password_with_letters(self):
        word = "3,4,5,6:600"                                           # a password starts on letters: dgjm
        keys = SECURITY + ",28:900,108,108,28:900," + word + ",28:900,3,4,5,6:600,28:1500"
        title, _, jobs = run(keys, credential=False, seconds=after_last_key(keys))
        self.assertEqual(jobs, ["flip-lock set password"]); self.assertEqual(title, "Security")

    def test_confirmation_must_match_and_a_password_needs_a_letter(self):
        keys = SECURITY + ",28:900,108,28:900," + PIN + ",28:900,3,4,5,7:600,28:1200"
        title, roles, jobs = run(keys, credential=False, seconds=after_last_key(keys))
        self.assertEqual((title, roles.get("toast")), ("New PIN", "PINs don't match")); self.assertEqual(jobs, [])
        keys = SECURITY + ",28:900,108,108,28:900,523,523,523:300," + PIN + ",28:1200"   # Password, ### to 123: digits
        title, roles, jobs = run(keys, credential=False, seconds=after_last_key(keys))
        self.assertEqual((title, roles.get("toast")), ("New password", "Must contain a letter")); self.assertEqual(jobs, [])

    def test_change_and_remove_ask_for_the_current_code_first(self):
        unlock = PIN + ",28:900,"                                      # the phone is locked at start: unlock first
        keys = unlock + SECURITY + ",28:900,108,108,28:900"            # Screen lock, Password
        title, _, jobs = run(keys, seconds="14")
        self.assertEqual(title, "Current PIN")
        keys = unlock + SECURITY + ",28:900,103,103,28:900," + PIN + ",28:1500"   # None, current PIN, OK
        title, _, jobs = run(keys, seconds="16", extra={"flip-lock.clear": "OK\n"})
        self.assertEqual(jobs, ["flip-lock status", "flip-lock check", "flip-lock clear"])
        self.assertEqual(title, "Security")
        title, roles, jobs = run(keys, seconds=after_last_key(keys), extra={"flip-lock.clear": "#exit 1\n"})   # wrong PIN
        # stock ConfirmLockPassword: said, and the page stays for another try (it used to drop back to Security)
        self.assertEqual(roles.get("toast"), "Wrong PIN"); self.assertEqual(title, "Current PIN")
        self.assertEqual(jobs, ["flip-lock status", "flip-lock check", "flip-lock clear"])


if __name__ == "__main__":
    unittest.main()
