#!/usr/bin/env python3
"""Mutation pass for the thermal load tool: each mutation breaks one rule in a COPY of thermal_phone.py /
thermal_load.py (this tree is never edited); test_thermal_load.py, pointed at the copy (THERMAL_LOAD_DIR), must fail.

    python3 -I -B tools/acceptance/thermal-load/run_mutations.py [NAME-SUBSTRING...]

Exit status: number of mutations the tests did not catch (or that no longer apply to the code).
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PHONE, HOST = "thermal_phone.py", "thermal_load.py"

# (name, file, old, new, test-name filters for unittest -k)
MUTATIONS = [
    # admission
    ("A1 call in progress admitted", PHONE, 'if idle is not True:\n        refusals.append("a call', 'if idle is False and 0:\n        refusals.append("a call', ["test_call"]),
    ("A2 hot battery admitted", PHONE, 'not START["battery_min_dc"] <= b["temp"] <= START["battery_max_dc"]', 'not START["battery_min_dc"] <= b["temp"]', ["test_battery_too_hot"]),
    ("A3 warm CPU admitted", PHONE, 'if not valid_mc(cpu) or cpu > START["cpu_max_mc"]:', 'if not valid_mc(cpu):', ["test_cpu_or_board"]),
    ("A4 EXIT/conditions not checked", PHONE, "elif live != want:", "elif False:", ["test_exit_not_loaded"]),
    ("A5 binding mismatch ignored", PHONE, 'if [temp, cooler] not in z["bound"]:', 'if False:', ["test_policy_binding_differs", "test_policy_differs_in_the_trace"]),
    ("A6 peer user not checked", PHONE, 'elif any(u != 1000 for u in d["peer_uids"][0])', 'elif False', ["test_peer_missing"]),
    ("A7 charging boot admitted", PHONE, "elif mode in (8, 9):", "elif mode in ():", ["test_power_off_charging"]),
    ("A8 pre-capped CPU admitted", PHONE, 'if f[2] is None or pol["cpuinfo_max"] is None or f[2] < pol["cpuinfo_max"]:', "if False:", ["test_already_capped"]),
    ("A9 deadman limit ignored", PHONE, 'if total > LIMITS["total"]:', "if False:", ["test_run_longer"]),
    # safety
    ("S1 CPU abort above the shutdown trip", PHONE, '"mtktscpu": 85000,', '"mtktscpu": 118000,', ["test_every_abort", "test_abort_stops"]),
    ("S2 battery abort at the guard's 60 °C", PHONE, "BATTERY_ABORT_DC = 450", "BATTERY_ABORT_DC = 600", ["test_battery_abort", "test_each_safety"]),
    ("S3 abort does not stop the load", PHONE, "if why or over:", "if over:", ["test_abort_stops"]),
    ("S4 lost sensor ignored", PHONE, "if was_valid and not valid_mc(v):", "if False:", ["test_each_safety"]),
    ("S5 call during the load ignored", PHONE, 'if snap["calls_idle"] is not True:', "if False:", ["test_each_safety"]),
    ("S6 no wall-clock cap on workers", PHONE, '["timeout", "-s", "KILL", str(int(cap_s)), "sh"', '["sh"', ["test_wall_clock", "test_killed_controller", "test_workers_are"]),
    ("S7 no kernel CPU limit", PHONE, "resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))", "pass", ["test_kernel_cpu_limit", "test_workers_are"]),
    ("S8 workers keep root", PHONE, "            os.setuid(uid)\n", "", ["test_workers_drop"]),
    ("S9 phone workers not asked to drop", PHONE, "uid = None if FIXTURE else WORKER_UID", "uid = None", ["test_phone_mode"]),
    ("S10 workers not niced", PHONE, "os.nice(19)", "os.nice(0)", ["test_workers_are"]),
    ("S11 stop kills nothing", PHONE, '    """SIGKILL every worker group and every process carrying the token; returns the ones still alive."""\n', '    """mutant"""\n    return []\n', ["test_full_cycle", "test_stop_ends", "test_abort_stops"]),
    ("S14 reaped worker PID signalled", PHONE, "if pr.returncode is None and pr.poll() is None:", "if True:", ["test_stop_never_signals"]),
    ("S12 wake lock never released", PHONE, "released = wakelock(False) if held else None", "released = None", ["test_full_cycle"]),
    ("S13 shutdown cooler during the load ignored", PHONE, 'if st and (is_shutdown(c["type"]) or c["type"] in DISRUPTIVE):\n            return', 'if False:\n            return', ["test_each_safety"]),
    # verdict
    ("V1 late engagement passed", HOST, "if t - run_from >= tol and not any(", "if False and not any(", ["test_engaged_late", "test_never_engaged"]),
    ("V2 stuck cooler passed", HOST, "if t - stay_from >= tol and not any(", "if False and not any(", ["test_never_released"]),
    ("V3 early release passed", HOST, "if all(q[1] > release + margin for q in within(i)):", "if False:", ["test_released_early"]),
    ("V4 causeless engagement passed", HOST, "if all(below_cause(q[1], q[2]) for q in within(i)):", "if False:", ["test_engaged_without_cause", "test_condition_ignored"]),
    ("V5 unreached trip passed", HOST, 'return "NOT-REACHED", "%s peak', 'return "PASS", "%s peak', ["test_unreached", "test_nothing_reached"]),
    ("V6 EXIT ignored", PHONE, 'return trip - STOCK_COOLER_CONDITIONS.get(cooler, {}).get("EXIT", 0)', "return trip", ["test_stock_behaviour", "test_start_window"]),
    ("V7 still-on at the end passed", HOST, 'if pts[-1][3]:\n        return "INCOMPLETE"', 'if False:\n        return "INCOMPLETE"', ["test_cooldown_too_short"]),
    ("V8 budget without cap passed", HOST, "            if sustained:", "            if False:", ["test_budget_without_cap"]),
    ("V9 stuck cap passed", HOST, 'if free_since is not None and last["t"] - free_since >= tol:', "if False:", ["test_cap_never_released"]),
    ("V10 charging limit not checked", HOST, "if b[\"limit\"] != want and len(bad) < 3:", "if False:", ["test_charging_limit"]),
    ("V11 reboot not noticed", HOST, 'if end_boot is None or end_boot != h.get("boot_id"):', "if False:", ["test_reboot_detected"]),
    ("V12 daemon restart not noticed", HOST, 'if len(start.get(key) or ()) != 1 or any(x != tuple(start[key]) for x in pids):', "if False:", ["test_peer_restarted"]),
    ("V13 leftover load not noticed", HOST, 'if rec.get("cleanup_complete") is not True or rec.get("workers_left") != []:',
     "if False:", ["test_load_left_behind"]),
    ("V14 abort reported as pass", HOST, 'if "ABORTED" in statuses:', "if False:", ["test_abort_path", "test_abort_stops"]),
    ("V15 missing footer passed", HOST, 'out.append(("FAIL", "trace", "no footer', 'out.append(("INFO", "trace", "no footer', ["test_missing_footer"]),
    ("V16 dead workers passed", HOST, "elif full < 0.95 * len(load):", "elif False:", ["test_workers_died_early"]),
    ("V20 root or un-niced workers passed", HOST, "if len(procs) != want or wrong:", "if False:", ["test_worker_as_root"]),
    ("V17 non-thermal cap credited", HOST, "return ppm_limiting(s) if readable else", "return True if readable else", ["test_cap_without_a_thermal"]),
    ("V18 gate passes without a cap", HOST, 'need = ("cpu_adaptive_0", "cap-engaged", "cap-released")', 'need = ("cpu_adaptive_0",)', ["test_nothing_reached", "test_budget_without_cap"]),
    ("V19 shutdown cooler engaged passed", HOST, "if shut:\n        problems.append", "if False:\n        problems.append", ["test_shutdown_cooler"]),
    # the stock file
    ("P1 decoder wraps wrong", HOST, "chr(v + 91 if v < 0x20 else v)", "chr(v + 90 if v < 0x20 else v)", ["test_decoder", "test_tables_match"]),
    ("P2 trip count ignored", HOST, "for k in range(n)]", "for k in range(10)]", ["test_trip_count", "test_tables_match"]),
]


def main(argv):
    picked = [m for m in MUTATIONS if not argv or any(a in m[0] for a in argv)]
    survivors = 0
    with tempfile.TemporaryDirectory(prefix="thermal-mutants-") as tmp:
        # three levels down, as in the tree: thermal_load.py finds its repository root at parents[2]
        work = Path(tmp) / "tools/acceptance/thermal-load"
        for name, target, old, new, filters in picked:
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir(parents=True)
            for f in (PHONE, HOST):
                shutil.copy(HERE / f, work / f)
            text = (work / target).read_text()
            if text.count(old) != 1:
                print("STALE     %s: pattern found %d times" % (name, text.count(old)))
                survivors += 1
                continue
            (work / target).write_text(text.replace(old, new))
            cmd = [sys.executable, "-I", "-B", str(HERE / "test_thermal_load.py")]
            for f in filters:
                cmd += ["-k", f]
            env = dict(os.environ, THERMAL_LOAD_DIR=str(work))
            r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300)
            ran = [line for line in r.stderr.splitlines() if line.startswith("Ran ")]
            if r.returncode == 0 or not ran or ran[-1] == "Ran 0 tests":
                print("SURVIVED  %s (%s)" % (name, ran[-1] if ran else "no tests ran"))
                survivors += 1
            else:
                print("caught    %s" % name)
    print("%d of %d mutations caught" % (len(picked) - survivors, len(picked)))
    return survivors


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
