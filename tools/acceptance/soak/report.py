#!/usr/bin/env python3
"""Judge a soak run recorded by sample.sh (tools/acceptance/soak). Lines: PASS|FAIL|INFO <item> <detail>;
exit status = number of FAIL lines (capped at 125), 2 on usage error.

Fails on: a reboot during the run; a resident process (present in the first and the last sample) that was
restarted; its RSS growing by more than max(2 MiB, 20 %) or its file descriptors by more than 8; MemAvailable
falling by more than 20 MiB; a bounded log over its ceiling or any other file growing by more than 512 KiB."""
import re
import sys

CEILINGS = [(re.compile(r"^/var/log/android-shim\.log(\.1)?$"), 2 * 1024 * 1024 + 4096),   # collector, 2 x 2 MiB
            (re.compile(r"^/run/flip-modem\.events(\.1)?$"), 256 * 1024 + 4096),          # radio journal
            # the property store stays inside the 64 KiB vendor readers once read in one go:
            # android-shim compacts it; propshim reads past it in chunks, the stock readers' own code may not)
            (re.compile(r"^/run/android-props$"), 64 * 1024)]
GROWTH_LIMIT = 512 * 1024
RSS_KIB, RSS_SHARE, FD_GROWTH, MEM_DROP_KIB = 2048, 0.20, 8, 20 * 1024


def parse(text):
    samples = []
    for line in text.splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "T":
            epoch, uptime = rest.split()
            samples.append(dict(epoch=int(epoch), uptime=float(uptime), mem=None, procs={}, files={}))
        elif not samples or kind == "E":
            continue
        elif kind == "M":
            total, avail = rest.split()
            samples[-1]["mem"] = (int(total), int(avail))
        elif kind == "P":
            fields = rest.split(" ", 4)
            if len(fields) == 5 and all(f.isdigit() for f in fields[:4]):
                pid, start, rss, fds, comm = fields
                samples[-1]["procs"][int(pid)] = (int(start), int(rss), int(fds), comm)
        elif kind == "F":
            size, path = rest.split(" ", 1)
            samples[-1]["files"][path] = int(size)
    return samples


def judge(samples):
    results = []
    say = lambda status, item, detail: results.append((status, item, detail))
    if len(samples) < 2:
        say("FAIL", "samples", "%d sample(s): nothing to compare" % len(samples)); return results
    first, last = samples[0], samples[-1]
    hours = (last["epoch"] - first["epoch"]) / 3600
    say("INFO", "window", "%d samples over %.1f h" % (len(samples), hours))
    reboots = [i for i in range(1, len(samples)) if samples[i]["uptime"] < samples[i - 1]["uptime"]]
    say("FAIL" if reboots else "PASS", "no-reboot",
        "rebooted before sample(s) %s" % reboots if reboots else "uptime grew through every sample")
    if reboots:                                   # what follows compares one boot with itself
        first = samples[reboots[-1]]
    resident = {}
    for pid, (start, rss, fds, comm) in first["procs"].items():
        resident.setdefault(comm, set()).add((pid, start))
    restarted, grew = [], []
    window = samples[samples.index(first):]
    def ids_of(sample, comm):
        return {(pid, start) for pid, (start, _, _, c) in sample["procs"].items() if c == comm}
    def transient(comm):
        """A new process at every sample (a loop's sleep, found on the phone 2026-11-19: flip-deadman's
        sleep 60), never one process in two samples in a row: not a resident that restarted. Needs three samples:
        with two, a restart and a transient look the same, and a restart is assumed."""
        return len(window) >= 3 and not any(ids_of(a, comm) & ids_of(b, comm) for a, b in zip(window, window[1:]))
    for comm, ids in sorted(resident.items()):
        now = ids_of(last, comm)
        if not now or transient(comm):
            continue                              # ended (one-shot or transient): not a resident process
        if not ids & now:
            restarted.append(comm); continue
        for pid, start in ids & now:
            _, rss0, fd0, _ = first["procs"][pid]
            _, rss1, fd1, _ = last["procs"][pid]
            if rss1 - rss0 > max(RSS_KIB, RSS_SHARE * rss0):
                grew.append("%s RSS %d -> %d kB" % (comm, rss0, rss1))
            if fd1 - fd0 > FD_GROWTH:
                grew.append("%s fds %d -> %d" % (comm, fd0, fd1))
    say("FAIL" if restarted else "PASS", "no-restarts",
        "restarted: " + ", ".join(restarted) if restarted else "%d resident processes kept their identity" % len(resident))
    say("FAIL" if grew else "PASS", "no-growth", "; ".join(grew) if grew else "RSS and descriptors within bounds")
    if first["mem"] and last["mem"]:
        drop = first["mem"][1] - last["mem"][1]
        say("FAIL" if drop > MEM_DROP_KIB else "PASS", "mem-available",
            "MemAvailable %d -> %d MiB" % (first["mem"][1] // 1024, last["mem"][1] // 1024))
    over = []
    for path, size in sorted(last["files"].items()):
        ceiling = next((limit for rx, limit in CEILINGS if rx.match(path)), None)
        if ceiling is not None:
            if max(s["files"].get(path, 0) for s in samples) > ceiling:
                over.append("%s over its %d KiB ceiling" % (path, ceiling // 1024))
        elif size - first["files"].get(path, 0) > GROWTH_LIMIT:
            over.append("%s grew %d KiB" % (path, (size - first["files"].get(path, 0)) // 1024))
    say("FAIL" if over else "PASS", "logs-bounded", "; ".join(over) if over else "every file within its bound")
    return results


def main(argv):
    if len(argv) != 1:
        print("usage: report.py SAMPLES", file=sys.stderr); return 2
    results = judge(parse(open(argv[0], encoding="utf-8", errors="replace").read()))
    for status, item, detail in results:
        print("%-4s %s: %s" % (status, item, detail))
    return min(125, sum(1 for status, _, _ in results if status == "FAIL"))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
