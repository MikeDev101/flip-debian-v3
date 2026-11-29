#!/usr/bin/env python3
"""Thermal load acceptance: does the stock thermal policy throttle under load and release after, as stock
would? Runs from the build host through tools/flip; the phone side is thermal_phone.py (sent on stdin, nothing
installed). README.md in this directory: stock policy table with sources, what a run proves and does not, safety.

  thermal_load.py check                     admission only (read-only on the phone)
  thermal_load.py run [OPTIONS] [--out F]   start, wait silently, collect, judge, clean up (the usual command)
  thermal_load.py start [OPTIONS]           admission + detached controller, returns at once
  thermal_load.py status                    controller state
  thermal_load.py fetch [--out F] [--keep]  collect the trace once the controller has ended, judge, clean up
  thermal_load.py stop                      end a run now: load killed, wake lock released
  thermal_load.py judge FILE                judge a saved trace (no phone)
  thermal_load.py policy [FILE]             decode the stock thermal.conf (default build/android-rt/vendor/etc/
                                            .tp/thermal.conf) and compare it with the tables the run uses
OPTIONS: --load-seconds N (1200) --cooldown-seconds N (900) --baseline-seconds N (10) --interval S (1.0)
         --settle-seconds N (30) --workers N (0 = every present CPU)

Output: `STATUS  ITEM  DETAIL` lines (PASS FAIL INFO TODO NOT-REACHED INCOMPLETE ABORTED), then a VERDICT line.
Exit: 0 PASS; 1..99 number of FAIL lines; 100 ABORTED; 101 INCOMPLETE; 102 NOT-PROVEN (no FAIL, but the
throttling gate was not exercised); 2 usage; 3 admission refused; 4 phone unreachable or run still going.
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PHONE = HERE / "thermal_phone.py"
_spec = importlib.util.spec_from_file_location("thermal_phone", PHONE)
tp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tp)

MARGIN_MC = 1000             # sensor read noise between our read and the kernel's own poll
EXIT_CODES = {"PASS": 0, "ABORTED": 100, "INCOMPLETE": 101, "NOT-PROVEN": 102}


STOCK_CONF = ROOT / "build/android-rt/vendor/etc/.tp/thermal.conf"


# ---------------------------------------------------------------------------------------------------------------
# The stock policy file

def decode_policy(raw):
    """thermal.conf is stored obfuscated: on each CRLF line, character i was shifted up by i % 10 and wrapped by 91
    when it passed 'z'. Undo that; returns the text lines."""
    lines = []
    for line in raw.decode("latin-1").split("\r\n"):
        out = []
        for i, ch in enumerate(line):
            v = ord(ch) - i % 10
            out.append(chr(v + 91 if v < 0x20 else v))
        lines.append("".join(out))
    return lines


def parse_policy(lines):
    """Decoded thermal.conf -> {"trips": {zone: [(temp, cooler)]}, "poll": {zone: ms}, "conditions":
    {cooler: {name: value}}, "bcct": [mA...], "ctm": [...], "atm_min_cpu": {id: mW}}."""
    out = {"trips": {}, "poll": {}, "conditions": {}, "bcct": None, "ctm": None, "atm_min_cpu": {}}
    sections, section = {}, None
    for line in lines:
        if line == "Sec_End":
            section = None
        elif line.startswith("Sec_"):
            section = sections.setdefault(line, [])
        elif section is not None:
            section.append(line)
    pairs = [(name, body[k], body[k + 1]) for name, body in sections.items() if name != "Sec_Chip_Name"
             for k in range(0, len(body) - 1, 2)]
    for section, key, value in pairs:
        name = key.rsplit("/", 1)[-1]
        f = value.split()
        if section == "Sec_RTP":
            n = int(f[0])
            trips = [(int(f[1 + 3 * k]), f[3 + 3 * k]) for k in range(n)]
            zone = tp.STOCK_PROC_ZONE.get(name, name)
            out["trips"][zone] = [t for t in trips if t[1] != "no-cooler"]
            out["poll"][zone] = int(f[-1])
        elif section == "Sec_CD_TM":
            out["conditions"][name] = {f[k]: int(f[k + 1]) for k in range(0, len(f) - 1, 2)}
        elif section == "Sec_ITP" and name == "clbcct":
            out["bcct"] = [int(x) for x in f[1:]]
        elif section == "Sec_ITP" and name == "clctm":
            out["ctm"] = [int(x) for x in f]
        elif section == "Sec_ITP" and name == "clatm_setting":
            out["atm_min_cpu"][int(f[0])] = int(f[5])
    return out


def compare_policy(parsed):
    """Differences between the stock file and the tables in thermal_phone.py: [] when they agree."""
    diffs = []
    if parsed["trips"] != {z: sorted(t, reverse=True) for z, t in tp.STOCK_TRIPS.items()}:
        diffs.append("trips: file %s, tables %s" % (parsed["trips"], tp.STOCK_TRIPS))
    if parsed["poll"] != tp.STOCK_POLL_MS:
        diffs.append("polling: file %s, tables %s" % (parsed["poll"], tp.STOCK_POLL_MS))
    conds = {k: v for k, v in parsed["conditions"].items() if v}
    if conds != tp.STOCK_COOLER_CONDITIONS:
        diffs.append("conditions: file %s, tables %s" % (conds, tp.STOCK_COOLER_CONDITIONS))
    if parsed["bcct"] != [tp.STOCK_BCCT_MA[k] for k in ("mtk-cl-bcct00", "mtk-cl-bcct01", "mtk-cl-bcct02")]:
        diffs.append("clbcct: file %s" % parsed["bcct"])
    want_ctm = [tp.STOCK_CTM[k] for k in ("ctm", "Target Tj 0", "Target Tj 2", "Tpcb 1", "Tpcb 2", "Exit Tj 0",
                                          "Exit Tj 2")]
    if not parsed["ctm"] or parsed["ctm"][:7] != want_ctm:
        diffs.append("clctm: file %s" % parsed["ctm"])
    if parsed["atm_min_cpu"] != tp.STOCK_ATM_MIN_CPU_MW:
        diffs.append("clatm_setting min cpu: file %s" % parsed["atm_min_cpu"])
    return diffs


def cmd_policy(path):
    raw = Path(path).read_bytes()
    print("%s sha256 %s" % (path, __import__("hashlib").sha256(raw).hexdigest()))
    parsed = parse_policy(decode_policy(raw))
    for zone, trips in parsed["trips"].items():
        print("%-13s poll %4d ms  %s" % (zone, parsed["poll"][zone], ", ".join(
            "%s %s%s" % (c(t), cl, " (EXIT %s)" % parsed["conditions"].get(cl, {}).get("EXIT")
                         if parsed["conditions"].get(cl, {}).get("EXIT") else "") for t, cl in trips)))
    print("conditions    %s" % {k: v for k, v in parsed["conditions"].items() if v})
    print("clbcct %s  clctm %s  clatm min cpu %s" % (parsed["bcct"], parsed["ctm"], parsed["atm_min_cpu"]))
    diffs = compare_policy(parsed)
    for d in diffs:
        print("DIFFERS " + d)
    print("tables agree with the stock file" if not diffs else "TABLES DIFFER FROM THE STOCK FILE")
    return 1 if diffs else 0


# ---------------------------------------------------------------------------------------------------------------
# Trace

def parse_trace(text):
    trace = {"header": None, "samples": [], "events": [], "footer": None, "collect": None, "bad_lines": 0}
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            trace["bad_lines"] += 1
            continue
        kind = rec.get("kind")
        if kind == "header":
            trace["header"] = rec
        elif kind == "sample":
            trace["samples"].append(rec)
        elif kind == "event":
            trace["events"].append(rec)
        elif kind in ("footer", "collect"):
            trace[kind] = rec
        else:
            trace["bad_lines"] += 1
    return trace


class Series:
    """Per-sample access by zone/cooler type, through the header's sysfs order."""

    def __init__(self, header, samples):
        topo = header["topology"]
        self.zi = {}
        for i, z in enumerate(topo["zones"]):
            self.zi.setdefault(z["type"], i)
        self.ci = {}
        for i, c in enumerate(topo["cdevs"]):
            self.ci.setdefault(c["type"], i)
        self.topo, self.samples = topo, samples

    def temp(self, s, zone):
        i = self.zi.get(zone)
        v = s["z"][i] if i is not None and i < len(s["z"]) else None
        return v if tp.valid_mc(v) else None

    def state(self, s, cooler):
        i = self.ci.get(cooler)
        return s["c"][i] if i is not None and i < len(s["c"]) else None

    def capped(self, s):
        for pol, f in zip(self.topo["policies"], s["f"]):
            if f[2] is not None and pol["cpuinfo_max"] is not None and f[2] < pol["cpuinfo_max"]:
                return True
        present = set(self.topo["present"] or ())
        return bool(present) and s.get("online") is not None and set(s["online"]) != present

    def cap_text(self, s):
        maxes = [f[2] for f in s["f"]]
        return "max %s kHz, CPUs online %s" % ("/".join(str(m) for m in maxes), s.get("online"))


