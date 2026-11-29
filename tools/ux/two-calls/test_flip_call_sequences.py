"""flip-call's two-call sequences against a recording flip-modem: what is sent, in which order, and what a
refusal at each step leaves. The adapter's own checks (identity, held/active, busy) are tested in tests/test_rild.py;
here the radio answers from a script: `FAIL=<prefix>` refuses commands starting with it, and every AT+FLIPEND
rewrites the calls snapshot to the states in `AFTER_END` (the ended call leaving the list)."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-call"
A, B, C = "0123456789abcdef.1", "0123456789abcdef.2", "0123456789abcdef.3"

MODEM = r'''#!/bin/sh
[ "$1" = at ] || exit 2
printf '%s\n' "$2" >> "$LOG"
case "$2" in "$FAIL"*) [ -n "$FAIL" ] && { echo "ERROR $FAILWHY"; exit 0; } ;; esac
case "$2" in AT+FLIPEND=*) [ -n "$AFTER_END" ] && printf '%s\n' "$AFTER_END" | tr ';' '\n' > "$CALLS" ;; esac
echo OK
'''
AUDIO = '#!/bin/sh\nprintf "audio %s\\n" "$*" >> "$LOG"\n'


def snapshot(*states):
    lines = [str(os.getpid())] + ([f'+FLIPCALL: {s},1,{i + 1},"+1555010010{i}"' for i, s in enumerate(states)]
                                  or ["+FLIPCALL: idle"])
    return "\n".join(lines) + "\n"


class Sequences(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        for name, text in (("flip-modem", MODEM), ("flip-audio-native", AUDIO),
                           ("flip-modemd", "#!/bin/sh\nexit 1\n"), ("flip-call-event", "#!/bin/sh\n")):
            (self.dir / name).write_text(text); (self.dir / name).chmod(0o700)
        self.log, self.calls = self.dir / "log", self.dir / "calls"
        self.env = dict(os.environ, PATH=f"{self.dir}:{os.environ['PATH']}", LOG=str(self.log), CALLS=str(self.calls),
                        FAIL="", FAILWHY="", AFTER_END="")

    def tearDown(self):
        subprocess.run(["rm", "-rf", str(self.dir)])

    def run_call(self, *args, states=(0,), **env):
        self.calls.write_text(snapshot(*states))
        # the helper reads the adapter's snapshot at its fixed path: point it at this test's file
        code = (f"import runpy, sys; sys.argv = ['flip-call'] + {list(args)!r}; "
                f"g = runpy.run_path({str(HELPER)!r}, run_name='flip_call'); g['CALLS'] = {str(self.calls)!r}; "
                "g['OWNER'] = 'flip-call-event'; g['main'].__globals__.update(CALLS=g['CALLS']); "
                "g['call_log'] = lambda *a: None; g['main'].__globals__['call_log'] = g['call_log']\n"
                "import signal; signal.signal(signal.SIGTERM, lambda n, f: sys.exit(143))\n"
                "try:\n    g['main']()\nexcept (OSError, RuntimeError, ValueError) as e:\n"
                "    print(str(e), file=sys.stderr); sys.exit(1)\n")
        result = subprocess.run([sys.executable, "-B", "-c", code], env=dict(self.env, **env), capture_output=True,
                                text=True, timeout=20)
        sent = self.log.read_text().splitlines() if self.log.exists() else []
        self.log.unlink(missing_ok=True)
        return result, sent

    def test_answer_waiting_holds_the_active_call_first_and_keeps_the_route(self):
        result, sent = self.run_call("answer", "--call", B, "--hold", A, states=(0, 5))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sent, [f"AT+FLIPHOLD={A}", f"AT+FLIPANSWER={B}"])      # no "audio call receiver"

    def test_answer_waiting_with_a_held_call_ends_it_first(self):
        result, sent = self.run_call("answer", "--call", C, "--end", B, "--hold", A, states=(0, 1, 5))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sent, [f"AT+FLIPEND={B}", f"AT+FLIPHOLD={A}", f"AT+FLIPANSWER={C}"])

    def test_a_refused_hold_never_answers(self):
        result, sent = self.run_call("answer", "--call", B, "--hold", A, states=(0, 5), FAIL="AT+FLIPHOLD",
                                     FAILWHY="hold failed")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(sent, [f"AT+FLIPHOLD={A}"])

    def test_a_lone_ringing_call_is_answered_as_before(self):
        result, sent = self.run_call("answer", "--call", A, states=(4,))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sent, ["audio call receiver", f"AT+FLIPANSWER={A}"])

    def test_answering_beside_a_held_call_keeps_its_route(self):
        result, sent = self.run_call("answer", "--call", B, states=(1, 5))
        self.assertEqual(sent, [f"AT+FLIPANSWER={B}"])

    def test_swap_holds_then_resumes_and_stops_at_a_refused_hold(self):
        result, sent = self.run_call("swap", "--hold", A, "--resume", B, states=(0, 1))
        self.assertEqual((result.returncode, sent), (0, [f"AT+FLIPHOLD={A}", f"AT+FLIPRESUME={B}"]))
        result, sent = self.run_call("swap", "--hold", A, "--resume", B, states=(0, 1), FAIL="AT+FLIPHOLD",
                                     FAILWHY="call action busy")
        self.assertEqual((result.returncode, sent), (1, [f"AT+FLIPHOLD={A}"]))
        self.assertIn("Busy", result.stderr)

    def test_ending_the_active_call_takes_back_the_lone_held_one_once_it_has_left(self):
        result, sent = self.run_call("hangup", "--call", A, "--resume", B, states=(0, 1), AFTER_END="1;" +
                                     '+FLIPCALL: 1,1,2,"+15550100101"')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sent, [f"AT+FLIPEND={A}", f"AT+FLIPRESUME={B}"])

    def test_no_resume_while_a_call_rings_or_the_ended_call_stays_listed(self):
        result, sent = self.run_call("hangup", "--call", A, "--resume", B, states=(0, 1, 5), AFTER_END="1;" +
                                     '+FLIPCALL: 1,1,2,"+15550100101";+FLIPCALL: 5,1,3,"+15550100102"')
        self.assertEqual(sent, [f"AT+FLIPEND={A}"])
        self.assertEqual(result.returncode, 0)

    def test_a_refused_resume_is_said_but_the_end_stands(self):
        result, sent = self.run_call("hangup", "--call", A, "--resume", B, states=(0, 1), FAIL="AT+FLIPRESUME",
                                     FAILWHY="resume failed", AFTER_END="1;" + '+FLIPCALL: 1,1,2,"+15550100101"')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "OK\n")
        self.assertIn("Held call not resumed", result.stderr)

    def test_every_call_ended_in_order(self):
        result, sent = self.run_call("hangup", "--call", B, "--call", A, states=(0, 5))
        self.assertEqual(sent, [f"AT+FLIPEND={B}", f"AT+FLIPEND={A}"])

    def test_dial_beside_a_call_holds_it_and_takes_it_back_when_the_dial_fails(self):
        result, sent = self.run_call("dial", "+15550100199", "--hold", A, states=(0,))
        self.assertEqual((result.returncode, sent), (0, [f"AT+FLIPHOLD={A}", "ATD+15550100199;"]))
        result, sent = self.run_call("dial", "+15550100199", "--hold", A, states=(0,), FAIL="ATD", FAILWHY="x")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(sent, [f"AT+FLIPHOLD={A}", "ATD+15550100199;", f"AT+FLIPRESUME={A}"])

    def test_dialling_beside_a_held_call_keeps_the_route(self):
        result, sent = self.run_call("dial", "+15550100199", states=(1,))
        self.assertEqual((result.returncode, sent), (0, ["ATD+15550100199;"]))

    def test_a_lone_dial_is_unchanged(self):
        result, sent = self.run_call("dial", "+15550100199", states=())
        self.assertEqual(sent, ["audio call receiver", "ATD+15550100199;"])

    def test_malformed_arguments_send_nothing(self):
        for args in (("swap", "--hold", A), ("answer", "--hold", A), ("hangup", "--call", "x"),
                     ("answer", "--call", A, "--call", B), ("dial", "123", "--resume", A), ("hangup", "--hold", A)):
            with self.subTest(args=args):
                result, sent = self.run_call(*args)
                self.assertEqual((result.returncode, sent), (1, []))


if __name__ == "__main__":
    unittest.main()
