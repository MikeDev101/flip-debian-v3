"""Dial guard in the real radio adapter (flip-rild built with -DFLIP_RILD_HOST_TEST, fake RIL), host only.

Every originating path of THREATS.md is driven through the adapter's socket exactly as clients send it; the
recorder (guard_record.c) shows what reached the fake RIL. Without a policy file the adapter must send exactly
what the same adapter with the guard compiled out sends (guard_fixture.py); with one, emergency candidates and
unlisted numbers must never arrive, and calls already in progress stay controllable (rild-callctl.h).
Synthetic numbers only (+1555010xxxx); emergency strings are only inputs to the fake radio.
    python3 -I -B tools/telephony/dial-guard/test_dial_guard_rild.py [--tree PATH]
"""
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True                 # test-all.sh runs "python3 -I" without -B
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import guard_fixture as F  # noqa: E402
from radio_fixture import wait_for_listener  # noqa: E402

F.take_tree_argument()
TREES = None
REFUSED = "ERROR not allowed\n"
CALL, CALL_NATIONAL, TEXT, OTHER = "+15550100123", "15550100124", "+15550100125", "+15550100999"
POLICY = F.policy_text(calls=[CALL, CALL_NATIONAL], texts=[TEXT])
# Requests the backend makes by itself (status refresh, SMS setup, device policy); never evidence of a client path.
INTERNAL = {"AT+CPIN?", "AT+CEREG?", "AT+CGREG?", "AT+CREG?", "AT+CSQ", "AT+CLCC", "AT+CSMS=1", "AT+CMGF=0",
            "AT+CNMI=1,2,2,1,1"}
WATCHED = {"10", "25", "29", "30", "60", "71", "151", "12", "13", "14", "15", "16", "52", "72", "2084", "2085"}
# Calls in progress, as the interface and flip-call act on them (rild-callctl.h): by the identity the adapter
# published for each call ("+FLIPCALLID: <index>,<identity>"); "{n}" stands for call n's identity at that moment.
# A client's AT+CHLD is refused by the adapter itself (no fake OK), guard or not.
CALL_CONTROL = ["AT+TESTCALLS=1:0,2:1", "AT+CLCC", "AT+CHLD=2", "AT+FLIPHOLD={1}", "AT+FLIPRESUME={2}",
                "AT+FLIPEND={2}", "AT+TESTCALLS=3:4", "AT+CLCC", "AT+FLIPANSWER={3}", "AT+FLIPEND={3}"]
CALL_CONTROL_SENT = [["2084 1"], ["2085 2"], ["60 AT+CHLD=12"], ["60 ATA"], ["60 ATH"]]   # by the identified actions


def setUpModule():
    global TREES
    TREES = F.Trees()
    TREES.rild("a")
    TREES.rild("b")


def tearDownModule():
    TREES.cleanup()


def cmgs(number):
    length, pdu = F.submit_pdu(number)
    return f'AT+CMGS={length},"{pdu}"'


