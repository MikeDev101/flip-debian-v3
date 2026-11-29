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
        self.trace, self.spawned, self.routed, self.lookup_fails = [], [], {"+15550100111"}, False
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
            if args[:2] == ["flip-contacts", "voicemail"]:
                if self.lookup_fails:
                    raise subprocess.TimeoutExpired(args, 2)
                return subprocess.CompletedProcess(args, 0, "1\n" if args[2] in self.routed else "0\n", "")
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


REPO = Path(__file__).resolve().parents[1]
BINARY = REPO / "build/gui/flip-ui"
MORGAN, CASEY = "+15550100101", "+15550100102"      # fixture contacts 2 and 3; 2 is routed below


def interface(keys="", events=(), seconds="5"):
    """flip-ui on the ARM interface (qemu) with the preview fixtures, contact 2 routed to voicemail; EVENTS are radio
    records written 2 s in. Returns (final page title, every text drawn at the end, the contacts file after)."""
    with tempfile.TemporaryDirectory(prefix="route-vm-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(REPO / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        with (work / "contacts").open("a") as store:
            store.write("R 2\t0\t1\n")
        (work / "settings").mkdir()
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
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
        return final.get("page", {}).get("title"), texts, (work / "contacts").read_text()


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
