#!/usr/bin/python3 -B
"""Mutation pass for the native supervisor: each mutant is flip-hotspotd.c (or the patched flip_hotspot.py's glue
that only the native suite exercises) with one deliberate defect; test_hotspotd.py must fail on it.

    python3 -B tools/platform/hotspot-native/mutate_native.py [--jobs N] [--only FRAGMENT[,FRAGMENT...]]
A control run of the unmodified copies comes first (a failing control voids the pass). Prints KILLED / SURVIVED per
mutant and the totals; exit 0 after a valid pass (survivors are reported, not hidden). Work files go to TMPDIR."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness as H  # noqa: E402

C = (HERE / "flip-hotspotd.c").read_text()

NATIVE = [
    ("join does not cancel auto-off", "\t\tS.nstations++;\n\t\tS.auto_off_at = 0;", "\t\tS.nstations++;"),
    ("auto-off armed with devices", "S.phase == ON && !S.nstations && S.auto_off_ms > 0", "S.phase == ON && S.auto_off_ms > 0"),
    ("unknown leave re-arms auto-off", "\t\tif (!known) return;\n\t\tmemmove", "\t\tif (!known) { arm_auto_off(); return; }\n\t\tmemmove"),
    ("duplicate join counted", "if (known || S.nstations == MAX_STATIONS) return;", "if (S.nstations == MAX_STATIONS) return;"),
    ("no station bound", "if (known || S.nstations == MAX_STATIONS) return;", "if (known || S.nstations == MAX_STATIONS + 1) return;"),
    ("never means at once", "S.auto_off_ms > 0 ? now_ms() + S.auto_off_ms : 0", "S.auto_off_ms >= 0 ? now_ms() + S.auto_off_ms : 0"),
    ("MAC case kept", "lower[i] = (char)tolower((unsigned char)mac[i]);", "lower[i] = mac[i];"),
    ("trailing junk after a MAC accepted", "if (valid_mac(mac) && (mac[17] == ' ' || !mac[17]) && S.ready)", "if (valid_mac(mac) && S.ready)"),
    ("event names matched by prefix", "return !strncmp(text, name, n) && (text[n] == ' ' || !text[n]);", "return !strncmp(text, name, n);"),
    ("AP-DISABLED ignored", 'event_is(text, "AP-DISABLED") || ', ""),
    ("CTRL-EVENT-TERMINATING ignored", ' || event_is(text, "CTRL-EVENT-TERMINATING")', ""),
    ("devices that joined before the attach missed", "for (int i = 0; i < MAX_STATIONS && request(", "for (int i = 0; i < 0 && request("),
    ("dnsmasq death ignored", "\t\telse if (!expected) {", "\t\telse if (!expected && c == &S.hostapd) {"),
    ("dnsmasq not told of new servers", "kill(S.dnsmasq.pid, SIGHUP);", "(void)0;"),
    ("dnsmasq told of unchanged servers", 'changed && !strcmp(changed, "1")', "changed"),
    ("no deadline without upstream", "\t\t\tS.no_upstream_at = now_ms() + S.no_upstream_ms;", "\t\t\tS.no_upstream_at = 0;"),
    ("returning upstream does not cancel", "\t\t\tS.no_upstream_at = 0;\n\t\t\tif (S.dnsmasq.pid", "\t\t\tif (S.dnsmasq.pid"),
    ("unroutable upstream kept on", 'if (!interface) { end("failed"); return; }', "if (!interface) return;"),
    ("change while starting lost", "\tS.pending_upstream = true;     /* once", "\t/* once"),
    ("any file of the directory counts", "upstream |= !S.up_dir || (e->len && base && !strcmp(e->name, base + 1));", "upstream = true;"),
    ("entitlement not checked again", "\t\tS.recheck_at = now_ms() + S.recheck_ms;\n\t\tbreak;", "\t\tbreak;"),
    ("entitlement refusal ignored", "\tcase RECHECK:\n\t\tif (!ok) {", "\tcase RECHECK:\n\t\tif (false) {"),
    ("stations kept over a settings change", "\t\tS.nstations = 0;\n\t\twrite_devices();\n\t\tif (S.hostapd.pid)", "\t\twrite_devices();\n\t\tif (S.hostapd.pid)"),
    ("no new attach after a settings change", "\t\tS.auto_off_at = 0;\n\t\tclose_hostapd_sockets();", "\t\tS.auto_off_at = 0;"),
    ("invalid settings end the hotspot", 'if (strcmp(failure_word(), "invalid")) { end("failed"); return; }', 'end("failed"); return;'),
    ("children outlive the supervisor", "if (prctl(PR_SET_PDEATHSIG, SIGTERM) || getppid() != parent)", "if (getppid() != parent)"),
    ("a step's commands outlive its bound", "kill(c == &S.helper ? -c->pid : c->pid, SIGTERM);", "kill(c->pid, SIGTERM);"),
    ("no KILL after the grace", "kill(c == &S.helper ? -c->pid : c->pid, SIGKILL);", "(void)0;"),
    ("grace of 3 s cut", "#define STOP_GRACE_MS (3000 / TIME_SCALE)", "#define STOP_GRACE_MS (300 / TIME_SCALE)"),
    ("steps not bounded", "if (S.step != NONE && !S.helper.stopping && now >= S.step_at)", "if (false)"),
    ("hostapd start not bounded", "\tS.ready_at = now_ms() + READY_MS;\n\ttry_attach();", "\ttry_attach();"),
    ("no teardown after the end", "\tbegin_step(TEARDOWN);\n}", "\tfinish();\n}"),
    ("a second supervisor runs", "\tif (locked) {", "\tif (lock < 0) {"),
    ("a probing reader makes a start busy", "i < LOCK_TRIES; i++)", "i < 1; i++)"),
    ("a shared run directory accepted", "info.st_uid == geteuid() && !(info.st_mode & 022);", "info.st_uid == geteuid();"),
    ("any program started from a step", ' && !strcmp(S.argv[0], "dnsmasq");', ";"),
    ("wake lock held while simply on", "\t\twake(S.phase != ON ||", "\t\twake(true ||"),
    ("reason of a refused start lost", "\t\tif (!ok) { end(failure_word()); return; }\n\t\tif (!take_plan())", "\t\tif (!ok) { end(\"internal\"); return; }\n\t\tif (!take_plan())"),
    ("digits refused in reason words", "!isdigit((unsigned char)word[i]) && ", ""),
    ("a step's group not recorded", "if (out >= 0 && (setpgid(0, 0) || !step_record(getpid(), getsid(0)))) _exit(127);",
     "if (out >= 0 && setpgid(0, 0)) _exit(127);"),
    ("a stopped step's record dropped", "if (WIFEXITED(status) && !S.helper.stopping) step_record", "if (true) step_record"),
    ("a finished step's record kept", "if (WIFEXITED(status) && !S.helper.stopping) step_record(S.helper.pid, 0);", "(void)0;"),
]

GLUE = [
    ("supervisor pid checked by comm", 'return pid if b"hotspot" in Path("/proc/%d/cmdline" % pid).read_bytes() else None',
     'return pid if Path("/proc/%d/comm" % pid).read_text().strip() == name else None'),
    ("every upstream step reports a change", '("changed", int(changed))', '("changed", 1)'),
    ("stop recovers under a live supervisor", '                if not _wait_gone(system, STOP_WAIT_S):\n                    print("busy")',
     '                if not _wait_gone(system, STOP_WAIT_S) and False:\n                    print("busy")'),
    ("a crashed start not replayed", "                controller.recover()                            # it died",
     "                pass                            # it died"),
    ("stale control socket kept", "        self.sys.reset_control()                 # no stale", "        pass                 # no stale"),
    ("readers of the lock exclude each other", "fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)",
     "fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)"),
    ("prepare steps refused nothing", 'if not _daemon_alive(system) or os.getppid() != system._pid("supervisor"):', "if False:"),
    ("recover does not end a dead supervisor's step", "        reclaimed = self.sys.reclaim_steps()", "        reclaimed = True"),
    ("no KILL for a step command that ignores TERM", "((signal.SIGTERM, 3.0), (signal.SIGKILL, 2.0))", "((signal.SIGTERM, 3.0),)"),
    ("a start whose supervisor died without a word not replayed", "            if not word and not _daemon_alive(system):",
     '            if word == "internal" and not _daemon_alive(system):'),
]


def run_suite(work, c_source, python_source=None):
    env = dict(os.environ, HOTSPOTD_SOURCE=str(c_source), TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1")
    if python_source:
        env["HOTSPOT_PY"] = str(python_source)
    done = subprocess.run([sys.executable, "-B", str(HERE / "test_hotspotd.py")], env=env, capture_output=True,
                          text=True, timeout=1800)
    return done.returncode, done.stderr


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--only")
    options = parser.parse_args()
    base = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    with tempfile.TemporaryDirectory(prefix="hm", dir=base) as work:          # short: socket paths
        work = Path(work)
        tree = H.make_tree(work / "tree")                      # the tool, for the glue mutants
        python = (tree / "flip_hotspot.py").read_text()
        control_c, control_py = work / "control.c", work / "control.py"
        control_c.write_text(C)
        control_py.write_text(python)
        (work / "c").mkdir()
        code, err = run_suite(work / "c", control_c, control_py)
        if code:
            print("CONTROL FAILED: the unmodified copies do not pass; no mutant result would mean anything")
            print(err[-3000:])
            return 1
        print("control: unmodified copies pass")
        jobs = [("C", m) for m in NATIVE] + [("py", m) for m in GLUE]
        if options.only:                                       # comma-separated name fragments
            jobs = [j for j in jobs if any(part in j[1][0] for part in options.only.split(","))]

        def one(index_job):
            index, (kind, (name, old, new)) = index_job
            text = C if kind == "C" else python
            if text.count(old) != 1:
                return kind, name, "NOT APPLIED (pattern found %d times)" % text.count(old)
            folder = work / ("m%d" % index)
            folder.mkdir()
            source = folder / ("flip-hotspotd.c" if kind == "C" else "flip_hotspot.py")
            source.write_text(text.replace(old, new))
            try:
                code, _ = run_suite(folder, source if kind == "C" else control_c, source if kind == "py" else control_py)
            except subprocess.TimeoutExpired:
                return kind, name, "KILLED"                    # hung: also a failing suite
            return kind, name, "KILLED" if code else "SURVIVED"
        with ThreadPoolExecutor(options.jobs) as pool:
            results = list(pool.map(one, enumerate(jobs)))
    for kind, name, verdict in results:
        print("%-9s %-3s %s" % (verdict.split()[0], kind, name) if verdict in ("KILLED", "SURVIVED")
              else "%s %s: %s" % (kind, name, verdict))
    killed = sum(v == "KILLED" for _, _, v in results)
    survived = [n for _, n, v in results if v == "SURVIVED"]
    print("\n%d mutants (%d C, %d Python glue): %d killed, %d survived%s, %d not applied" % (
        len(results), sum(k == "C" for k, _, _ in results), sum(k == "py" for k, _, _ in results), killed,
        len(survived), (" (" + "; ".join(survived) + ")") if survived else "", len(results) - killed - len(survived)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