class Adapter:
    def __init__(self, binary, directory, extra=None):
        self.binary, self.dir = binary, Path(directory)
        self.sock = self.dir / "radio.sock"
        self.guard = Path(str(self.sock) + ".dial-guard")
        self.record = self.dir / "record"
        self.env = dict(os.environ, FLIP_MODEM_SOCK=str(self.sock), FLIP_SMS_INBOX=str(self.dir / "inbox"),
                        FLIP_RADIO_SHUTDOWN_MARKER=str(self.dir / "shutting-down"),
                        FLIP_DEVICE_DIR=str(self.dir / "device"), FLIP_TEST_RIL_RECORD=str(self.record),
                        FLIP_USSD_FILE=str(self.dir / "ussd"), FLIP_STK_MENU=str(self.dir / "stk-menu"),
                        **(extra or {}))
        self.start()

    def start(self):
        self.process = subprocess.Popen([str(self.binary)], env=self.env)
        wait_for_listener(self.process, self.sock)
        self._seen = len(self.lines())

    def stop(self):
        self.process.terminate()
        self.process.wait(timeout=5)

    def identity(self, index):
        """The identity the adapter last published for call INDEX."""
        named = [line.split(",", 1)[1] for line in self.events().splitlines()
                 if line.split(" ", 1)[-1].startswith(f"+FLIPCALLID: {index},")]
        if not named:
            raise LookupError(f"call {index} was never published")
        return named[-1]

    def request(self, text, timeout=10):
        text = re.sub(r"\{(\d)\}", lambda match: self.identity(match[1]), text)
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(timeout)
            s.connect(str(self.sock))
            s.sendall(text.encode() + b"\n")
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
        return reply.decode()

    def lines(self):
        try:
            return self.record.read_text().splitlines()
        except FileNotFoundError:
            return []

    def watched(self, lines):
        out = []
        for line in lines:
            code, _, detail = line.partition(" ")
            if code in WATCHED and not (code == "60" and (detail in INTERNAL or detail.startswith(("AT+ERFIDX=", "AT+TEST")))):
                out.append(line)
        return out

    def new(self):
        """Watched requests that reached the fake RIL since the previous call."""
        lines = self.lines()
        fresh, self._seen = lines[self._seen:], len(lines)
        return self.watched(fresh)

    def events(self):
        try:
            return Path(str(self.sock) + ".events").read_text()
        except FileNotFoundError:
            return ""


class GuardCase(unittest.TestCase):
    side = "b"
    extra = {}

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="dial-guard-rild-")
        self.radio = Adapter(TREES.rild(self.side), self.directory.name, self.extra)

    def tearDown(self):
        self.radio.stop()
        self.directory.cleanup()

    def arm(self, text=POLICY, mode=0o644):
        F.write_policy(self.radio.guard, text, mode)

    def refused(self, command, reason=None):
        reply = self.radio.request(command)
        self.assertEqual(reply, REFUSED, command)
        self.assertEqual(self.radio.new(), [], f"{command!r} reached the radio")
        if reason:
            last = [l for l in self.radio.events().splitlines() if "+FLIPGUARD:" in l][-1]
            self.assertIn(f"refused {reason} ", last, command)

    def passed(self, command, expected):
        reply = self.radio.request(command)
        self.assertNotIn("not allowed", reply, command)
        self.assertEqual(self.radio.new(), expected, command)
        return reply


# Every originating path and look-alike from THREATS.md, plus the non-originating actions around them.
SCRIPT = [
    f"ATD{CALL};", f"ATD{CALL_NATIONAL};", f"ATD{CALL[1:]};", f"ATD{OTHER};", "ATD911;", "ATD112;", "ATD 9 1 1;",
    "ATD9-1-1;", "ATD+911;", "ATD08;", "ATD999;", "ATD112,1;", "ATD911p1;", "ATd911;", "ATDL;", "ATD>1;",
    f"ATDT{CALL};", f"ATD*31#{CALL};", f"ATD{CALL},1;", "AT+CSQ;D911", "AT+CMEE=1;D911", "ATE0D911;",
    'AT+CDU="tel:911"', 'AT+CUSD=1,"*100#",15', "AT+CMSS=1", f'AT+CCFC=0,3,"{OTHER}"', f'AT+CTFR="{OTHER}"',
    cmgs(TEXT), cmgs(OTHER), cmgs(CALL), cmgs("911"), "AT+FLIPUSSD=*225#", "AT+FLIPUSSD=", "AT+TESTSTK=call",
    *CALL_CONTROL, "ATA", "ATH", "AT+COPS=0", "AT+TESTECC=5550100777,922",
    "ATD5550100777;", "ATD922;", f"ATD{CALL};", "AT+TESTECC=" + CALL, f"ATD{CALL};",
]


