#!/usr/bin/env python3
"""Crawl the interface: from Home, press every key as a tap and as a long press in every state reached, and
check rules that must hold everywhere. Host only, sandboxed, synthetic data (see harness.py).

    python3 -I tools/ux/journeys/crawl.py --binary PATH/flip-ui [--states 150] [--depth 6] [--jobs N] [--report FILE] [--map FILE]

Needs an interface built with the state dump (tools/ux/journeys/state-dump/). A state is what a person would
read: page title, depth, softkey labels, focus, the visible texts, switch and slider values (the status bar, the
wall clock and toasts are left out). Two states that differ only in what was typed into a field are one screen
to explore. Every state is reached again by replaying its key path from Home; a key "changes" something when
the state differs afterwards or a toast answers it within 500 ms. Each run copies the fixtures (~100 MB in
/tmp): --jobs bounds that too.

Rules, each reported as a finding with the key path that shows it:
  replay                 the same keys from Home did not reach the same state (timing or nondeterminism)
  crash / hang           the interface died or stopped responding after the key
  no-focus               there are focusable things and none has the focus
  focus-unseen           the focused thing is not fully in view on a settled screen
  truncated              a visible label does not fit its box
  dead-softkey           a softkey shows a label and pressing it changes nothing
  unlabelled-softkey     a softkey shows no label and pressing it changes the screen (left and middle only)
  back                   a key opened a deeper page and Back does not return to the page before
  back-changed           Back returns to that page, but not as it was left (focus moved, rows changed; may be
                         intended, e.g. a missed call seen)
  end / end-changed      End does not return to Home (or Home differs from Home at start)
The map lists every state, its softkeys, where each key leads (another state, or out of the interface:
Terminal, Restart), which keys change it in place, which do nothing, and the toasts keys answer with.
Exit status: 0 no finding, 1 findings, 2 could not run."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness

STATUS_BAR = 18          # shell.c STATUS_H: rows above this are the status bar (clock, battery), not part of a state
SOFT_BAR = 290           # shell.c SCR_H - SOFT_H: the softkey bar
SOFT = {"soft-left": "soft-left", "ok": "soft-middle", "soft-right": "soft-right"}
CLOCK = re.compile(r"^\d{1,2}:\d{2}$")
PROBE = "0=0:0"          # the release of key 0 (none): the shell ignores it, the dump before it shows the screen 500 ms on


def tap(code):
    return "%d=1:60,%d=0:500,%s" % (code, code, PROBE)


def long_press(code):
    # shell.c checks a held End only in the 1 Hz shell_tick (800 ms threshold), so End is held 2 s to open Power
    # every time; other keys 1 s (directions repeat after 350 ms, so a held Down is several steps).
    return "%d=1:%d,%d=0:500,%s" % (code, 2000 if code == harness.KEYS["end"] else 1000, code, PROBE)


def identity(state, screen=False):
    """What makes two screens the same screen for a person. The wall clock is not: a text equal to the status bar
    clock (Home's big clock) counts as "clock", so a minute passing does not make a new state. With screen=True a
    field counts only as empty or not, and a list search header only as searching: what was typed is not a new
    screen to explore (it still is a change; the rows it filters still count)."""
    page = state.get("page", {})
    now = {item.get("text") for item in state["items"] if item["box"][1] < STATUS_BAR and CLOCK.match(item.get("text", ""))}
    def text(item):
        value = item.get("text", "")
        if value in now:
            return "<clock>"
        if screen and item["kind"] == "field":
            return bool(value)
        if screen and page.get("searching") and value.startswith("Search  "):               # ui_components.c search_header
            return "Search"
        return value
    seen = sorted((item.get("role", ""), item["kind"], text(item),
                   item.get("on", item.get("value")), bool(item.get("focused")), item["box"][1] // 4)
                  for item in state["items"]
                  if item.get("cut") != "all" and item.get("role") != "toast" and (item.get("role") or item["box"][1] >= STATUS_BAR)
                  and item["kind"] in ("text", "field", "switch", "slider", "choice"))
    raw = json.dumps([page.get("title"), state.get("depth"), page.get("busy"), state.get("notice"), seen], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def toast(state):
    return next((item.get("text", "") for item in state["items"] if item.get("role") == "toast"), "") if state.get("toast") else ""


def softkey(state, role):
    """The softkey's label; on Home the left and right keys show an icon instead (bell, shortcut: shell.c
    page_refresh_softkeys), which has no role in the dump."""
    for item in state["items"]:
        if item.get("role") == role and item["kind"] == "text" and item.get("text"):
            return item["text"]
    for item in state["items"] if state.get("page", {}).get("home") and role != "soft-middle" else []:
        x, y, w, _ = item["box"]
        if not item.get("role") and item.get("cut") != "all" and y >= SOFT_BAR and (x + w < 80 if role == "soft-left" else x > 160):
            return item.get("text") or "(icon)"
    return ""


def ended(status, dumps):
    """How the interface ended itself, if it did: Power > Restart exits 0 before the timed exit, Terminal exits 10."""
    if status.startswith("unverified: exit 10") or (status == "ok" and dumps and dumps[-1].get("reason") == "terminal"):
        return "exits: Terminal handoff (status 10)"
    if status == "ok" and dumps and dumps[-1].get("reason") != "exit":
        return "exits: restart (status 0)"
    return None


def describe(state):
    page = state.get("page", {})
    focused = [item.get("text", "") for item in state["items"] if item.get("focused") and item["kind"] == "text" and item.get("text") and len(item.get("text", "")) > 1]
    return {"title": "Home" if page.get("home") else page.get("title", ""), "depth": state.get("depth"),
            "softkeys": [softkey(state, role) for role in ("soft-left", "soft-middle", "soft-right")], "focused": focused[:1]}


def settled_findings(state):
    found, page = [], state.get("page", {})
    if page.get("focusable") and not page.get("has_focus"):
        found.append(("no-focus", "%d focusable, none focused" % page["focusable"]))
    if page.get("has_focus") and page.get("focus_seen") in ("part", "none") and not page.get("fullscreen"):
        found.append(("focus-unseen", "the focused item is %s in view" % ("only partly" if page["focus_seen"] == "part" else "not")))
    for item in state["items"]:
        if item.get("truncated") and item.get("cut") != "all" and item.get("role") != "toast":
            found.append(("truncated", "%r does not fit its box" % item.get("text", "")[:40]))
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--states", type=int, default=150)
    parser.add_argument("--depth", type=int, default=6, help="longest key path from Home")
    parser.add_argument("--per-page", type=int, default=12, help="states explored per page (title, and the title of the page "
                        "it was reached from): a search or a long list would otherwise use the whole budget")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 4))
    parser.add_argument("--report"); parser.add_argument("--map")
    options = parser.parse_args()
    if not shutil.which("qemu-arm") or not shutil.which("bwrap") or not Path(options.binary).is_file():
        print("qemu-arm, bwrap and a built interface are needed", file=sys.stderr)
        return 2
    # Settings (theme, brightness, shortcuts, ...) are saved under /etc/flip, which the phone has; without it in the
    # sandbox's empty /etc every save says "Could not save" and those journeys cannot be walked.
    harness.SANDBOX = harness.SANDBOX + ["--dir", "/etc/flip"]
    bench = harness.Bench(options.binary)
    status, _, dumps = bench.trace("")
    if status != "ok" or not dumps:
        print("this interface has no state dump (build it with tools/ux/journeys/state-dump/)", file=sys.stderr)
        return 2
    home = dumps[-1]
    states = {identity(home, True): {"path": [], "state": home, "id": identity(home), "edges": {}}}   # by screen
    queue, findings, runs, pages, skipped = [identity(home, True)], [], 1, {}, set()

    def note(kind, path, text):
        findings.append((kind, " ".join(path) or "(Home)", text))

    for kind, text in settled_findings(home):
        note(kind, [], text)
    while queue:
        batch, queue = queue, []
        jobs = []                                                                  # (state id, key name, gesture name, key script)
        for state_id in batch:
            entry = states[state_id]
            if len(entry["path"]) >= options.depth:
                continue
            prefix = ",".join(script for _, script in entry["path"])
            for name, code in harness.KEYS.items():
                for gesture, step in (("tap", tap(code)), ("hold", long_press(code))):
                    jobs.append((state_id, name, gesture, step, (prefix + "," if prefix else "") + step))
        with ThreadPoolExecutor(options.jobs) as pool:
            outcomes = list(pool.map(lambda job: bench.trace(job[4]), jobs))
        runs += len(jobs)
        follow = []                                                                # checks that need one more run
        for (state_id, name, gesture, step, script), (status, _, dumps) in zip(jobs, outcomes):
            entry = states[state_id]
            label = name if gesture == "tap" else name + "(held)"
            path_names = [step_name for step_name, _ in entry["path"]] + [label]
            before = script.count(",") - step.count(",")                          # the dump taken just before the gesture
            if ended(status, dumps) and len(dumps) > before and identity(dumps[before]) == entry["id"]:
                entry["edges"][label] = ended(status, dumps)
                continue
            if status != "ok" or len(dumps) <= before + 1:
                note("crash" if "crash" in status else "hang", path_names, status if status != "ok" else "no state at exit")
                continue
            if identity(dumps[before]) != entry["id"]:                                # the replay did not reach the state
                note("replay", path_names[:-1], "the same keys led to %r this time" % describe(dumps[before])["title"])
                continue
            after = dumps[-1]
            after_id, after_screen = identity(after), identity(after, True)
            said = toast(dumps[before + step.count(",")]) if not toast(dumps[before]) else ""   # a toast is an answer too
            changed = after_id != entry["id"] or bool(said)
            entry["edges"][label] = after_screen if after_screen != state_id else "changes" if changed else "nothing" if not toast(dumps[before]) else "unknown"
            if said:
                entry.setdefault("toasts", {})[label] = said
            if gesture == "tap" and name in SOFT:
                shown = softkey(entry["state"], SOFT[name])
                if shown and not changed and not toast(dumps[before]):              # under a toast an answer may be unseen
                    note("dead-softkey", path_names, "the key labelled %r changes nothing" % shown)
                if not shown and changed and name != "soft-right":
                    note("unlabelled-softkey", path_names, "the key has no label but changes the screen")
            page = (describe(after)["title"], describe(entry["state"])["title"])
            pages[page] = pages.get(page, 0) + (after_screen not in states)
            if after_screen not in states and (len(states) >= options.states or pages[page] > options.per_page):
                skipped.add(after_screen)                                          # seen, not explored: over a limit
            elif after_screen not in states:
                states[after_screen] = {"path": entry["path"] + [(label, step)], "state": after, "id": after_id, "edges": {}}
                queue.append(after_screen)
                for kind, text in settled_findings(after):
                    note(kind, path_names, text)
                arrived = script.count(",") + 1                                    # the dump just before Back or End
                if name not in ("back", "end") and after.get("depth", 0) > entry["state"].get("depth", 0):
                    follow.append(("back", entry["state"], path_names, script + "," + tap(harness.KEYS["back"]), after_id, arrived))
                follow.append(("end", home, path_names, script + "," + harness.END, after_id, arrived))
        with ThreadPoolExecutor(options.jobs) as pool:
            checked = list(pool.map(lambda item: bench.trace(item[3]), follow))
        runs += len(follow)
        for (kind, expected, path_names, _, arrived, before), (status, _, dumps) in zip(follow, checked):
            if status != "ok" or len(dumps) <= before + 1:
                note("crash" if "crash" in status else "hang", path_names + [kind], status if status != "ok" else "no state at exit")
            elif identity(dumps[before]) != arrived:
                note("replay", path_names, "the same keys led to %r this time" % describe(dumps[before])["title"])
            elif identity(dumps[-1]) != identity(expected):
                where, wanted = describe(dumps[-1]), describe(expected)
                if (where["title"], where["depth"]) != (wanted["title"], wanted["depth"]):
                    note(kind, path_names, "%s leads to %r (depth %s), not %r (depth %s)" % ("Back" if kind == "back" else "End", where["title"], where["depth"], wanted["title"], wanted["depth"]))
                else:                                                              # the same page, but not as it was left
                    note(kind + "-changed", path_names, "%s returns to %r changed: focus %r -> %r" % ("Back" if kind == "back" else "End", where["title"], wanted["focused"], where["focused"]))
    lines = ["# Crawl report", "", "%d states, %d runs, path length up to %d, state limit %d%s, at most %d states per page; %d more states seen and not explored." % (
        len(states), runs, options.depth, options.states, " (REACHED: the crawl is incomplete)" if len(states) >= options.states else "",
        options.per_page, len(skipped - set(states))), "",
        "%d findings." % len(findings), ""]
    if findings:
        lines += ["| rule | keys from Home | what |", "|---|---|---|"] + ["| %s | %s | %s |" % (kind, path, text.replace("|", "/")) for kind, path, text in sorted(set(findings))]
    text = "\n".join(lines) + "\n"
    if options.report:
        Path(options.report).write_text(text)
    if options.map:
        out = {state_id: dict(describe(entry["state"]), path=[step for step, _ in entry["path"]],
                              leads_to={key: target for key, target in entry["edges"].items() if target not in ("changes", "nothing", "unknown")},
                              changes_in_place=[key for key, target in entry["edges"].items() if target == "changes"],
                              does_nothing=[key for key, target in entry["edges"].items() if target == "nothing"], toasts=entry.get("toasts", {}),
                              unknown_under_toast=[key for key, target in entry["edges"].items() if target == "unknown"]) for state_id, entry in states.items()}
        Path(options.map).write_text(json.dumps(out, indent=1, sort_keys=True))
    print(text, end="")
    return 1 if findings else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as error:                                                       # e.g. /tmp full: not a finding
        print("could not run: %s" % error, file=sys.stderr)
        sys.exit(2)
