"""Dial guard in the bootstrap frontend flip-modemd (raw AT straight to the modem port), host only.

A pseudo-terminal stands in for the modem and records every line written to it. Without a policy file the
patched frontend must write exactly what HEAD writes; with one, only listed calls/texts and the fixed
non-originating command shapes may reach the port. Synthetic numbers only.
    python3 -I -B tools/telephony/dial-guard/test_dial_guard_modemd.py [--tree PATH]
"""
import os
from pathlib import Path
import pty
import select
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True                 # test-all.sh runs "python3 -I" without -B
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import guard_fixture as F  # noqa: E402
from radio_fixture import wait_for_listener  # noqa: E402

F.take_tree_argument()
TREES = GUARD_DIR = None
REFUSED = "ERROR not allowed\n"
CALL, TEXT, OTHER = "+15550100123", "+15550100125", "+15550100999"
POLICY = F.policy_text(calls=[CALL], texts=[TEXT])
BOOTSTRAP = ["ATE0Q0V1", "AT+CMEE=1", "AT+CMER=1,0,0,2,0", "AT+EBOOT=0", "AT+ICCID=1", "AT+ESIMS=1", "AT+EIAREG=1",
             "AT+ECCAUSE=1", "AT+EDSBP=2", "AT+EGTYPE=1", "AT+EFUN=1", "AT+CMGF=1", "AT+CNMI=2,1,0,0,0", "AT+CLIP=1",
             "AT+CRC=1", "AT+CEREG=3", "AT+CREG=2", "AT+ECSQ=1", "AT+CSQ", "AT+EDALLOW=2,1", "AT+ECNCFG=1,0,,0",
             "AT+EDALLOW=1"]


def setUpModule():
    global TREES, GUARD_DIR
    TREES = F.Trees()
    GUARD_DIR = tempfile.TemporaryDirectory(prefix="dial-guard-modemd-policy-")
    for side in ("a", "b"):
        TREES.modemd(side, str(Path(GUARD_DIR.name) / "dial-guard"))


def tearDownModule():
    GUARD_DIR.cleanup()
    TREES.cleanup()


def cmgs(number):
    length, pdu = F.submit_pdu(number)
    return f'AT+CMGS={length},"{pdu}"'