class NormalDiallingUnchanged(unittest.TestCase):
    """No policy file: the adapter sends the fake RIL exactly what it sends with the guard compiled out, and
    answers alike."""

    def run_script(self, side, extra=None):
        with tempfile.TemporaryDirectory(prefix=f"dial-guard-compare-{side}-") as directory:
            radio = Adapter(TREES.rild(side), directory, extra)
            try:
                return [(command, radio.request(command), radio.new()) for command in SCRIPT]
            finally:
                radio.stop()

    def test_every_path_identical_without_policy(self):
        for extra in ({}, {"FLIP_TEST_ECCLIST": "*911,#911,922,*272911"}):
            before, after = self.run_script("a", extra), self.run_script("b", extra)
            self.assertEqual(before, after)
            reached = [r for _, _, records in after for r in records]
            # the comparison is not vacuous: emergency, raw, text, USSD, toolkit and call-control requests all arrived
            for expected in ("151 911", "151 112", "60 ATD+15550100999;", "60 AT+CSQ;D911",
                             "29 *225#", "30 ", "71 0", "60 ATH", "151 +15550100123", *sum(CALL_CONTROL_SENT, [])):
                self.assertIn(expected, reached)
            # These case/presentation variants are genuine emergency dials now; the
            # no-policy comparison must exercise typed151, not pin the former raw escape.
            self.assertIn(("ATd911;", "OK\n", ["151 911"]), after)
            self.assertTrue(any(r.startswith("25 21") for r in reached))


class ComparisonBuild(GuardCase):
    """Side a, which the no-policy comparison above is made against, really has no guard: a policy that would
    refuse everything changes nothing there."""
    side = "a"

    def test_a_policy_has_no_effect_without_the_guard(self):
        self.arm(F.policy_text())
        self.passed(f"ATD{OTHER};", [f"60 ATD{OTHER};"])
        self.passed("ATD911;", ["151 911"])
        self.passed("AT+FLIPUSSD=*225#", ["29 *225#"])
        self.assertNotIn("+FLIPGUARD", self.radio.events())


