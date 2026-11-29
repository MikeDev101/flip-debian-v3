"""Mutation pass for the dial guard: break the guard one way at a time in a private copy of the tree (side b of
guard_fixture.py; side a, the guard compiled out, stays intact) and show that the tests (unit, adapter, frontend,
MMS) fail. Not a unit test itself (slow): run on demand.
    python3 -I -B tools/telephony/dial-guard/run_mutations.py [--tree PATH]
Prints one line per mutation: CAUGHT (by which suites) or SURVIVED, and the totals. Exit status = survivors that
were not declared equivalent below.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True                 # test-all.sh runs "python3 -I" without -B
sys.path.insert(0, str(HERE))
import guard_fixture as F  # noqa: E402

F.take_tree_argument()
UNIT = "tools/telephony/dial-guard/dial_guard.c"
HEADER = "tools/telephony/dial-guard/dial_guard.h"
SHIM = "build/tools/rild-dial-guard.h"
RILD = "build/tools/flip-rild.c"
MODEMD = "build/tools/flip-modemd.c"
USSD = "build/tools/rild-ussd.h"
MMS = "tools/telephony/mms/flip-mms"
SUITES = ["test_dial_guard_unit.py", "test_dial_guard_rild.py", "test_dial_guard_modemd.py", "test_dial_guard_mms.py"]

# (name, file, old, new, equivalent): "equivalent" marks a mutant expected to survive because it cannot change
# behaviour under the guard's other rules; it is still run and reported.
MUTATIONS = [
    ("emergency dial passes", UNIT, "case 151: return DIAL_GUARD_EMERGENCY;", "case 151: return DIAL_GUARD_PASS;", False),
    ("raw AT path not checked", UNIT, "return dial_guard_line_at(g, arguments[0], emergency, context);", "return DIAL_GUARD_PASS;", False),
    ("SMS path not checked", UNIT, "return dial_guard_sms(g, arguments[0], arguments[1], emergency, context);", "return DIAL_GUARD_PASS;", False),
    ("USSD passes", UNIT, "case 29: return DIAL_GUARD_SERVICE_CODE;", "case 29: return DIAL_GUARD_PASS;", False),
    ("toolkit accept passes", UNIT, "case 71: return data && size == sizeof(int) && !*(const int *)data ? DIAL_GUARD_PASS : DIAL_GUARD_TOOLKIT;", "case 71: return DIAL_GUARD_PASS;", False),
    ("unknown request codes pass", UNIT, "default: return DIAL_GUARD_UNKNOWN_REQUEST;", "default: return DIAL_GUARD_PASS;", False),
    ("invalid policy treated as absent", UNIT, "\tmemset(g, 0, sizeof *g);\n\tg->state = DIAL_GUARD_INVALID;\n\treturn g->state;\n}", "\tmemset(g, 0, sizeof *g);\n\tg->state = DIAL_GUARD_ABSENT;\n\treturn g->state;\n}", False),
    ("any open error treated as absent", UNIT, "if (errno == ENOENT) g->state = DIAL_GUARD_ABSENT;", "g->state = DIAL_GUARD_ABSENT;", False),
    ("symbolic links followed", UNIT, "O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK", "O_RDONLY | O_CLOEXEC | O_NONBLOCK", False),
    ("owner not checked", UNIT, "st.st_uid == owner && ", "(st.st_uid == owner || 1) && ", False),
    ("group/other-writable accepted", UNIT, "!(st.st_mode & 022) &&", "", False),
    ("truncated file accepted (no end required)", UNIT, "return line && at == end ? 0 : -1;", "return 0;", False),
    ("duplicates accepted", UNIT, "for (int i = 0; i < g->count[kind]; i++) if (!strcmp(g->number[kind][i], number)) return -1;", "", False),
    ("short numbers accepted in the list", HEADER, "#define DIAL_GUARD_DIGITS_MIN 7", "#define DIAL_GUARD_DIGITS_MIN 1", False),
    ("list match on the listed number as prefix", UNIT, "for (int i = 0; i < g->count[kind]; i++) if (!strcmp(g->number[kind][i], number)) listed = 1;", "for (int i = 0; i < g->count[kind]; i++) if (!strncmp(g->number[kind][i], number, strlen(g->number[kind][i]))) listed = 1;", False),
    ("list match on the dialled number as prefix", UNIT, "for (int i = 0; i < g->count[kind]; i++) if (!strcmp(g->number[kind][i], number)) listed = 1;", "for (int i = 0; i < g->count[kind]; i++) if (!strncmp(g->number[kind][i], number, strlen(number))) listed = 1;", False),
    ("dial string normalised by dropping non-digits", UNIT, "memcpy(number, body, n - 1); number[n - 1] = 0;", "size_t k = 0; for (size_t i = 0; i + 1 < n; i++) if ((body[i] >= '0' && body[i] <= '9') || body[i] == '+') number[k++] = body[i]; number[k] = 0;", False),
    ("emergency sources not consulted for listed numbers", UNIT, "\tif (emergency && (emergency(number, context)", "\tif (0 && emergency && (emergency(number, context)", False),
    ("';' allowed outside quotes in parameters", UNIT, "!((c >= '0' && c <= '9') || c == ',' || c == '-')", "!((c >= '0' && c <= '9') || c == ',' || c == '-' || c == ';')", True),
    ("letters and ';' allowed outside quotes", UNIT, "!((c >= '0' && c <= '9') || c == ',' || c == '-')", "!((c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') || c == ',' || c == '-' || c == ';')", False),
    ("unbalanced quotes accepted", UNIT, "\treturn !quoted;\n", "\treturn 1;\n", False),
    ("safe command names matched as prefixes", UNIT, "if (strlen(dial_guard_safe_names[i]) == length && !strncmp(", "if (!strncmp(", False),
    ("lower-case dial judged as a dial", UNIT, "if (!strncmp(command, \"ATD\", 3)) {", "if (!strncasecmp(command, \"ATD\", 3)) {", False),
    ("texts judged against the call list", UNIT, "return dial_guard_number(g, DIAL_GUARD_SMS, number, emergency, context);", "return dial_guard_number(g, DIAL_GUARD_CALL, number, emergency, context);", False),
    ("text service-centre override accepted", UNIT, "if (smsc || !tpdu) return DIAL_GUARD_MALFORMED;", "if ((smsc && 0) || !tpdu) return DIAL_GUARD_MALFORMED;", False),
    ("policy read once at start", SHIM, "    struct dial_guard policy;\n", "    static struct dial_guard policy; static int policy_read;\n", False),
    ("property emergency list ignored", SHIM, " || ecc_match(&property, number, 0, NULL)", "", False),
    ("emergency sources with SIM present", SHIM, "int hit = ecc_match(&ecc_numbers, number, 0, NULL)", "int hit = ecc_match(&ecc_numbers, number, 1, NULL)", True),
    ("refusal reply not written", SHIM, "if (r && r->fd >= 0) { flip_write_all(", "if (0 && r && r->fd >= 0) { flip_write_all(", False),
    ("number written to the log", SHIM, "snprintf(line, sizeof line, \"+FLIPGUARD: refused %s request=%d total=%u\", dial_guard_reason_name(reason), code,", "snprintf(line, sizeof line, \"+FLIPGUARD: refused %s request=%d %.20s total=%u\", dial_guard_reason_name(reason), code, code == 60 && data ? *(char *const *)data : \"\",", False),
    ("shim not installed on the phone build", RILD, "    if (!ril || ril->version != 15) return 1;\n    dial_guard_install();\n", "    if (!ril || ril->version != 15) return 1;\n", False),
    ("shim not installed on the host build", RILD, " : &fake_ril;\n    dial_guard_install();\n", " : &fake_ril;\n    (void)dial_guard_install;\n", False),
    ("shim installed but never put in front", SHIM, "    ril = &dial_guard_functions;\n", "", False),
    ("test-only unguarded switch accepted in production builds", HEADER, "#if defined(FLIP_DIAL_GUARD_TEST_UNGUARDED) && !defined(FLIP_RILD_HOST_TEST) && !defined(FLIP_MODEMD_HOST_TEST)", "#if 0", False),
    ("USSD refusal shown as a plain error", USSD, "    else if (error == DIAL_GUARD_RIL_ERROR) snprintf(reply, sizeof reply, \"%s\", DIAL_GUARD_REPLY);\n", "", False),
    ("MMS send not checked", MMS, 'if a.cmd == "send" and dial_guard_armed():', 'if a.cmd == "send" and False:', False),
    ("MMS guard follows links (stat, not lstat)", MMS, "os.lstat(path)", "os.stat(path)", False),
    ("MMS guard: an unreadable path treated as absent", MMS, "        except OSError:\n            return True", "        except OSError:\n            continue", False),
    ("MMS refused only after the bearer is requested", MMS, 'if a.cmd == "send" and dial_guard_armed():', 'if a.cmd == "send" and dial_guard_armed() and __import__("data_connection").up("mms"):', False),
    ("bootstrap frontend not guarded", MODEMD, "\tif (dial_guard_load(FLIP_DIAL_GUARD_PATH, &policy, FLIP_DIAL_GUARD_OWNER) != DIAL_GUARD_ABSENT) {", "\tif (0 && dial_guard_load(FLIP_DIAL_GUARD_PATH, &policy, FLIP_DIAL_GUARD_OWNER) != DIAL_GUARD_ABSENT) {", False),
]


def main():
    trees = F.Trees()
    survivors = equivalent_survivors = caught = 0
    try:
        for name, relative, old, new, equivalent in MUTATIONS:
            work = Path(tempfile.mkdtemp(prefix="dial-guard-mutant-"))
            try:
                (work / "a").symlink_to(trees.a, target_is_directory=True)
                shutil.copytree(trees.b, work / "b", symlinks=True)
                target = work / "b" / relative
                text = target.read_text()
                if name == "policy read once at start":
                    # read only on the first request: every later request reuses the first answer
                    first = "if (!fake_hook && dial_guard_load(path, &policy, geteuid()) != DIAL_GUARD_ABSENT)"
                    if text.count(first) != 1:
                        print(f"INVALID   {name}: pattern found {text.count(first)} times")
                        survivors += 1
                        continue
                    text = text.replace(first, "if (!fake_hook && (policy_read++ ? policy.state : dial_guard_load(path, &policy, geteuid())) != DIAL_GUARD_ABSENT)")
                if text.count(old) != 1:
                    print(f"INVALID   {name}: pattern found {text.count(old)} times")
                    survivors += 1
                    continue
                target.write_text(text.replace(old, new))
                failed = []
                env = dict(os.environ, FLIP_DIAL_GUARD_PREPARED=str(work), PYTHONDONTWRITEBYTECODE="1")
                for suite in SUITES:
                    result = subprocess.run([sys.executable, "-I", "-B", str(HERE / suite)], env=env,
                                            capture_output=True, text=True, timeout=600)
                    if result.returncode:
                        build_error = "CalledProcessError" in result.stderr and "cc" in result.stderr
                        failed.append(suite.replace("test_dial_guard_", "").replace(".py", "") + (" (build)" if build_error else ""))
                if failed:
                    caught += 1
                    print(f"CAUGHT    {name}: {', '.join(failed)}")
                elif equivalent:
                    equivalent_survivors += 1
                    print(f"SURVIVED  {name} (declared equivalent)")
                else:
                    survivors += 1
                    print(f"SURVIVED  {name}")
            finally:
                shutil.rmtree(work, ignore_errors=True)
    finally:
        trees.cleanup()
    print(f"{len(MUTATIONS)} mutations: {caught} caught, {survivors} survived, {equivalent_survivors} survived as declared equivalent")
    return survivors


if __name__ == "__main__":
    sys.exit(main())
