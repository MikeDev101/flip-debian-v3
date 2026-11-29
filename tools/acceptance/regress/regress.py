#!/usr/bin/env python3
"""On-phone regression suite: run every check, remember the result per check, and say what got WORSE since the
last run. Standard library only. Run ON THE PHONE as root after every deploy:

    regress.py [--tier silent,audible,radio] [--checks DIR] [--state DIR] [--build ID] [--only NAME]

A check is an executable in the checks directory named NN-name.TIER (TIER: silent = changes and sounds nothing;
audible = makes a sound or vibrates; radio = uses the network). It prints lines "PASS|FAIL|INFO|TODO  item  text"
(the convention of tools/acceptance/check-*.sh) and its exit status is its number of FAILs. TODO means "not
checked by a machine": it is never counted as working. A check that prints nothing, is killed by the time
limit or exits non-zero without a FAIL line is recorded as BROKEN, which is a failure of the suite itself.
Previously passing items that go missing or become unverified keep the suite failing until coverage returns.

Results: one line per item, "check<TAB>item<TAB>status<TAB>text", in STATE/last.tsv (previous run kept as
previous.tsv, every run appended to history.tsv with time and build). Stored data is bounded: at most 200
items per check, 200 characters per text, and history.tsv is cut back to its newest 4000 lines whenever it
exceeds 8000. Output: every item that is not PASS,
then the comparison with the previous run. Exit status: 0 nothing failed and nothing regressed; 1 otherwise;
2 could not run. Default tier is silent only: nothing audible or on the network happens unless asked for."""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import time

STATUSES = ("PASS", "FAIL", "INFO", "TODO")
LIMIT_SECONDS = 120
ITEM_LIMIT = 200          # result lines accepted from one check
TEXT_LIMIT = 200          # characters kept of one result text
HISTORY_LIMIT = 4000      # lines kept in history.tsv (trimmed when twice that)


def run_check(path):
    """[(item, status, text)] for one check executable."""
    try:
        done = subprocess.run([str(path)], capture_output=True, text=True, timeout=LIMIT_SECONDS, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return [("(check)", "BROKEN", "no result within %d s" % LIMIT_SECONDS)]
    except OSError as error:
        return [("(check)", "BROKEN", "cannot run: %s" % error.strerror)]
    items = []
    for line in done.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0] in STATUSES:
            items.append((parts[1][:60], parts[0], parts[2].replace("\t", " ")[:TEXT_LIMIT] if len(parts) > 2 else ""))
    fails = sum(1 for item in items if item[1] == "FAIL")
    if not items:
        return [("(check)", "BROKEN", "printed no result line (status %d)" % done.returncode)]
    if len(items) > ITEM_LIMIT:
        return [("(check)", "BROKEN", "printed %d result lines, more than %d" % (len(items), ITEM_LIMIT))]
    if (done.returncode != 0) != (fails != 0):
        items.append(("(check)", "BROKEN", "exit status %d does not match %d FAIL lines" % (done.returncode, fails)))
    names = [item[0] for item in items]
    if len(set(names)) != len(names):
        items.append(("(check)", "BROKEN", "an item name is used twice"))
    return items


def load(path):
    found = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            parts = line.split("\t")
            if len(parts) == 4:
                found[(parts[0], parts[1])] = (parts[2], parts[3])
    return found


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--tier", default="silent")
    parser.add_argument("--checks", default=str(Path(__file__).resolve().parent / "checks"))
    parser.add_argument("--state", default="/var/lib/flip/regress")
    parser.add_argument("--build", default="")
    parser.add_argument("--only")
    try:
        options = parser.parse_args(argv)
    except SystemExit:
        return 2
    tiers = set(options.tier.split(","))
    if not tiers <= {"silent", "audible", "radio"}:
        print("unknown tier", file=sys.stderr)
        return 2
    directory, state = Path(options.checks), Path(options.state)
    if not directory.is_dir():
        print("no checks directory", file=sys.stderr)
        return 2
    checks = sorted(path for path in directory.iterdir() if path.is_file() and os.access(path, os.X_OK) and path.suffix[1:] in ("silent", "audible", "radio"))

    def eligible(name):
        path = Path(name)
        return path.suffix[1:] in tiers and (not options.only or options.only in (path.stem, path.name))

    selected = [path for path in checks if eligible(path.name)]
    try:
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (state / ".lock").open("a+b") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("another regression run is using the state directory", file=sys.stderr)
                return 2
            return run_suite(checks, selected, eligible, state, options.build)
    except OSError as error:
        print("regression state: %s" % error.strerror, file=sys.stderr)
        return 2