class Armed(GuardCase):
    def setUp(self):
        super().setUp()
        self.arm()

    def test_listed_numbers_reach_the_radio_unchanged(self):
        self.assertIn("OK", self.passed(f"ATD{CALL};", [f"60 ATD{CALL};"]))
        self.assertIn("OK", self.passed(f"ATD{CALL_NATIONAL};", [f"60 ATD{CALL_NATIONAL};"]))
        length, pdu = F.submit_pdu(TEXT)
        self.assertIn("+CMGS: 73", self.passed(cmgs(TEXT), [f"25 {pdu[2:]}"]))

    def test_emergency_candidates_never_reach_the_radio(self):
        for number in ("911", "112", "000", "08", "110", "118", "119", "999", "+911", "+112"):
            self.refused(f"ATD{number};", "emergency")
        for command in ("ATD 9 1 1;", "ATD9-1-1;", "ATD(112);", "ATD1 1 2;", "ATD911", "ATd911;", "ATD*31#911;", "ATD#31#112;"):   # normalised to an emergency dial
            self.refused(command, "emergency")
        for command in ("ATD112,1;", "ATD911p1;", "ATD911w;", "ATD112#;", "ATD*911;", "ATD#911;", "ATDT911;",
                        "ATD911I;", "ATD**21*911#;"):
            self.refused(command, "malformed")
        for command in ("AT D911;", "ATE0D911;", "AT+CSQ;D911", "AT+CMEE=1;D112", 'AT+CDU="tel:911"',
                        "AT+CDV=911", "AT+CECALL=0"):
            self.refused(command, "raw-command")
        self.refused(cmgs("911"), "emergency")
        self.assertNotIn("TEST emergency dial", self.radio.events())

    def test_unlisted_numbers_and_look_alikes_never_reach_the_radio(self):
        for command in (f"ATD{OTHER};", f"ATD{CALL[1:]};", f"ATD+{CALL_NATIONAL};", f"ATD{CALL[:-1]};", f"ATD{CALL}4;",
                        f"ATD{TEXT};", "ATD5550100;", "ATD0;"):
            self.refused(command, "not-listed")
        for command in (f"ATD{CALL},1;", f"ATD{CALL};;", f"ATD{CALL}", f"ATDT{CALL};", f"ATDP{CALL};", f"ATD{CALL}G;",
                        "ATDL;", "ATDL", "ATD>1;", f"ATD*31#{CALL};", f"ATD#31#{CALL};", "ATD+1 555 0100 123;",
                        "ATD+1-555-0100-123;", f"ATD{CALL} ;"):
            self.refused(command, "malformed")
        for command in (f"ATd{CALL};", f"AT+COPS=0;D{CALL};", f'AT+CCFC=0,3,"{OTHER}"', f'AT+CTFR="{OTHER}"',
                        'AT+CUSD=1,"*100#",15', "AT+CMSS=1", 'AT+CSIM=10,"A0C0000000"', 'AT+CLCK="AO",1,"0000"'):
            self.refused(command, "raw-command")

    def test_texts(self):
        self.refused(cmgs(OTHER), "not-listed")
        self.refused(cmgs(CALL), "not-listed")              # listed for calls only
        self.refused(cmgs(TEXT[1:]), "not-listed")          # national form of a listed text number
        length, pdu = F.submit_pdu(TEXT)
        self.refused(f'AT+CMGS={length},"07915155010099F9{pdu[2:]}"', "malformed")   # another service centre

    def test_service_codes_refused_and_cancel_still_works(self):
        self.refused("AT+FLIPUSSD=*225#", "service-code")
        self.refused("AT+FLIPUSSD=1", "service-code")
        self.assertIn("OK", self.passed("AT+FLIPUSSD=", ["30 "]))
        self.assertIn("+FLIPUSSD: 0", self.radio.request("AT+FLIPUSSD?"))

    def test_toolkit_call_setup_is_declined_and_nothing_else(self):
        self.passed("AT+TESTSTK=call", ["71 0"])
        self.assertIn("+FLIPSTK: call set-up declined", self.radio.events())

    def test_calls_in_progress_can_still_be_handled(self):
        """Hold, resume, end and answer by identity reach the radio while armed, even with an unusable policy."""
        for policy in (POLICY, "x\n"):
            with self.subTest(policy=policy):
                self.arm(policy)
                self.radio.new()
                sent = iter(CALL_CONTROL_SENT)
                for command in CALL_CONTROL:
                    if command.startswith("AT+FLIP"):
                        self.assertEqual(self.passed(command, next(sent)), "OK\n", command)
                    elif command == "AT+CHLD=2":
                        self.assertEqual(self.passed(command, []), "ERROR call action unsupported\n")
                    else:
                        self.assertTrue(self.radio.request(command).endswith("OK\n"), command)
                self.assertEqual(next(sent, None), None)
                self.assertIn("OK", self.passed("ATA", ["60 ATA"]))
                self.assertIn("OK", self.passed("ATH", ["60 ATH"]))
                self.assertIn("OK", self.passed("AT+COPS=0", ["60 AT+COPS=0"]))
                self.radio.request("AT+TESTCALLS=")

    def test_refusal_carries_no_number(self):
        for command in (f"ATD{OTHER};", "ATD911;", cmgs(OTHER), "AT+FLIPUSSD=*225#", f"ATD{CALL},1;"):
            self.assertEqual(self.radio.request(command), REFUSED)
        events = self.radio.events()
        guard = [l for l in events.splitlines() if "+FLIPGUARD:" in l]
        self.assertEqual(len(guard), 5)
        for line in guard:
            self.assertRegex(line, r"^\d+ \+FLIPGUARD: refused [a-z-]+ request=\d+ total=\d+$")
        for secret in ("15550100999", "5550100", "*225#", "911"):
            self.assertNotIn(secret, "\n".join(l.split(" ", 1)[1] for l in guard))
        self.assertNotIn("15550100999", events)

    def test_new_emergency_numbers_from_a_sim_change_are_refused_at_once(self):
        self.passed(f"ATD{CALL};", [f"60 ATD{CALL};"])
        self.radio.request("AT+TESTECC=" + CALL)            # the new SIM/network lists the tester's number
        self.refused(f"ATD{CALL};", "emergency")
        self.radio.request("AT+TESTECC=bad")                 # a malformed update keeps that list
        self.refused(f"ATD{CALL};", "emergency")
        self.radio.request("AT+TESTECC=922,5550100777")
        self.passed(f"ATD{CALL};", [f"60 ATD{CALL};"])
        self.refused("ATD922;", "emergency")
        self.refused("ATD5550100777;", "emergency")

    def test_arming_and_disarming_take_effect_without_restart(self):
        pid = self.radio.process.pid
        self.refused(f"ATD{OTHER};", "not-listed")
        self.radio.guard.unlink()
        self.passed(f"ATD{OTHER};", [f"60 ATD{OTHER};"])
        self.passed("ATD911;", ["151 911"])                  # disarmed: normal emergency routing again
        self.arm(F.policy_text(calls=[OTHER]))
        self.passed(f"ATD{OTHER};", [f"60 ATD{OTHER};"])
        self.refused(f"ATD{CALL};", "not-listed")
        self.arm()
        self.refused(f"ATD{OTHER};", "not-listed")
        self.assertEqual(self.radio.process.pid, pid)

    def test_restart_while_armed_stays_armed(self):
        self.refused(f"ATD{OTHER};")
        for _ in range(2):
            self.radio.stop()
            self.radio.start()
            self.refused(f"ATD{OTHER};", "not-listed")
            self.refused("ATD911;", "emergency")
            self.passed(f"ATD{CALL};", [f"60 ATD{CALL};"])