def c(mc):
    return "?" if mc is None else "%.1f °C" % (mc / 1000.0)


def window(samples, i, tol):
    t = samples[i]["t"]
    return [s for s in samples[:i + 1] if s["t"] >= t - tol]


def tolerance(header, zone):
    interval = header["config"]["interval"]
    return tp.STOCK_POLL_MS.get(zone, 1000) / 1000.0 + 2 * interval + 1.0


# ---------------------------------------------------------------------------------------------------------------
# Rules

def judge_binding(series, zone, cooler, trip, tol, margin=MARGIN_MC):
    """The stock rule for one cooler (thermal_phone.STOCK_COOLER_CONDITIONS): on at trip (and conditions), stays
    on until its zone is at or below trip - EXIT. Returns (status, detail)."""
    samples = series.samples
    conds = {k: v for k, v in tp.STOCK_COOLER_CONDITIONS.get(cooler, {}).items() if k != "EXIT"}
    release = tp.release_point(cooler, trip)
    pts = []
    for s in samples:
        st = series.state(s, cooler)
        z = series.temp(s, zone)
        cv = {k: series.temp(s, k) for k in conds}
        if st is None or z is None or any(v is None for v in cv.values()):
            continue
        pts.append((s["t"], z, cv, st))
    if len(pts) < max(3, len(samples) // 2):
        return "TODO", "%s/%s unreadable in %d of %d samples" % (zone, cooler, len(samples) - len(pts), len(samples))

    def above(z, cv):
        return z >= trip + margin and all(cv[k] > thr + margin for k, thr in conds.items())

    def below_cause(z, cv):
        return z < trip - margin or any(cv[k] < thr - margin for k, thr in conds.items())

    def within(i):
        t = pts[i][0]
        return [q for q in pts[:i + 1] if q[0] >= t - tol]

    problems = []
    run_from = None
    stay_from = None
    engaged_at = released_at = None
    for i, (t, z, cv, st) in enumerate(pts):
        # due but off
        if st == 0 and above(z, cv):
            run_from = t if run_from is None else run_from
            if t - run_from >= tol and not any("late" in p_ or "never" in p_ for p_ in problems):
                later = any(q[3] for q in pts[i:])
                problems.append("%s %s %ds after %s reached %s (trip %s%s)" % (
                    cooler, "engaged late:" if later else "never engaged: still off", round(t - run_from), zone,
                    c(z), c(trip), ", " + ", ".join("%s > %s" % (k, c(v)) for k, v in conds.items()) if conds else ""))
        else:
            run_from = None
        # on although clearly cooled below the release point
        if st and z <= release - margin:
            stay_from = t if stay_from is None else stay_from
            if t - stay_from >= tol and not any("released" in p_ for p_ in problems):
                problems.append("%s not released: still on %ds after %s fell to %s (release at %s = trip - EXIT)"
                                % (cooler, round(t - stay_from), zone, c(z), c(release)))
        else:
            stay_from = None
        if i:
            prev = pts[i - 1][3]
            if not prev and st:
                engaged_at = engaged_at or (t, z)
                if all(below_cause(q[1], q[2]) for q in within(i)):
                    problems.append("%s engaged without cause at %ss: %s %s, trip %s" % (cooler, t, zone, c(z), c(trip)))
            if prev and not st:
                released_at = (t, z)
                if all(q[1] > release + margin for q in within(i)):
                    problems.append("%s released early at %ss: %s %s, release point %s (EXIT ignored?)"
                                    % (cooler, t, zone, c(z), c(release)))
    if pts[0][3]:
        problems.append("%s already on at the first sample" % cooler)
    peak = max(q[1] for q in pts)
    if problems:
        return "FAIL", "; ".join(problems)
    if not any(q[3] for q in pts):
        return "NOT-REACHED", "%s peak %s, trip %s%s" % (zone, c(peak), c(trip), "".join(
            " with %s > %s (peak %s)" % (k, c(v), c(max(q[2][k] for q in pts))) for k, v in conds.items()))
    if pts[-1][3]:
        return "INCOMPLETE", "%s engaged at %ss (%s) but still on at the end: %s at %s, release at %s" % (
            cooler, engaged_at[0], c(engaged_at[1]), zone, c(pts[-1][1]), c(release))
    return "PASS", "%s on at %ss (%s %s, trip %s), off at %ss (%s, release %s)" % (
        cooler, engaged_at[0], zone, c(engaged_at[1]), c(trip), released_at[0], c(released_at[1]), c(release))


def judge_bcct(series):
    """The kernel's applied charging limit follows the engaged charging coolers (clbcct curr_limit = the lowest
    engaged stock limit, 65535 when none)."""
    seen, engaged, bad = 0, 0, []
    for s in series.samples:
        b = s.get("bcct")
        if not b or b.get("limit") is None:
            continue
        seen += 1
        on = [tp.STOCK_BCCT_MA[k] for k, st in b["states"].items() if st and k in tp.STOCK_BCCT_MA]
        want = min(on) if on else tp.BCCT_UNLIMITED
        engaged += bool(on)
        if b["limit"] != want and len(bad) < 3:
            bad.append("t=%ss limit %s mA, engaged %s -> want %s" % (s["t"], b["limit"], sorted(on), want))
    if not seen:
        return "TODO", "clbcct unreadable: applied charging limit not checked"
    if bad:
        return "FAIL", "; ".join(bad)
    if not engaged:
        return "NOT-REACHED", "no charging cooler engaged (limit stayed %d)" % tp.BCCT_UNLIMITED
    return "PASS", "limit tracked the engaged charging coolers in %d samples (%d engaged)" % (seen, engaged)


def ppm_limiting(s):
    p = s.get("ppm")
    if not p or p.get("limit") is None or p.get("max") is None:
        return None
    return bool(p.get("active") == 1 and 0 < p["limit"] < p["max"])


def judge_cap(series, tol):
    """Throttling proper: when the stock budget (PPM thermal, set by the adaptive coolers) falls below the CPU
    table maximum, the frequency or core count must be capped; when it recovers, the cap must go."""
    S = series.samples
    adaptive = [k for k in ("cpu_adaptive_0", "cpu_adaptive_1", "cpu_adaptive_2")]
    readable = any(ppm_limiting(s) is not None for s in S)
    budget_due = next((s["t"] for s in S if ppm_limiting(s)), None)
    caps = [s for s in S if series.capped(s)]

    def thermal(s):   # the PPM budget when readable; otherwise an adaptive cooler being on
        return ppm_limiting(s) if readable else any(series.state(s, k) for k in adaptive)
    thermal_caps = [s for s in caps if thermal(s)]
    other_caps = [s for s in caps if not thermal(s)]
    peak_cpu = max((series.temp(s, "mtktscpu") or 0) for s in S) if S else None
    peak_board = max((series.temp(s, "mtktsAP") or 0) for s in S) if S else None
    out = []
    # engaged
    if readable and budget_due is not None:
        first_lim = next(s for s in S if s["t"] >= budget_due)
        cap_after = [s for s in caps if budget_due <= s["t"] <= budget_due + tol]
        p = first_lim["ppm"]
        if cap_after:
            s = cap_after[0]
            out.append(("PASS", "cap-engaged", "budget %s mW < table max %s mW at %ss (CPU %s, board %s); cap at %ss: %s"
                        % (p["limit"], p["max"], budget_due, c(series.temp(first_lim, "mtktscpu")),
                           c(series.temp(first_lim, "mtktsAP")), s["t"], series.cap_text(s))))
        else:
            sustained = [s for s in S if s["t"] >= budget_due + tol and ppm_limiting(s)]
            if sustained:
                out.append(("FAIL", "cap-engaged", "budget %s mW < table max %s mW from %ss but no frequency or core "
                            "cap within %.1fs" % (p["limit"], p["max"], budget_due, tol)))
            elif caps:
                out.append(("PASS", "cap-engaged", "budget below max briefly at %ss; cap seen at %ss: %s"
                            % (budget_due, caps[0]["t"], series.cap_text(caps[0]))))
            else:
                out.append(("NOT-REACHED", "cap-engaged", "budget dipped below max only for <%.1fs at %ss; no cap"
                            % (tol, budget_due)))
    elif thermal_caps:
        s = thermal_caps[0]
        out.append(("PASS", "cap-engaged", "cap at %ss with an adaptive cooler on (PPM budget unreadable): %s" % (
            s["t"], series.cap_text(s))))
    else:
        out.append(("NOT-REACHED", "cap-engaged", "the stock budget never fell below the CPU table maximum%s: no "
                    "frequency or core cap (peak CPU %s, board %s). cATM+ target Tj comes from the closed peer "
                    "(bounded by clctm 50..85 °C, lower as the board nears 41..43 °C)"
                    % ("" if readable else " (PPM budget unreadable)", c(peak_cpu), c(peak_board))))
    # released
    if thermal_caps:
        last = S[-1]
        if series.capped(last):
            if ppm_limiting(last) or any(series.state(last, k) for k in adaptive):
                out.append(("INCOMPLETE", "cap-released", "still capped and limiting at the end: %s" % series.cap_text(last)))
            else:
                free_since = None
                for s in S:
                    if ppm_limiting(s) or any(series.state(s, k) for k in adaptive):
                        free_since = None
                    else:
                        free_since = s["t"] if free_since is None else free_since
                if free_since is not None and last["t"] - free_since >= tol:
                    out.append(("FAIL", "cap-released", "cap stayed %ds after the budget and adaptive coolers "
                                "released: %s" % (round(last["t"] - free_since), series.cap_text(last))))
                else:
                    out.append(("INCOMPLETE", "cap-released", "capped at the last sample: %s" % series.cap_text(last)))
        else:
            back = next((s for s in S if s["t"] > thermal_caps[-1]["t"] and not series.capped(s)), None)
            out.append(("PASS", "cap-released", "full frequency and every CPU back at %ss (CPU %s)"
                        % (back["t"], c(series.temp(back, "mtktscpu")))))
    else:
        out.append(("NOT-REACHED", "cap-released", "no thermal cap to release"))
    if other_caps:
        out.append(("INFO", "cap-other", "%d samples capped without a thermal cause (%s; another PPM policy, "
                    "e.g. screen off or low battery?); first at %ss"
                    % (len(other_caps), "PPM thermal budget not below the maximum" if readable else
                       "no adaptive cooler on", other_caps[0]["t"])))
    return out


def judge(trace):
    """All verdict lines for a parsed trace: [(status, item, detail)]."""
    out = []
    h, S, F = trace["header"], trace["samples"], trace["footer"]
    if h is None or not S:
        return [("FAIL", "trace", "no header or no samples: the controller did not run")]
    series = Series(h, S)
    cfg = h["config"]
    events = {e["what"]: e for e in trace["events"]}
    if trace["bad_lines"]:
        out.append(("FAIL", "trace", "%d unreadable lines" % trace["bad_lines"]))
    if F is None:
        out.append(("FAIL", "trace", "no footer: the controller ended without cleaning up (crash or reboot)"))

    # policy as loaded
    conds = h.get("conditions") or {}
    conds = None if all(v is None for v in conds.values()) else conds
    proc = h.get("proc") or {}
    ctm = proc.get("clctm")
    atm = proc.get("clatm_setting")
    mism, other, unver, absent = tp.policy_check(
        h["topology"], conds, ctm and tp.parse_ctm(ctm), atm and tp.parse_atm_min_cpu(atm),
        tp.parse_bcct(proc.get("clbcct")))
    if mism or other:
        out.append(("FAIL", "policy-loaded", "; ".join(mism + other)))
    else:
        out.append(("PASS", "policy-loaded", "live trips, bindings, EXIT/conditions, clctm and clbcct equal stock"))
    if absent:
        out.append(("INFO", "policy-absent", "stock coolers this kernel does not expose: " + ", ".join(absent)))
    if unver:
        out.append(("TODO", "policy-unverified", ", ".join(unver)))

    # the load itself
    load = [s for s in S if s["phase"] == "load"]
    start_ev, stop_ev = events.get("load-start"), events.get("load-stop") or events.get("abort")
    want = start_ev["workers"] if start_ev else 0
    full = sum(1 for s in load if s.get("workers") == want)
    if not start_ev or not load:
        out.append(("FAIL", "load-ran", "the load never started"))
    elif full < 0.95 * len(load):
        out.append(("FAIL", "load-ran", "%d workers wanted; all running in only %d of %d load samples"
                    % (want, full, len(load))))
    else:
        dur = (stop_ev["t"] if stop_ev else load[-1]["t"]) - start_ev["t"]
        procs = start_ev.get("procs") or []
        wrong = [w for w in procs if not w.get("uid") or w.get("nice") != 19
                 or (w.get("cpus") is not None and len(w["cpus"]) != 1)]
        if len(procs) != want or wrong:
            out.append(("FAIL", "load-ran", "workers not as intended (UID non-zero, nice 19, one CPU each): %s"
                        % (wrong or "%d of %d described" % (len(procs), want))))
        else:
            out.append(("PASS", "load-ran", "%d workers, UID %s, nice 19, pinned to CPUs %s, for %ds%s" % (
                want, sorted({w["uid"] for w in procs}), [w["cpus"] for w in procs], round(dur),
                "" if dur >= cfg["load"] - 2 else " (stopped early)")))

    # safety stop
    ab = events.get("abort")
    if ab:
        out.append(("ABORTED", "safety-stop", "load stopped at %ss: %s" % (ab["t"], ab["reason"])))
    elif F and F.get("stopped"):
        out.append(("ABORTED", "safety-stop", "controller stopped by %s" % F["stopped"]))
    else:
        out.append(("INFO", "safety-stop", "no abort; limits %s, battery %d (0.1 °C)" % (
            ", ".join("%s %s" % (k, c(v)) for k, v in sorted(h["abort_mc"].items()) if v is not None),
            h["battery_abort_dc"])))

    # coolers this load is expected to reach
    zone_cdevs = {cl for _, cl in tp.JUDGED}
    present = {cd["type"] for cd in h["topology"]["cdevs"]}
    for zone, cooler in tp.JUDGED:
        trip = tp.stock_trip(zone, cooler)
        if cooler not in present:
            out.append(("INFO", cooler, "not exposed by this kernel (stock trip %s on %s)" % (c(trip), zone)))
            continue
        status, detail = judge_binding(series, zone, cooler, trip, tolerance(h, zone))
        out.append((status, cooler, detail))
    # trips above the abort limits: never approached by design
    beyond = []
    for zone, trips in tp.STOCK_TRIPS.items():
        for trip, cooler in trips:
            if cooler in zone_cdevs:
                continue
            beyond.append("%s %s" % (cooler, c(trip)))
            if cooler in present and any(series.state(s, cooler) for s in S):
                out.append(("FAIL", cooler, "engaged during the run (stock trip %s on %s)" % (c(trip), zone)))
    out.append(("NOT-REACHED", "beyond-abort", "by design (abort first): " + ", ".join(beyond)))

    status, detail = judge_bcct(series)
    out.append((status, "bcct-limit", detail))
    charging = [s for s in S if s["bat"].get("status") == "Charging"
                and any(v for v in (s.get("bcct") or {}).get("states", {}).values())]
    if charging:
        currents = [s["bat"].get("current") for s in charging if s["bat"].get("current") is not None]
        out.append(("TODO", "charging-current", "charging during %d engaged samples, current_now %s..%s (raw, "
                    "sign/units unverified): that the charger obeys the limit is not proven"
                    % (len(charging), min(currents) if currents else "?", max(currents) if currents else "?")))
    else:
        out.append(("TODO", "charging-current", "not charging while a charging cooler was engaged: the limit's "
                    "effect on current was not exercised"))

    tol = tolerance(h, "mtktscpu")
    out.extend(judge_cap(series, tol))

    # no shutdown, no crash, cleanup
    shut = [cd["type"] for cd in h["topology"]["cdevs"]
            if (tp.is_shutdown(cd["type"]) or cd["type"] in tp.DISRUPTIVE) and any(series.state(s, cd["type"]) for s in S)]
    col = trace["collect"] or {}
    end_boot = (F or {}).get("boot_id") or col.get("boot_id")
    end_up = (F or {}).get("uptime") or col.get("uptime")
    problems = []
    if shut:
        problems.append("shutdown/modem coolers engaged: " + ", ".join(shut))
    if any(s.get("guard_shutdown") for s in S):
        problems.append("battery guard requested a shutdown")
    if end_boot is None or end_boot != h.get("boot_id"):
        problems.append("boot changed or unreadable (%s -> %s)" % (h.get("boot_id"), end_boot))
    elif end_up is None or h.get("uptime") is None or end_up <= h["uptime"]:
        problems.append("uptime did not advance (%s -> %s)" % (h.get("uptime"), end_up))
    out.append(("FAIL" if problems else "PASS", "no-shutdown", "; ".join(problems) or
                "same boot, uptime %.0f -> %.0f s, no shutdown cooler or guard request" % (h["uptime"], end_up)))

    start = h["start"]
    problems = []
    for key, name in (("peer", "thermalloadalgod"), ("guard", "flip-batt-guard")):
        pids = [tuple(s.get(key) or ()) for s in S] + [tuple((F or {}).get(key) or ())] + (
            [tuple(col.get(key) or ())] if col else [])
        if len(start.get(key) or ()) != 1 or any(x != tuple(start[key]) for x in pids):
            problems.append("%s PID changed or missing (%s -> %s)" % (name, start.get(key), sorted(set(pids))))
    uids = (F or {}).get("peer_uids") or col.get("peer_uids")
    if not uids or any(u != 1000 for u in uids[0]):
        problems.append("thermalloadalgod UID at the end: %s" % uids)
    out.append(("FAIL" if problems else "PASS", "daemons", "; ".join(problems) or
                "thermalloadalgod (UID 1000) and flip-batt-guard kept their PIDs"))

    problems = []
    for name, rec in (("footer", F), ("collect", trace["collect"])):
        if rec is None:
            continue
        if rec.get("cleanup_complete") is not True or rec.get("workers_left") != []:
            problems.append("%s: worker cleanup unconfirmed (complete=%r, workers=%r)" %
                            (name, rec.get("cleanup_complete"), rec.get("workers_left")))
        if rec.get("wakelock_held"):
            problems.append("%s: wake lock still held" % name)
    if F is None:
        problems.append("no footer: cleanup unconfirmed")
    out.append(("FAIL" if problems else "PASS", "load-gone", "; ".join(problems) or
                "no load process left, wake lock released"))

    if F and F.get("back_near_start"):
        out.append(("PASS", "temperatures-back", "CPU within 3 °C, board 2 °C, battery 1.5 °C of the start, coolers "
                    "and caps released, for %ds" % cfg["settle"]))
    else:
        last = S[-1]
        out.append(("INCOMPLETE", "temperatures-back", "cool-down ended before the start was regained: CPU %s (start "
                    "%s), board %s (start %s), battery %s (start %s) (0.1 °C)" % (
                        c(series.temp(last, "mtktscpu")), c(series.temp(start, "mtktscpu")),
                        c(series.temp(last, "mtktsAP")), c(series.temp(start, "mtktsAP")),
                        last["bat"].get("temp"), start["bat"].get("temp"))))

    boosted = sum(1 for s in S if any(f[1] is not None and f[2] is not None and f[1] >= f[2] for f in s["f"]))
    if boosted:
        out.append(("INFO", "observer", "%d of %d samples had the CPU minimum at its maximum (USB boost vote, "
                    "docs/platform/power-boot-votes.md)" % (boosted, len(S))))
    disp = sorted({s.get("display") for s in S}, key=str)
    out.append(("INFO", "screen", "display flag %s during the run; battery %s, chargers %s at the start" % (
        disp, start["bat"].get("status"), start["bat"].get("online"))))

    # gate: the throttling acceptance
    st = {item: status for status, item, _ in out}
    need = ("cpu_adaptive_0", "cap-engaged", "cap-released")
    if any(st.get(k) == "FAIL" for k in need):
        out.append(("FAIL", "throttling-gate", "a throttling rule failed (see above)"))
    elif all(st.get(k) == "PASS" for k in need):
        out.append(("PASS", "throttling-gate", "adaptive cooler engaged at the stock trip, the frequency/core cap "
                    "fell, and both released on cool-down"))
    else:
        out.append(("TODO", "throttling-gate", "not proven: " + ", ".join("%s %s" % (k, st.get(k)) for k in need)))
    return out


def overall(results):
    statuses = [s for s, _, _ in results]
    fails = statuses.count("FAIL")
    if fails:
        return "FAIL", min(fails, 99)
    if "ABORTED" in statuses:
        return "ABORTED", EXIT_CODES["ABORTED"]
    if "INCOMPLETE" in statuses:
        return "INCOMPLETE", EXIT_CODES["INCOMPLETE"]
    gate = [s for s, item, _ in results if item == "throttling-gate"]
    if gate != ["PASS"]:
        return "NOT-PROVEN", EXIT_CODES["NOT-PROVEN"]
    return "PASS", 0


def report(results, stream=sys.stdout):
    for status, item, detail in results:
        stream.write("%-11s %-18s %s\n" % (status, item, detail))
    verdict, code = overall(results)
    reached = [item for s, item, _ in results if s == "PASS" and item.startswith(("cpu_adaptive", "mtk-cl-"))]
    unreached = [item for s, item, _ in results if s == "NOT-REACHED"]
    stream.write("VERDICT %s (engaged and released: %s; not reached: %s)\n"
                 % (verdict, ", ".join(reached) or "none", ", ".join(unreached) or "none"))
    return code


# ---------------------------------------------------------------------------------------------------------------
# Phone transport (tools/flip ssh; the phone script goes on standard input)

def phone(command, args=(), timeout=60, script=None):
    """One short SSH call. Every contact is also the host heartbeat flip-deadman waits for (2700 s)."""
    script = script if script is not None else PHONE.read_bytes()
    cmd = "touch /run/flip-heartbeat 2>/dev/null; python3 -I - %s %s" % (command, " ".join(args))
    try:
        r = subprocess.run([str(ROOT / "tools/flip"), "ssh", cmd], input=script, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)
    return r, r.stderr.decode("utf-8", "replace").strip()


def last_json(text):
    for line in reversed(text.splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return None


OPTION_KEYS = ("--load-seconds", "--cooldown-seconds", "--baseline-seconds", "--interval", "--settle-seconds",
               "--workers")


def split_args(argv):
    opts, out, keep = [], None, False
    it = iter(argv)
    for a in it:
        if a in OPTION_KEYS:
            try:
                opts += [a, str(float(next(it))) if a == "--interval" else str(int(next(it)))]
            except (StopIteration, ValueError):
                raise SystemExit("%s needs a number" % a)
        elif a == "--out":
            out = next(it, None)
        elif a == "--keep":
            keep = True
        else:
            raise SystemExit("unknown argument %r\n%s" % (a, __doc__))
    return opts, out, keep


def cmd_check(opts):
    r, err = phone("check", opts)
    res = r and last_json(r.stdout.decode("utf-8", "replace"))
    if res is None:
        print("phone unreachable or no answer: %s" % err)
        return 4
    for line in res.get("refusals", []):
        print("REFUSED     admission          %s" % line)
    print(json.dumps(res.get("facts"), indent=1))
    print("ADMITTED" if res.get("admitted") else "NOT ADMITTED")
    return 0 if res.get("admitted") else 3


def cmd_start(opts):
    # one host heartbeat now (flip-deadman), then no traffic: an open SSH session keeps the USB boost vote alive
    r, err = phone("start", opts)
    res = r and last_json(r.stdout.decode("utf-8", "replace"))
    if res is None:
        print("phone unreachable or no answer: %s" % err)
        return 4, None
    for line in res.get("refusals", []):
        print("REFUSED     admission          %s" % line)
    if not res.get("admitted"):
        return 3, None
    if not res.get("started"):
        print("controller did not start: %s" % res)
        return 4, None
    print("started controller %s at %s" % (res["started"], time.strftime("%H:%M:%S")))
    return 0, res


def cmd_status():
    r, err = phone("status")
    res = r and last_json(r.stdout.decode("utf-8", "replace"))
    print(json.dumps(res) if res else "phone unreachable: %s" % err)
    return 0 if res else 4


def default_out():
    d = ROOT / "build/logs/thermal-load"
    d.mkdir(parents=True, exist_ok=True)
    return d / ("%s.jsonl" % time.strftime("%Y%m%d-%H%M%S"))


def cmd_fetch(out, keep):
    r, err = phone("status")
    st = r and last_json(r.stdout.decode("utf-8", "replace"))
    if st is None:
        print("phone unreachable: %s" % err)
        return 4
    if not st.get("exists"):
        print("no run on the phone")
        return 4
    if st.get("alive"):
        print("run still going (%s); fetch later or stop it" % (st.get("status") or {}).get("phase"))
        return 4
    r, err = phone("collect", timeout=180)
    if r is None or r.returncode:
        print("collect failed: %s" % err)
        return 4
    text = r.stdout.decode("utf-8", "replace")
    path = Path(out) if out else default_out()
    path.write_text(text)
    print("trace: %s" % path)
    code = report(judge(parse_trace(text)))
    if not keep:
        r, err = phone("cleanup")
        res = r and last_json(r.stdout.decode("utf-8", "replace"))
        if not res or not res.get("removed"):
            print("cleanup on the phone failed: %s %s" % (res, err))
    return code


def cmd_stop():
    r, err = phone("stop")
    res = r and last_json(r.stdout.decode("utf-8", "replace"))
    print(json.dumps(res) if res else "phone unreachable: %s" % err)
    return 0 if res and r.returncode == 0 and res.get("cleanup_complete") is True and res.get("workers_left") == [] else 4


def wait_silently(cfg, poll_every=120):
    """No traffic during the load (USB boost); during cool-down one short status poll every 2 minutes."""
    load_end = cfg["baseline"] + cfg["load"] + 5
    time.sleep(load_end)
    waited, limit = load_end, cfg["baseline"] + cfg["load"] + cfg["cooldown"] + 60
    while waited < limit:
        time.sleep(min(poll_every, limit - waited))
        waited += poll_every
        r, _ = phone("status")
        st = r and last_json(r.stdout.decode("utf-8", "replace"))
        if st and st.get("exists") and not st.get("alive"):
            return True
    return False


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    cmd, rest = argv[0], argv[1:]
    try:
        opts, out, keep = split_args(rest) if cmd not in ("judge", "policy") else ([], None, False)
    except SystemExit as exc:
        print(exc)
        return 2
    if cmd == "policy":
        return cmd_policy(rest[0] if rest else STOCK_CONF)
    if cmd == "judge":
        if len(rest) != 1:
            print(__doc__)
            return 2
        return report(judge(parse_trace(Path(rest[0]).read_text())))
    if cmd == "check":
        return cmd_check(opts)
    if cmd == "start":
        return cmd_start(opts)[0]
    if cmd == "status":
        return cmd_status()
    if cmd == "fetch":
        return cmd_fetch(out, keep)
    if cmd == "stop":
        return cmd_stop()
    if cmd == "run":
        cfg = tp.parse_args(opts)
        code, _ = cmd_start(opts)
        if code:
            return code
        try:
            if not wait_silently(cfg):
                print("the controller outlived its own limits: stopping it")
                cmd_stop()
        except KeyboardInterrupt:
            print("interrupted: stopping the run on the phone")
            cmd_stop()
        return cmd_fetch(out, keep)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
