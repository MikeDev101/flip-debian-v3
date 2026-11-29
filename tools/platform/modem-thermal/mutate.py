#!/usr/bin/python3 -B
"""Mutation pass for the modem RF temperature bridge (docs/platform/thermal-charging.md, "Modem RF temperature"): the
RIL's OEM socket in native init, its relay in flip-stock-radio, the "thermal" service, its extraction and runtime check,
and the silent check that judges it on the phone. Each mutant is one deliberate defect in a copy of the tree; the suite
named with it must fail on it.

    python3 -B tools/platform/modem-thermal/mutate.py [--jobs N] [--only FRAGMENT]

A control run of the unmodified copy comes first (a failing control voids the pass). Prints KILLED / SURVIVED per
mutant and the totals; exit 0 only when every mutant was killed. The extraction mutants need a built runtime
(FLIP_TEST_ANDROID_RT, default build/android-rt) holding /vendor/bin/thermal and the stock super (FLIP_TEST_SUPER,
default dump/super.img); without them they are named as not run, never as killed. Work files go to TMPDIR."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
COPIED = ("build/tools", "build/rootfs-overlay/usr/local/sbin/flip-stock-radio",
          "build/rootfs-overlay/usr/local/bin/android-as", "build/rootfs-overlay/usr/share/flip",
          "build/rootfs-overlay/etc/sysctl.d", "tests/test_init_services.py", "tools/acceptance/regress",
          "tools/platform/android-rt", "tools/extract-stock-thermal.py", "tools/lpsuper.py",
          "tools/extract-alert-tones.py", "tools/extract-ui-tones.py", "tools/extract-charger-images.py")
RUNTIME = Path(os.environ.get("FLIP_TEST_ANDROID_RT", ROOT / "build/android-rt"))
SUPER = Path(os.environ.get("FLIP_TEST_SUPER", ROOT / "dump/super.img"))
INIT_TESTS = ("oem", "socket", "generation", "entry", "replaced", "directory", "shutdown_removes", "resident", "thermal")
SUITES = {
    "init": ["-m", "unittest", "discover", "-s", "tests", "-p", "test_init_services.py",
             *[a for k in INIT_TESTS for a in ("-k", k)]],
    "regress": ["tools/acceptance/regress/test_regress_checks.py", "Services"],
    "runtime": ["tools/platform/android-rt/test_android_rt.py", "-k", "thermal"],
}
H = "build/tools/android-init-services.h"
RADIO = "build/rootfs-overlay/usr/local/sbin/flip-stock-radio"
CHECK = "tools/acceptance/regress/checks/15-services.silent"
MUTANTS = [
    ("init", "an existing name removed before the bind", H, "\tmode_t mask=umask(0177);",
     "\tunlinkat(dir,k->name,0);\n\tmode_t mask=umask(0177);"),
    ("init", "socket left in the owner's group", H, "if(fchownat(dir,k->name,uid,gid,AT_SYMLINK_NOFOLLOW)||fchmodat(",
     "if(fchmodat("),
    ("init", "socket left 0600", H, "fchmodat(dir,k->name,k->mode,0)||", ""),
    ("init", "a directory others may write trusted", H, "||(st.st_mode&022)", ""),
    ("init", "close-on-exec kept in the child", H, "if(fd<0||fcntl(fd,F_SETFD,0)) {unsetenv", "if(fd<0) {unsetenv"),
    ("init", "descriptor number not named", H, "\tsetenv(k->env,number,1);", "\t(void)number;"),
    ("init", "the service manager keeps a copy", H, "\t\tclose(passed);  ", "\t\t(void)0;  "),
    ("init", "name kept after the radio exits", H, "\tif(s->socket)init_socket_release(s->socket);   /* as stock",
     "\t/* as stock"),
    ("init", "any entry at the name removed at exit", H,
     "if(dir>=0 && !fstatat(dir,k->name,&st,AT_SYMLINK_NOFOLLOW) && S_ISSOCK(st.st_mode) &&\n"
     "\t   st.st_dev==k->dev && st.st_ino==k->ino)", "if(dir>=0)"),
    ("init", "a refused socket stops the radio", H, "\tint passed=s->socket?init_socket_prepare(s->socket):-1;\n",
     "\tint passed=s->socket?init_socket_prepare(s->socket):-1;\n\tif(s->socket&&passed<0)return;\n"),
    ("init", "a refusal not published", H, "\tinit_socket_state(k,state);\n\treturn -1;", "\treturn -1;"),
    ("init", "the thermal bridge not restarted", H, '{.name="thermal", .comm="thermal", .restart=1,',
     '{.name="thermal", .comm="thermal", .restart=0,'),
    ("init", "the thermal bridge under another identity", H, '"/usr/local/bin/android-as","thermal","',
     '"/usr/local/bin/android-as","thermal_manager","'),
    ("init", "the socket published under a name libcutils never reads", H, '.env="ANDROID_SOCKET_rild_oem"',
     '.env="ANDROID_SOCKET_rild-oem"'),
    ("regress", "a refusal by native init not read", CHECK, "refused-* | adopted)", "refused-never)"),
    ("regress", "owner and mode not checked", CHECK, '[ "$owner" = "$radio:$system 660" ] ||', "true ||"),
    ("regress", "the abstract fallback not seen", CHECK, "if grep -q ' @rild-oem@*$'", "if false"),
    ("regress", "a connected socket taken for the listener", CHECK, '$4 == "00010000" && ', ""),
    ("regress", "a listener not the RIL's accepted", CHECK, '[ "$(readlink "$fd" 2>/dev/null)" = "socket:[$inode]" ] &&',
     "true &&"),
    ("regress", "a missing thermal bridge passes", CHECK, 'if [ -x "$R/vendor/bin/thermal" ]; then', "if true; then"),
    ("runtime", "the thermal bridge not required", "tools/platform/android-rt/android-rt-check.py",
     '    ("thermal", "/vendor/bin/thermal", "exe", PLATFORM),', ""),
    ("runtime", "the thermal bridge not extracted", "tools/extract-stock-thermal.py",
     "            ('/bin/thermal', 'vendor/bin/thermal'),", ""),
]


def tree(work, mutant=None):
    """A copy of the pieces under test, with MUTANT (suite, name, path, old, new) applied: OLD must occur once."""
    for relative in COPIED:
        source, target = ROOT / relative, work / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if source.is_dir() else shutil.copy2)(source, target)
    if mutant:
        _, name, path, old, new = mutant
        text = (work / path).read_text()
        if text.count(old) != 1:
            raise SystemExit(f"mutant '{name}': its text occurs {text.count(old)} times in {path}")
        (work / path).write_text(text.replace(old, new))


def run(suite, work):
    env = dict(os.environ, FLIP_TEST_ANDROID_RT=str(RUNTIME), FLIP_TEST_SUPER=str(SUPER), TMPDIR="/tmp")
    done = subprocess.run([sys.executable, "-I", "-B", *SUITES[suite]], cwd=work, env=env, capture_output=True,
                          text=True, timeout=1800)
    return done.returncode == 0, (done.stdout + done.stderr).strip().splitlines()[-1:]


def attempt(mutant):
    with tempfile.TemporaryDirectory(prefix="flip-oem-mutant-", dir="/tmp") as work:
        tree(Path(work), mutant)
        passed, last = run(mutant[0], Path(work))
    return mutant, passed, last


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--only", default="")
    options = parser.parse_args()
    runtime_ready = (RUNTIME / "vendor/bin/thermal").is_file() and SUPER.is_file()
    chosen = [m for m in MUTANTS if options.only in m[1] and (m[0] != "runtime" or runtime_ready)]
    held = [m for m in MUTANTS if options.only in m[1] and m[0] == "runtime" and not runtime_ready]
    suites = sorted({m[0] for m in chosen})
    with tempfile.TemporaryDirectory(prefix="flip-oem-control-", dir="/tmp") as work:
        tree(Path(work))
        for suite in suites:
            passed, last = run(suite, Path(work))
            if not passed:
                print(f"CONTROL FAILED ({suite}): {' '.join(last)}: the pass is void")
                return 2
    print(f"control passed: {', '.join(suites)}")
    killed = 0
    with ThreadPoolExecutor(options.jobs) as pool:
        for mutant, passed, last in pool.map(attempt, chosen):
            killed += not passed
            print(f"{'SURVIVED' if passed else 'KILLED  '} [{mutant[0]}] {mutant[1]}")
    for mutant in held:
        print(f"NOT RUN  [{mutant[0]}] {mutant[1]} (needs a runtime with /vendor/bin/thermal at {RUNTIME} and {SUPER})")
    print(f"{killed}/{len(chosen)} mutants killed" + (f", {len(held)} not run" if held else ""))
    return 0 if killed == len(chosen) and not held else 1


if __name__ == "__main__":
    sys.exit(main())