class ArmedWithPropertyList(GuardCase):
    """The RIL's own property list (ril.ecclist): its numbers are refused even after a radio list arrived, when the
    normal path no longer consults the property."""
    extra = {"FLIP_TEST_ECCLIST": f"*911,#911,922,*272911,{CALL}"}

    def test_property_numbers_refused_even_if_listed(self):
        self.arm()
        self.refused(f"ATD{CALL};", "emergency")
        self.radio.request("AT+TESTECC=933")
        self.refused(f"ATD{CALL};", "emergency")
        self.refused("ATD*911;", "malformed")
        self.refused("ATD922;", "not-listed")
        self.passed(f"ATD{CALL_NATIONAL};", [f"60 ATD{CALL_NATIONAL};"])


class InvalidPolicy(GuardCase):
    def check_everything_refused(self, label):
        for command in (f"ATD{CALL};", "ATD911;", f"ATD{OTHER};", cmgs(TEXT), "AT+FLIPUSSD=*225#", "AT+CUSD=1"):
            start = time.monotonic()
            self.refused(command, "invalid-policy")
            self.assertLess(time.monotonic() - start, 3, label)
        self.assertIn("OK", self.passed("ATH", ["60 ATH"]))
        self.passed("AT+TESTSTK=call", ["71 0"])

    def test_every_kind_of_unusable_policy_refuses_everything(self):
        cases = {
            "garbage": ("x\n", 0o644), "truncated": (POLICY[:-4], 0o644), "empty": ("", 0o644),
            "crlf": (POLICY.replace("\n", "\r\n"), 0o644), "nul": (POLICY.replace("end", "e\0d"), 0o644),
            "trailing": (POLICY + "x", 0o644), "version": (POLICY.replace(" 1\n", " 2\n", 1), 0o644),
            "short number": (F.policy_text(calls=["911"]), 0o644), "group-writable": (POLICY, 0o664),
            "other-writable": (POLICY, 0o666), "too big": (POLICY + "#" * 2000, 0o644),
            "duplicate": (F.policy_text(calls=[CALL, CALL]), 0o644),
        }
        for label, (text, mode) in cases.items():
            with self.subTest(label):
                self.arm(text, mode)
                self.check_everything_refused(label)
        if os.geteuid():
            self.arm(POLICY, 0)
            self.check_everything_refused("unreadable")
        self.radio.guard.unlink()
        target = Path(self.directory.name) / "elsewhere"
        F.write_policy(target, POLICY)
        self.radio.guard.symlink_to(target)
        self.check_everything_refused("symlink")
        self.radio.guard.unlink()
        self.radio.guard.mkdir()
        self.check_everything_refused("directory")
        self.radio.guard.rmdir()
        os.mkfifo(self.radio.guard)
        self.check_everything_refused("fifo")


