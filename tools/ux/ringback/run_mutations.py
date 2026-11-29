"""Break-then-restore mutations of outgoing ringback; each must make test_ringback.py fail.

    python3 -B tools/ux/ringback/run_mutations.py <tree> [name ...]

Each mutant is a copy of the tree with one exact text replacement (it must match exactly once); the suite runs
with --failfast against it. Prints one line per mutant and the total; exit 0 only if every mutant is caught."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
AUDIO, HEADER = "build/tools/flip-audiod.c", "build/tools/flip-audiod-ringback.h"
USSD, NITZ, RILD = "build/tools/rild-ussd.h", "build/tools/rild-nitz.h", "build/tools/flip-rild.c"
HOOK = "build/rootfs-overlay/usr/local/sbin/flip-call-event"

MUTANTS = [
    ("M01 tone without speech", HEADER, "if (!call_device || !call_stream) { reply(fd, \"ERROR no call\\n\"); return; }", ""),
    ("M02 call-idle leaves the worker on the closing stream", AUDIO,
     "        ringback_join();                    /* before the call stream it writes into is closed */\n", ""),
    ("M03 route change drops the tone", AUDIO, "int ringback_moves = call_device != device && ringback_playing();",
     "int ringback_moves = 0;"),
    ("M04 route change does not join first", AUDIO, "    if (call_device != device) ringback_join();\n", ""),
    ("M05 route change restarts the cadence", HEADER, "    start->stream = call_stream; start->fd = fd;",
     "    start->stream = call_stream; start->fd = fd; ringback_frame = 0;"),
    ("M06 duplicate request restarts the tone", HEADER,
     "    if (ringback_playing()) { reply(fd, \"OK\\n\"); return; }", "    ringback_stop();"),
    ("M07 loudspeaker in quiet mode", HEADER,
     "    if (call_device == 2 && quiet()) { reply(fd, \"SKIPPED quiet\\n\"); return; }", ""),
    ("M08 stop also ends the ringback", AUDIO, "        if (stop_all || player_owner == wanted) stop_playback();\n",
     "        if (stop_all) ringback_stop();\n        if (stop_all || player_owner == wanted) stop_playback();\n"),
    ("M09 media route ends the ringback", AUDIO, "        output_device = device;\n",
     "        output_device = device; ringback_stop();\n"),
    ("M10 ANSI frequency wrong", HEADER, "{\"us ca\", {{2000, {440, 480}}", "{\"us ca\", {{2000, {440, 490}}"),
    ("M11 every country ANSI", HEADER, "    return &ringback_tones[last];\n}", "    return &ringback_tones[0];\n}"),
    ("M12 cadence off segment wrong", HEADER, "{\"hk\",    {{400, {440, 480}}, {200, {0}}, {400, {440, 480}}, {3000, {0}}}}",
     "{\"hk\",    {{400, {440, 480}}, {200, {0}}, {400, {440, 480}}, {2000, {0}}}}"),
    ("M13 status hides a failed worker", HEADER,
     "static int ringback_playing(void) { return ringback_exists && __atomic_load_n(&ringback_live, __ATOMIC_ACQUIRE); }",
     "static int ringback_playing(void) { return ringback_exists; }"),
    ("M14 no standby after the tone", HEADER, "    if (existed && call_stream) output_standby(call_stream, 0);\n",
     "    (void)existed;\n"),
    ("M15 adapter clears only with no call off-hook (the old rule)", RILD,
     "    int ringback_cleared = !setup && ringback_changed(0, 0);",
     "    int ringback_cleared = !offhook && ringback_changed(0, 0); (void)setup;"),
    ("M16 adapter never clears", RILD, "    int ringback_cleared = !setup && ringback_changed(0, 0);",
     "    int ringback_cleared = 0; (void)setup;"),
    ("M17 serving country not published", NITZ, "    nitz_publish_mcc(mcc);", ""),
    ("M18 stale serving country kept at start", NITZ,
     "__attribute__((constructor)) static void nitz_mcc_reset(void) { nitz_publish_mcc(0); }", ""),
    ("M19 owner ignores the call state", HOOK, "    if not any(state in (2, 3) for state in states):\n        return False\n", ""),
    ("M20 owner ignores the network request", HOOK,
     "        return Path(\"/run/flip-device/ringback\").read_text() == \"1\\n\"", "        return True"),
    ("M21 owner never stops the tone", HOOK, "            elif in_call and re.search(r\"\\bringback=1\\b\", status.stdout):",
     "            elif False:"),
    ("M22 owner ignores the serving country", HOOK, "    if serving:\n        return serving\n", ""),
    ("M23 owner ignores the SIM country", HOOK,
     "    return (mcc(operator[:3]) if isinstance(operator, str) else None) or \"0\"", "    return \"0\""),
    ("M24 owner treats a skipped tone as a failure", HOOK,
     "                if result.returncode and not result.stdout.startswith(\"SKIPPED\"):",
     "                if result.returncode:"),
    ("M25 owner applies the ringer setting", HOOK, "            if ringback_wanted(states):",
     "            if ringback_wanted(states) and not Path(\"/run/flip-call-silenced\").exists():"),
    ("M26 adapter does not run the owner on a radio request", USSD,
     "    if (changed && run_owner) spawn_hook(\"/usr/local/sbin/flip-call-event\");",
     "    (void)run_owner;"),
]


def main():
    tree = Path(sys.argv[1]).resolve()
    wanted = sys.argv[2:]
    scratch = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    caught = run = 0
    for name, path, old, new in MUTANTS:
        if wanted and not any(name.startswith(w) for w in wanted):
            continue
        run += 1
        with tempfile.TemporaryDirectory(prefix="ringback-mutant-", dir=scratch) as copy:
            copy = Path(copy) / "tree"
            shutil.copytree(tree, copy, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            target = copy / path
            text = target.read_text()
            if text.count(old) != 1:
                print(f"{name}: PATTERN MATCHES {text.count(old)} TIMES", flush=True)
                continue
            target.write_text(text.replace(old, new))
            started = time.monotonic()
            result = subprocess.run([sys.executable, "-B", str(HERE / "test_ringback.py"), "--failfast"],
                                    env=dict(os.environ, FLIP_TEST_ROOT=str(copy)), capture_output=True, text=True,
                                    timeout=1800)
            failed = result.returncode != 0
            caught += failed
            first = next((l for l in result.stderr.splitlines() if l.startswith(("FAIL:", "ERROR:"))), "")
            if "setUpClass" in first:            # a build failure is not a caught mutant
                failed = False; caught -= 1; first = "DOES NOT BUILD: " + first
            print(f"{name}: {'CAUGHT' if failed else 'SURVIVED'} ({time.monotonic() - started:.0f} s) {first}", flush=True)
    print(f"caught {caught}/{run}", flush=True)
    return 0 if caught == run else 1


if __name__ == "__main__":
    sys.exit(main())
