#!/usr/bin/python3 -B
"""Mutation pass for airplane mode (adapter, flip-flight, radio preference, boot): one single-point breakage at a
time in a private copy of the tree, then the tests that cover it. A mutant is caught when at least one test fails.

    python3 -I -B tools/platform/flight-mode/run_mutations.py [TREE]     (default: a private copy of HEAD)

Prints one line per mutant and the totals. Nothing is written into the repository."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import flight_fixture  # noqa: E402

RILD, COORD, PREF = "test_flight_rild", "test_flight_coordinator", "test_radio_preference"
H, C = "build/tools/rild-flight.h", "build/tools/flip-rild.c"
F, P = "build/rootfs-overlay/usr/local/sbin/flip-flight", "build/rootfs-overlay/usr/local/lib/flip/radio-preference"
W, B = "build/rootfs-overlay/usr/local/sbin/flip-wifi", "build/rootfs-overlay/usr/local/sbin/flip-bt"
R = "build/rootfs-overlay/etc/init.d/flip-radio"
MUTANTS = [
    # adapter: fence, order, refusals, verification, emergency, boot
    ("fence raised only after RF is off", H, "    if (!refusal) flight_off = true;                       /* the fence goes up before anything changes */\n", "", [RILD]),
    ("saved choice ignored by the fence", H, "    return held || flight_saved();", "    return held;", [RILD]),
    ("texts not fenced", H, '!strncmp(text, "AT+CMGS=", 8) || ', "", [RILD]),
    ("raw power-on not fenced", H, '    if (!strncasecmp(text, "AT+EFUN=", 8)) return strcmp(text + 8, "0") != 0;\n', "", [RILD, COORD]),
    ("raw dial not fenced", C, '    if (!strncasecmp(text, "ATD", 3) && flight_fenced()) return flight_reply(fd, "ERROR airplane mode\\n");\n', "", [RILD]),
    ("property written after RF", H, "    int unsaved = flight_property(true);\n    if (callback) flight_step(1);",
     "    if (callback) flight_step(1);", [RILD]),
    ("calls not ended before RF off", H, "    if (calls) flight_step(0);\n", "", [RILD]),
    ("no refusal during an emergency call", H, "emergency_dial_pending || emergency_call_listed || emergency_call_up ?\n        \"ERROR emergency call active\\n\"",
     "0 ?\n        \"ERROR emergency call active\\n\"", [RILD, COORD]),
    ("no refusal in callback mode", H, "!leave_callback && (ecbm_active || scbm_active)", "0", [RILD, COORD]),
    ("callback mode not left", H, "    if (callback) flight_step(1);\n", "", [RILD, COORD]),
    ("listed emergency number not detected", C, "    emergency_call_listed = emergency;\n", "", [RILD]),
    ("dispatched emergency call not remembered", C, "        emergency_call_up = true;\n", "", [RILD, COORD]),
    ("RF state not verified", H, "    while (ril->state(0) != (on ? 10 : 0))", "    while (0)", [RILD]),
    ("fence lifted though RF did not come on", H, "    if (!error) { pthread_mutex_lock(&mutex); flight_off = false; pthread_mutex_unlock(&mutex); }\n    pthread_mutex_unlock(&flight_lock);\n    char line[80]; snprintf(line, sizeof line, \"+FLIPRADIO: airplane mode radio on",
     "    { pthread_mutex_lock(&mutex); flight_off = false; pthread_mutex_unlock(&mutex); }\n    pthread_mutex_unlock(&flight_lock);\n    char line[80]; snprintf(line, sizeof line, \"+FLIPRADIO: airplane mode radio on", [RILD, COORD]),
    ("a held token is reused", H, "    bool free_token = !r->serial || r->completed;", "    bool free_token = true;", [RILD]),
    ("registration kept after RF off", H, "    if (!error) { pthread_mutex_lock(&mutex); radio_lost_locked(); pthread_mutex_unlock(&mutex); }\n", "", [RILD]),
    ("unavailable radio not reported", H, "    int error = state == 1 ? ENODEV : flight_power(false, false);", "    int error = flight_power(false, false);", [RILD, COORD]),
    ("emergency dial does not leave airplane mode", H, "    if (!held && !saved && state != 0) return;", "    return;", [RILD, COORD]),
    ("emergency power without forEcc", H, "    int error = state == 1 ? ENODEV : flight_power(true, true);", "    int error = state == 1 ? ENODEV : flight_power(true, false);", [RILD]),
    ("saved choice kept after an emergency dial", H, "    if (saved && flip_write_file(flight_path(), \"0\\n\", 2, 0600) == FLIP_WRITE_FAILED)", "    if (0)", [RILD, COORD]),
    ("emergency power after the dial", C, "    flight_for_emergency();\n    event(\"+FLIPCALL: emergency dial\");\n    ril->request(ECC_REQUEST, &r->emergency, sizeof r->emergency, r, 0);",
     "    event(\"+FLIPCALL: emergency dial\");\n    ril->request(ECC_REQUEST, &r->emergency, sizeof r->emergency, r, 0);\n    flight_for_emergency();", [RILD]),
    ("Wi-Fi/Bluetooth restore not requested after an emergency dial", H, "        spawn_arguments(restore);\n", "", [COORD]),
    ("backend start ignores the saved choice", C, "    request_radio_power(&power, !airplane, false);", "    request_radio_power(&power, true, false);", [RILD, COORD]),
    ("property not mirrored at backend start", H, "    if (flight_property(saved)) event(\"ERROR airplane property not saved\");", "", [RILD]),
    # coordinator
    ("choice saved after applying", F, "\tsave \"$choice\" || { log \"the choice could not be saved\"; exit 1; }\n\tlocked _apply \"$@\"; result=$?",
     "\tlocked _apply \"$@\"; result=$?\n\tsave \"$choice\" || { log \"the choice could not be saved\"; exit 1; }", [COORD]),
    ("refused choice not put back", F, "\tif [ \"$result\" = 3 ] || [ \"$result\" = 4 ]; then save 0 || log \"the refused choice could not be undone\"; fi\n", "", [COORD]),
    ("data released before asking whether it is allowed", F, "\t\tstate=$(radio \"AT+FLIPRADIO?\" | sed -n 's/^+FLIPRADIO: [0-9],[0-9],\\([0-9]\\)$/\\1/p')", "\t\tstate=0", [COORD]),
    ("a failed Wi-Fi pause is not reported", F, "\t\tflip-wifi pause >/dev/null 2>&1 || { [ $? = 3 ] || failed=1;", "\t\tflip-wifi pause >/dev/null 2>&1 || { [ $? = 3 ] || :;", [COORD]),
    ("a failed cellular change is not reported", F, "\t\tfailed) failed=1 ;;\n", "\t\tfailed) ;;\n", [COORD]),
    ("radios not resumed", F, "\t\tflip-bt resume >/dev/null 2>&1 || { [ $? = 3 ] || failed=1; log \"bluetooth resume failed or not saved\"; }\n", "", [COORD]),
    ("legacy frontend not handled", F, "\t! legacy || request=\"AT+EFUN=$1\"\n", "", [COORD]),
    ("no adapter counted as a failure", F, '*"ERROR radio unavailable"*|*"radio backend unavailable"*|', '*"ERROR radio unavailable"*|', [COORD]),
    ("hotspot left on in airplane mode", F, '\t\t\thotspot_release || { failed=1; log "hotspot not turned off"; }\n', "", [COORD]),
    ("a hotspot that did not stop is not reported", F, 'hotspot_release || { failed=1; log', 'hotspot_release || { log', [COORD]),
    ("tethering context not released", F, "\tfor role in dun mms default; do", "\tfor role in mms default; do", [COORD]),
    ("no lock", F, '\tflock -w "${FLIP_FLIGHT_WAIT:-300}" -E 75 -o "$LOCKS/flip-flight.lock" "$0" "$@"', '\t"$0" "$@"', [COORD]),
    # preferences, scripts, boot
    ("pause loses the on choice before saving the marker", P, "\tpref_set \"airplane-resume-$1\" 1 && pref_set \"autostart-$1\" 0",
     "\tpref_set \"autostart-$1\" 0 && pref_set \"airplane-resume-$1\" 1", [PREF]),
    ("turning on keeps the marker", P, "pref_on() { pref_set \"autostart-$1\" 1 && pref_set \"airplane-resume-$1\" 0; }", "pref_on() { pref_set \"autostart-$1\" 1; }", [PREF, COORD]),
    ("turning off keeps the marker", P, "pref_off() { pref_set \"autostart-$1\" 0 && pref_set \"airplane-resume-$1\" 0; }", "pref_off() { pref_set \"autostart-$1\" 0; }", [PREF, COORD]),
    ("write failure not reported", P, "\t\tmkdir -p \"$PREF_ETC\" && touch \"$PREF_ETC/$1\" && pref_sync", "\t\tmkdir -p \"$PREF_ETC\"; touch \"$PREF_ETC/$1\" 2>/dev/null; true", [PREF]),
    ("Wi-Fi off not saved", W, "_down) internal || pref_off wifi || saved=3; down; preference ;;", "_down) down; preference ;;", [PREF]),
    ("Wi-Fi resume waits for a network", W, "\tif [ -s \"$WPA_CONF\" ]; then rejoin; else", "\tif [ -s \"$WPA_CONF\" ]; then reconnect; else", [PREF]),
    ("Bluetooth resumes whatever was chosen", B, "_resume) if pref_wanted bt; then", "_resume) if true; then", [PREF]),
    ("Bluetooth on not saved", B, "_up) up; pref_on bt || saved=3; preference ;;", "_up) up; preference ;;", [PREF]),
    ("airplane boot starts paused radios", R, "\t\t\t[ \"$airplane\" = 1 ] || \"flip-$name\" resume", "\t\t\t\"flip-$name\" resume", [PREF]),
]
COPY = ("build/tools", "build/rootfs-overlay", "tools/telephony", "tools/platform", "tests")


def main():
    base = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else flight_fixture.export("HEAD")
    caught = 0
    only = os.environ.get("FLIP_FLIGHT_MUTANTS")              # a substring: rerun some mutants only
    for name, path, old, new, tests in MUTANTS:
        if only and only not in name:
            continue
        text = (base / path).read_text()
        if text.count(old) != 1:
            print("BROKEN  %-60s (%d matches in %s)" % (name, text.count(old), path)); continue
        work = Path(tempfile.mkdtemp(prefix="flight-mutant-", dir=os.environ.get("FLIP_FLIGHT_TMP")))
        try:
            for part in COPY:
                shutil.copytree(base / part, work / part, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.o", "*.so"))
            (work / path).write_text(text.replace(old, new))
            failed = []
            for test in tests:
                result = subprocess.run([sys.executable, "-I", "-B", str(HERE / (test + ".py"))], capture_output=True, text=True,
                                        env=dict(os.environ, FLIP_FLIGHT_TREE=str(work)), timeout=1500)
                if result.returncode:
                    failed.append(test)
            caught += bool(failed)
            print("%s  %-60s %s" % ("caught " if failed else "SURVIVED", name, ",".join(failed)), flush=True)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    ran = sum(1 for m in MUTANTS if not only or only in m[0])
    print("mutants: %d, caught: %d, survived: %d" % (ran, caught, ran - caught))
    return 0 if caught == ran else 1


if __name__ == "__main__":
    sys.exit(main())