def preprocessed(path, *defines):
    """The translation unit as the compiler sees it (host headers; -E needs no target library)."""
    result = subprocess.run(["cc", "-E", "-P", *defines, str(path)], capture_output=True, text=True)
    return result.returncode, result.stdout, result.stderr


class SourceShape(unittest.TestCase):
    """What host tests cannot execute: the production branch, the test-only switch and request codes not driven
    above. Checked on the preprocessed adapter, so it follows the code, not its layout."""

    def test_guard_installed_on_both_branches_before_any_request(self):
        """Every time the adapter takes a vendor table (the fake one in the host build, RIL_Init's on the phone),
        the very next thing that runs, apart from the table's version check, puts the guard in front of it."""
        for label, defines in (("phone", []), ("host", ["-DFLIP_RILD_HOST_TEST"])):
            status, unit, error = preprocessed(TREES.b / "build/tools/flip-rild.c", *defines)
            self.assertEqual(status, 0, error)
            install = unit.index("static void dial_guard_install(void)")
            body = slice(install, unit.index("\n}", install))
            assignments = [m for m in re.finditer(r"\bril\s*=(?!=)[^;]*;", unit) if not body.start <= m.start() < body.stop]
            self.assertTrue(assignments, label)
            for assignment in assignments:
                before, found, _ = unit[assignment.end():].partition("dial_guard_install();")
                self.assertTrue(found, (label, assignment[0]))
                between = before.replace("if (", "")
                self.assertNotRegex(between, r"\w\s*\(|ril->(?!version\b)", (label, assignment[0], between))
            self.assertEqual(unit.count("dial_guard_install();"), len(assignments), label)
            if label == "phone":
                self.assertIn('dial_guard_load("/etc/flip/dial-guard", &policy, 0)', " ".join(unit.split()))

    def test_unguarded_switch_is_refused_outside_host_tests(self):
        for source in ("build/tools/flip-rild.c", "build/tools/flip-modemd.c"):
            status, _, error = preprocessed(TREES.b / source, F.UNGUARDED)
            self.assertNotEqual(status, 0, source)
            self.assertIn("only for the host test builds", error, source)
        # and no code but the guard's own sources and these tests names it, so no build script can pass it
        # (documents and stored diffs may: they build nothing)
        allowed = {"tools/telephony/dial-guard/dial_guard.h", "build/tools/rild-dial-guard.h", "build/tools/flip-modemd.c"}
        root = F.source_tree()
        tracked = [] if (root / ".git").exists() else ["--no-index"]      # a tree exported without its history
        listing = subprocess.run(["git", "-C", str(root), "grep", *tracked, "-l", "-F", "FLIP_DIAL_GUARD_TEST_UNGUARDED"],
                                 capture_output=True, text=True)
        self.assertIn(listing.returncode, (0, 1), listing.stderr)
        named = {n for n in listing.stdout.split() if Path(n).suffix not in (".md", ".diff", ".patch")}
        self.assertTrue({"tools/telephony/dial-guard/dial_guard.h"} <= named, named)
        self.assertEqual({n for n in named if not n.startswith("tools/telephony/dial-guard/")} - allowed, set())

    def test_every_request_code_in_the_adapter_is_classified(self):
        unit = (TREES.b / "tools/telephony/dial-guard/dial_guard.c").read_text()
        safe = {int(n) for n in re.search(r"dial_guard_safe_codes\[\] = \{([^}]*)\}", unit)[1].replace("\n", " ").split(",") if n.strip()}
        judged = {10, 25, 29, 60, 71, 151}
        sources = list((TREES.b / "build/tools").glob("rild-*.h")) + [TREES.b / "build/tools/flip-rild.c"]
        found = set()
        for path in sources:
            for argument in re.findall(r"ril->request\(([^,]+),", path.read_text()):
                argument = argument.strip()
                if argument == "ECC_REQUEST":
                    found.add(151)
                elif argument == "code":
                    continue                                   # callctl/stk/simpin: resolved below
                else:
                    for literal in re.findall(r"(?<![=\d])\d+", argument):
                        found.add(int(literal))
        found |= {70, 71}                                   # rild-stk.h stk_send callers
        found |= {2, 3, 6, 42, 43}                          # rild-simpin.h codes
        self.assertEqual(found - safe - judged, set())
        self.assertEqual(safe & judged, set())
        # dial_guard_vendor is the only path to the vendor's request entry
        flat = "\n".join(p.read_text() for p in sources)
        self.assertEqual(flat.count("dial_guard_vendor->request("), 1)
        self.assertEqual(len(re.findall(r"(?<!dial_guard_vendor)->request\(", flat)) - flat.count("ril->request("), 0)