def run_suite(checks, selected, eligible, state, build):
    previous = load(state / "last.tsv")
    required = {key for key, result in previous.items() if eligible(key[0]) and result[0] in ("PASS", "FAIL", "MISSING", "UNVERIFIED")}
    if not selected and not required:
        print("no checks selected", file=sys.stderr)
        return 2
    now = {key: result for key, result in previous.items() if not eligible(key[0])}
    ran = set()
    for path in selected:
        for item, status, text in run_check(path):
            key = (path.name, item)
            if key in required and status in ("INFO", "TODO"):
                status, text = "UNVERIFIED", f"{status}: {text}"[:TEXT_LIMIT]
            now[key] = (status, text)
            ran.add(key)
    missing = required - now.keys()
    for key in missing:
        now[key] = ("MISSING", "previously passing item no longer reported")
        ran.add(key)
    lines = ["%s\t%s\t%s\t%s" % (check, item, status, text) for (check, item), (status, text) in sorted(now.items())]
    temporary = state / "last.tsv.new"
    temporary.write_text("\n".join(lines) + ("\n" if lines else ""))
    if (state / "last.tsv").exists():
        os.replace(state / "last.tsv", state / "previous.tsv")
    os.replace(temporary, state / "last.tsv")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    with open(state / "history.tsv", "a") as history:
        for (check, item) in sorted(ran):
            history.write("%s\t%s\t%s\t%s\t%s\n" % (stamp, build, check, item, now[(check, item)][0]))
    try:                                                                        # bounded: the oldest half goes when it has doubled
        lines = (state / "history.tsv").read_text().splitlines()
        if len(lines) > 2 * HISTORY_LIMIT:
            (state / "history.tsv.new").write_text("\n".join(lines[-HISTORY_LIMIT:]) + "\n")
            os.replace(state / "history.tsv.new", state / "history.tsv")
    except OSError:
        pass
    bad = {"FAIL", "BROKEN", "MISSING", "UNVERIFIED"}
    counts = {status: sum(1 for key in ran if now[key][0] == status)
              for status in STATUSES + ("BROKEN", "MISSING", "UNVERIFIED")}
    print("ran %d checks, %d items: %s" % (len(selected), len(ran), ", ".join("%d %s" % (counts[s], s) for s in counts if counts[s])))
    skipped = [path.name for path in checks if path not in selected]
    if skipped:
        print("NOT RUN this time (%d): %s" % (len(skipped), " ".join(skipped)))
    for key in sorted(ran):
        if now[key][0] in bad or now[key][0] == "TODO":
            print("%-6s %s %s: %s" % (now[key][0], key[0], key[1], now[key][1]))
    regressed = [key for key in sorted(ran - missing) if now[key][0] != "PASS" and previous.get(key, ("",))[0] == "PASS"]
    fixed = [key for key in sorted(ran) if now[key][0] == "PASS" and previous.get(key, ("",))[0] in bad]
    for key in regressed:
        print("REGRESSION %s %s: was PASS, now %s: %s" % (key[0], key[1], now[key][0], now[key][1]))
    for key in sorted(key for key in missing if previous[key][0] == "PASS"):
        print("REGRESSION %s %s: was PASS, no longer reported" % key)
    for key in fixed:
        print("fixed      %s %s" % key)
    failed = any(now[key][0] in bad for key in ran)
    return 1 if failed or regressed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