class Frontend:
    def __init__(self, side, directory):
        self.master, self.slave = pty.openpty()
        self.sock = Path(directory) / "modem.sock"
        self.events = Path(directory) / "modem.events"
        self.written, self.stopping = [], threading.Event()
        self.worker = threading.Thread(target=self.modem, daemon=True)
        self.worker.start()
        binary = TREES.modemd(side, str(Path(GUARD_DIR.name) / "dial-guard"))
        if self.sock.exists():
            self.sock.unlink()
        self.process = subprocess.Popen([str(binary), os.ttyname(self.slave), str(self.sock)],
                                        env=dict(os.environ, FLIP_MODEM_EVENTS=str(self.events)),
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_for_listener(self.process, self.sock)

    def modem(self):
        pending = b""
        while not self.stopping.is_set():
            if not select.select([self.master], [], [], .05)[0]:
                continue
            try:
                pending += os.read(self.master, 4096)
            except OSError:
                return
            while b"\r" in pending:
                line, pending = pending.split(b"\r", 1)
                self.written.append(line.decode(errors="replace"))
                os.write(self.master, b"+CSQ: 15,99\r\nOK\r\n" if line == b"AT+CSQ" else b"OK\r\n")

    def request(self, text):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(str(self.sock))
            s.sendall(text.encode() + b"\n")
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
        return reply.decode()

    def close(self):
        self.process.terminate()
        self.process.wait(timeout=3)
        self.stopping.set()
        self.worker.join(timeout=2)
        os.close(self.master)
        os.close(self.slave)


SCRIPT = BOOTSTRAP + [f"ATD{CALL};", f"ATD{OTHER};", "ATD911;", "ATD112;", "ATD 911;", "atd911;", "ATd911;", "A/",
                      "ATDL;", f"ATD{CALL},1;", "AT+CSQ;D911", "ATE0D911;", 'AT+CUSD=1,"*100#",15', 'AT+CDU="tel:911"',
                      cmgs(TEXT), cmgs(OTHER), "AT+CHLD=1", "ATA", "ATH", "AT+CLCC", "AT+FLIPECC=911"]


class Modemd(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="dial-guard-modemd-")
        self.guard = Path(GUARD_DIR.name) / "dial-guard"
        for leftover in (self.guard,):
            if leftover.is_symlink() or leftover.is_file():
                leftover.unlink()

    def tearDown(self):
        if self.guard.exists() or self.guard.is_symlink():
            self.guard.unlink()
        self.directory.cleanup()

    def run_script(self, side, script):
        frontend = Frontend(side, self.directory.name)
        try:
            out = []
            for command in script:
                before = len(frontend.written)
                reply = frontend.request(command)
                out.append((command, reply, frontend.written[before:]))
            return out
        finally:
            frontend.close()

    def test_without_policy_every_line_reaches_the_modem_as_before(self):
        before, after = self.run_script("a", SCRIPT), self.run_script("b", SCRIPT)
        self.assertEqual(before, after)
        self.assertEqual([w for _, _, written in after for w in written], SCRIPT)   # nothing filtered or added

    def test_comparison_build_has_no_guard(self):
        """Side a, which the comparison above is made against, really has no guard: an armed policy changes nothing."""
        F.write_policy(self.guard, F.policy_text())
        script = [f"ATD{OTHER};", "ATD911;", cmgs(OTHER)]
        self.assertEqual([w for _, _, written in self.run_script("a", script) for w in written], script)

    def test_armed(self):
        F.write_policy(self.guard, POLICY)
        refused = [f"ATD{OTHER};", "ATD911;", "ATD112;", "ATD 911;", "atd911;", "ATd911;", "A/", "ATDL;",
                   f"ATD{CALL},1;", f"ATD{CALL}", "AT+CSQ;D911", "ATE0D911;", 'AT+CUSD=1,"*100#",15', 'AT+CDU="tel:911"',
                   cmgs(OTHER), cmgs(CALL), cmgs("911"), "AT+FLIPECC=911", "AT+CMSS=1",
                   f"ATD{CALL};", cmgs(TEXT)]          # listed, but this legacy frontend has no emergency list
        passed = BOOTSTRAP + ["AT+CHLD=1", "ATA", "ATH", "AT+CLCC"]
        results = self.run_script("b", refused + passed)
        for command, reply, written in results[:len(refused)]:
            self.assertEqual((reply, written), (REFUSED, []), command)
        for command, reply, written in results[len(refused):]:
            self.assertEqual(written, [command])
            self.assertTrue(reply.endswith("OK\n"), (command, reply))

    def test_listed_number_still_refused_in_legacy_mode(self):
        """flip-modemd holds no current emergency list, so while armed it refuses every
        call and text, even one the policy lists; the event says why; read-only and call-control lines pass."""
        F.write_policy(self.guard, POLICY)
        frontend = Frontend("b", self.directory.name)
        try:
            for command in (f"ATD{CALL};", cmgs(TEXT)):
                self.assertEqual(frontend.request(command), REFUSED, command)
            for command in ("AT+CLCC", "ATH", "AT+CHLD=1"):
                self.assertTrue(frontend.request(command).endswith("OK\n"), command)
            self.assertEqual(frontend.written, ["AT+CLCC", "ATH", "AT+CHLD=1"])
            guard = [line.split(" ", 1)[1] for line in frontend.events.read_text().splitlines() if "+FLIPGUARD:" in line]
            self.assertEqual(guard, ["+FLIPGUARD: refused no-emergency-list"] * 2)
        finally:
            frontend.close()

    def test_invalid_policy_refuses_every_call_and_text(self):
        for text, mode in (("x\n", 0o644), (POLICY, 0o666), (POLICY + "x", 0o644)):
            F.write_policy(self.guard, text, mode)
            results = self.run_script("b", [f"ATD{CALL};", cmgs(TEXT), "ATD911;", "ATH", "AT+CSQ"])
            self.assertEqual([r[1] for r in results[:3]], [REFUSED] * 3)
            self.assertEqual([w for _, _, written in results for w in written], ["ATH", "AT+CSQ"])

    def test_arming_and_disarming_without_restart(self):
        frontend = Frontend("b", self.directory.name)
        try:
            self.assertTrue(frontend.request(f"ATD{OTHER};").endswith("OK\n"))
            F.write_policy(self.guard, POLICY)
            self.assertEqual(frontend.request(f"ATD{OTHER};"), REFUSED)
            self.guard.unlink()
            self.assertTrue(frontend.request(f"ATD{OTHER};").endswith("OK\n"))
            self.assertEqual(frontend.written, [f"ATD{OTHER};", f"ATD{OTHER};"])
        finally:
            frontend.close()


if __name__ == "__main__":
    unittest.main()
