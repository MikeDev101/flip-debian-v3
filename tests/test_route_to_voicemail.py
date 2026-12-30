"""Stock Contacts "Route to voicemail" in the ring hook (flip-call-event): a ringing call from a routed
contact never rings and is ended once, by its own identity, through `flip-call route` (logged Missed, as AOSP's
DirectToVoicemailCallFilter); any other caller, a failed lookup or a call the hook cannot name rings as before."""
from pathlib import Path
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "build/rootfs-overlay/usr/local"
EVENT = ROOT / "sbin/flip-call-event"
ID1, ID2 = "0123456789abcdef.7", "0123456789abcdef.8"
RING = ("ring", "/usr/share/flip/ringtones/1.wav")


class RouteToVoicemail(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(); self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.trace, self.spawned, self.routed, self.blocked, self.lookup_fails = [], [], {"+15550100111"}, set(), False
        self.path("/proc/123/comm").write_text("flip-rild\n")
        with patch.object(sys, "path", [str(ROOT / "lib/flip"), *sys.path]):
            self.main = runpy.run_path(str(EVENT))["main"]
        self.main.__globals__.update(Path=self.path, open=lambda name, mode: self.path(name).open(mode),
                                     audio=self.audio, CallStore=lambda: self)

    def path(self, name):
        return self.root / str(name).lstrip("/").replace("/", "-")

    def audio(self, *args):
        self.trace.append(args)
        return subprocess.CompletedProcess(args, 0, "call=0 output=1\nOK\n")

    def sync(self):
        pass

    def close(self):
        pass

    def run_hook(self, calls, journal):
        self.path("/run/flip-modem.sock.calls").write_text("123\n" + "".join(c + "\n" for c in calls))
        self.path("/run/flip-modem.events").write_text("".join(f"1700000000 {e}\n" for e in journal))

        def lookup(args, **kwargs):
            if args[:2] == ["flip-contacts", "screen"]:
                if self.lookup_fails:
                    raise subprocess.TimeoutExpired(args, 2)
                return subprocess.CompletedProcess(args, 0, "2\n" if args[2] in self.blocked else "1\n" if args[2] in self.routed else "0\n", "")
            return subprocess.CompletedProcess(args, 0, "0\n", "")
        with patch.object(subprocess, "run", side_effect=lookup), \
                patch.object(subprocess, "Popen", side_effect=lambda args, **kw: self.spawned.append(args)):
            self.main()
        return self.trace

    ringing = ['+FLIPCALL: 4,1,1,"+15550100111"']
    named = ["+FLIPCALLID: 1," + ID1, '+FLIPCALL: 4,1,1,"+15550100111"']

    def test_a_routed_caller_never_rings_and_is_ended_once_by_identity(self):
        self.assertNotIn(RING, self.run_hook(self.ringing, self.named))
        self.assertEqual(self.spawned, [["flip-call", "route", "--call", ID1]])
        self.run_hook(self.ringing, self.named)                         # the hook runs again: not ended twice
        self.assertEqual(len(self.spawned), 1)
        self.run_hook(["+FLIPCALL: idle"], self.named + ["+FLIPCALL: idle"])   # idle: the marks are cleared
        self.assertFalse(self.path("/run/flip-call-routed").exists())

    def test_a_blocked_or_withheld_caller_is_ended_as_blocked(self):
        for peer in ("+15550100333", ""):
            with self.subTest(peer):
                self.blocked = {peer}; self.spawned.clear(); self.trace.clear()
                ringing = f'+FLIPCALL: 4,1,1,"{peer}"'
                self.assertNotIn(RING, self.run_hook([ringing], ["+FLIPCALLID: 1," + ID1, ringing]))
                self.assertEqual(self.spawned, [["flip-call", "block", "--call", ID1]])
                self.run_hook(["+FLIPCALL: idle"], [])

    def test_a_planted_routing_folder_is_never_used(self):
        """/run/flip-call-routed is root's folder (flip_run.directory): a link another user planted there is
        refused (the call is not ended through it) and what it names stays empty."""
        elsewhere = self.root / "elsewhere"; elsewhere.mkdir()
        self.path("/run/flip-call-routed").symlink_to(elsewhere)
        self.run_hook(self.ringing, self.named)
        self.assertEqual(self.spawned, []); self.assertEqual(list(elsewhere.iterdir()), [])

    def test_any_other_caller_rings(self):
        self.routed = set()
        self.assertIn(RING, self.run_hook(self.ringing, self.named)); self.assertEqual(self.spawned, [])

    def test_a_failed_lookup_or_an_unnamed_call_rings(self):
        self.lookup_fails = True
        self.assertIn(RING, self.run_hook(self.ringing, self.named)); self.assertEqual(self.spawned, [])
        self.lookup_fails = False; self.trace.clear()
        self.assertIn(RING, self.run_hook(self.ringing, ['+FLIPCALL: 4,1,1,"+15550100111"']))   # no identity
        self.assertEqual(self.spawned, [])

    def test_only_the_routed_call_is_ended_while_another_is_active(self):
        calls = ['+FLIPCALL: 0,0,1,"+15550100222"', '+FLIPCALL: 5,1,2,"+15550100111"']
        journal = ["+FLIPCALLID: 1," + ID1, calls[0], "+FLIPCALLID: 2," + ID2, calls[1]]
        self.run_hook(calls, journal)
        self.assertEqual(self.spawned, [["flip-call", "route", "--call", ID2]])

    def test_an_identity_from_before_idle_is_never_used(self):
        journal = ["+FLIPCALLID: 1," + ID1, '+FLIPCALL: 4,1,1,"+15550100111"', "+FLIPCALL: idle",
                   '+FLIPCALL: 4,1,1,"+15550100111"']
        self.assertIn(RING, self.run_hook(self.ringing, journal)); self.assertEqual(self.spawned, [])


class CallAction(unittest.TestCase):
    """flip-call: a blocked caller's call is noted as blocked before it is ended; an emergency number dialled is noted."""
    def setUp(self):
        with patch.object(sys, "path", list(sys.path)):
            self.call = runpy.run_path(str(ROOT / "sbin/flip-call"))
        self.did = []
        self.call["main"].__globals__.update(call_log=lambda *a: self.did.append(a), modem=lambda *a: self.did.append(a), settle_audio=lambda: None)

    def run_main(self, *args):
        with patch.object(sys, "argv", ["flip-call", *args]), patch("builtins.print"):
            self.call["main"]()
        return self.did

    def test_block_is_noted_then_ended(self):
        self.assertEqual(self.run_main("block", "--call", ID1), [("block", ID1), ("AT+FLIPEND=" + ID1,)])
        self.did.clear()
        self.assertEqual(self.run_main("route", "--call", ID1), [("AT+FLIPEND=" + ID1,)])

    def test_an_emergency_number_is_noted_and_never_stops_the_call(self):
        with tempfile.TemporaryDirectory() as folder:
            for candidate, note, expected in (("false", "a", False), ("true", "b", True), ("true", "missing/c", False)):
                self.call["main"].__globals__["EMERGENCY"] = f"{folder}/{note}"
                answer = subprocess.CompletedProcess([], 0, f'{{"candidate":{candidate},"admission":1}}\nOK\n', "")
                with patch.object(subprocess, "run", return_value=answer), patch("builtins.print"):
                    self.assertEqual(self.call["emergency_admission"]("911"), candidate == "true")
                self.assertEqual(Path(folder, note).exists(), expected)


REPO = Path(__file__).resolve().parents[1]
BINARY = REPO / "build/gui/flip-ui"
MORGAN, CASEY = "+15550100101", "+15550100102"      # fixture contacts 2 and 3; 2 is routed below


def interface(keys="", events=(), seconds="5", settings={}):
    """flip-ui on the ARM interface (qemu) with the preview fixtures, contact 2 routed to voicemail; EVENTS are radio
    records written 2 s in. Returns (final page title, every text drawn at the end, the contacts file after)."""
    with tempfile.TemporaryDirectory(prefix="route-vm-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(REPO / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        with (work / "contacts").open("a") as store:
            store.write("R 2\t0\t1\n")
        (work / "settings").mkdir()
        for name, value in settings.items():
            (work / "settings" / name).write_text(value)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIP_EMERGENCY_CALL=str(work / "emergency"),
                   FLIPUI_EVENTS=str(work / "events"), FLIP_LOCK_DIR=str(work / "lock"))

        def produce():
            time.sleep(2)
            with (work / "events").open("a") as file:
                file.write("".join(f"{int(time.time())} {e}\n" for e in events))
        writer = threading.Thread(target=produce); writer.start()
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        writer.join()
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        texts = [i["text"] for i in final["items"] + final.get("outer", []) if i.get("text")]
        kept = {p.name: p.read_text() for p in (work / "settings").iterdir() if p.is_file()} if settings else (work / "contacts").read_text()
        return final.get("page", {}).get("title"), texts, kept


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class CallScreen(unittest.TestCase):
    def test_a_routed_call_shows_nothing_another_one_rings(self):
        title, texts, _ = interface(events=("+FLIPCALLID: 1," + ID1, f'+FLIPCALL: 4,1,1,"{MORGAN}"'))
        self.assertNotEqual(title, "Incoming call"); self.assertNotIn("Morgan Chen", texts)
        title, texts, _ = interface(events=("+FLIPCALLID: 1," + ID1, f'+FLIPCALL: 4,1,1,"{CASEY}"'))
        self.assertEqual(title, "Incoming call"); self.assertIn("Casey Patel", texts)

    def test_a_routed_call_the_hook_cannot_name_is_shown(self):
        title, texts, _ = interface(events=(f'+FLIPCALL: 4,1,1,"{MORGAN}"',))   # no identity: it rings, so shown
        self.assertEqual(title, "Incoming call")

    def test_a_blocked_call_shows_nothing(self):
        for number, settings in ((CASEY, {"blocked_numbers": CASEY[2:] + "\n"}), ("", {"call_filter": "2"}), ("+15550100999", {"call_filter": "2"})):
            title, texts, _ = interface(events=("+FLIPCALLID: 1," + ID1, f'+FLIPCALL: 4,1,1,"{number}"'), settings=settings)
            self.assertNotEqual(title, "Incoming call")
        title, texts, _ = interface(events=("+FLIPCALLID: 1," + ID1, f'+FLIPCALL: 4,1,1,"{CASEY}"'), settings={"call_filter": "2"})
        self.assertEqual(title, "Incoming call")

    page = "28:900,7:300,28:1200," + "108:120," * 11 + "28:1200,108:200,108:200,28:900"        # Settings, Call settings, Blocked calls

    def test_who_may_ring_is_chosen(self):
        title, texts, _ = interface(self.page, seconds="7", settings={"x": ""})
        self.assertEqual(title, "Blocked calls"); self.assertNotIn("Block unknown", texts); self.assertIn("None", texts)
        _, texts, kept = interface(self.page + ",28:400,108:300,28:500,108:300,108:300,28:500", seconds="10", settings={"x": ""})
        self.assertEqual((kept.get("call_filter"), kept.get("call_filter_restricted"), kept.get("call_filter_unknown")), ("1\n", "1\n", None))
        self.assertIn("Block unknown", texts)
        _, texts, kept = interface(self.page + ",28:400,108:300,108:300,28:500", seconds="9", settings={"x": ""})
        self.assertEqual(kept.get("call_filter"), "2\n"); self.assertNotIn("Block unknown", texts)

    def test_numbers_are_blocked_and_unblocked(self):
        lists = self.page + ",108:300,28:700"
        title, texts, kept = interface(lists + ",28:700,6:150,6:150,6:150,2:150,2:150,2:150,2:150,28:900", seconds="11", settings={"x": ""})
        self.assertEqual((title, kept.get("blocked_numbers")), ("Blocked numbers", "5551111\n"))
        title, texts, kept = interface(lists + ",28:700,28:900", seconds="10", settings={"blocked_numbers": f"{CASEY[2:]}\n{MORGAN}\n"})
        self.assertEqual(kept["blocked_numbers"], MORGAN + "\n"); self.assertIn("Morgan Chen", texts)

    def test_the_contact_options_route_and_unroute(self):
        open_morgan = "138:1200," + "108," * 5 + "28:1000"            # Contacts, the 6th by name, open
        title, texts, _ = interface(open_morgan + ",139:900", seconds="6")
        self.assertIn("Unroute to voicemail", texts)
        title, texts, store = interface(open_morgan + ",139:900," + "108," * 4 + "28:1000", seconds="7")
        self.assertNotIn("R 2\t0\t1", store)                          # unrouted, saved
        title, texts, _ = interface("138:1200," + "108," * 1 + "28:1000,139:900", seconds="6")   # Casey: not routed
        self.assertIn("Route to voicemail", texts)


if __name__ == "__main__":
    unittest.main()