class FlipCall(unittest.TestCase):
    """The script the dialler runs (flip-call dial NUMBER) shows the refusal as "Not allowed"."""

    def test_flip_call_reports_not_allowed(self):
        with tempfile.TemporaryDirectory(prefix="dial-guard-flipcall-") as directory:
            radio = Adapter(TREES.rild("b"), directory)
            try:
                F.write_policy(radio.guard, POLICY)
                client = TREES.modemd("b", str(Path(directory) / "unused-guard"))
                bin_dir = Path(directory) / "bin"
                bin_dir.mkdir()
                (bin_dir / "flip-modem").write_text(f'#!/bin/sh\n[ "$1" = at ] || exit 2\nshift\nexec "{client}" -c "$*"\n')
                (bin_dir / "flip-modemd").write_text(f'#!/bin/sh\nexec "{client}" "$@"\n')   # emergency admission
                (bin_dir / "flip-audio-native").write_text("#!/bin/sh\nexit 0\n")
                for f in bin_dir.iterdir():
                    f.chmod(0o755)
                env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", FLIP_MODEM_SOCK=str(radio.sock))
                script = TREES.b / "build/rootfs-overlay/usr/local/sbin/flip-call"
                for number, code, stream in ((OTHER, 1, "Not allowed"), ("911", 1, "Not allowed"), (CALL, 0, "OK")):
                    result = subprocess.run([sys.executable, "-I", "-B", str(script), "dial", number], env=env,
                                            capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, code, result)
                    # a failed dial also asks the call-audio owner to settle; on a host it is absent ("Call audio:")
                    self.assertEqual((result.stderr if code else result.stdout).strip().splitlines()[-1], stream, result)
                self.assertEqual(radio.new(), [f"60 ATD{CALL};"])
                guard = [line.split(" ", 1)[1] for line in radio.events().splitlines() if "+FLIPGUARD:" in line]
                self.assertEqual([line.rsplit(" ", 1)[0] for line in guard], ["+FLIPGUARD: refused not-listed request=60",
                                                                              "+FLIPGUARD: refused emergency request=151"])
            finally:
                radio.stop()


if __name__ == "__main__":
    unittest.main()
