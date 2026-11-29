"""Call history groups calls on the phone as stock's (docs/ui/call-history-groups.md). Read-only on the phone's own
log: the first row's count "(n)" is the number of consecutive calls of one number at the top of the store (the same
rule: digits, the last ten when both have ten); its Details list that many calls; Delete on it asks "Delete calls?"
with that count and is answered Cancel; the store is compared afterwards. With DELETE_GROUP (for the far-end test
line's calls only) the group's Delete is then confirmed, only when the group's number
is the far-end test line's: afterwards the store holds exactly the other calls. No number is printed or published."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import re

import os
from pathlib import Path

import journey as j

DELETE_GROUP = os.environ.get("FLIP_JOURNEY_DELETE_GROUP") == "1"


def key(number):
    digits = re.sub(r"\D", "", number)
    return digits[-10:] if len(digits) >= 10 else digits


def first_group(phone):
    rows = [line.split("\t") for line in phone.ssh("flip-call-log list-ui 0").splitlines() if line.strip()]
    if not rows or not rows[0][4]:
        return 0
    n = 1
    while n < len(rows) and rows[n][4] and key(rows[n][4]) == key(rows[0][4]):
        n += 1
    return n


def run(phone):
    before = phone.call_log()
    size = first_group(phone)
    if size < 2:
        raise j.JourneyError("the newest calls are not a group of two or more; nothing to check")
    phone.home()
    phone.keys(f"{phone.CALL_KEY}:1500,{j.LEFT_SOFT}:2000")
    phone.expect("Call history", "Options", "Open")
    phone.expect_focus(f"({size})")                             # beside the first row's time
    phone.steps.append(f"the first row counts {size} calls, as the store's newest calls of one number")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Details")                             # Delete is below the fold
    phone.focus_option("Details")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Details", "Name")
    text = str(j.read(phone.screen()))
    listed = sum(len(re.findall(rf"\b{kind}\b", text, re.I)) for kind in ("missed", "incoming", "outgoing"))
    if listed < min(size, 4):                                     # the page shows the first calls of a long group
        raise j.JourneyError(f"Details of the group lists {listed} calls on its first page, expected at least {min(size, 4)}")
    phone.steps.append(f"Details lists the group's calls ({listed} on its first page)")
    phone.keys(f"{j.BACK}:1200")
    phone.expect("Call history")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Details")
    phone.focus_option("Delete", unless=("all",))
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete calls?", f"{size} calls", "Cancel")       # every call of the group, not a first page of them
    phone.keys(f"{j.RIGHT_SOFT}:1500")                           # Cancel
    if phone.call_log() != before:
        raise j.JourneyError("Cancel changed the call log")
    phone.steps.append("Delete asks with the group's count; Cancel leaves the log as it was")
    if DELETE_GROUP:
        rows = [line.split("\t") for line in phone.ssh("flip-call-log list-ui 0").splitlines() if line.strip()]
        far = (Path.home() / ".local/share/flip-far-end/voice-number").read_text().strip()
        if key(rows[0][4]) != key(far):
            raise j.JourneyError("the first group is not the far-end test line's: not deleted")
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Details")
        phone.focus_option("Delete", unless=("all",))
        phone.keys(f"{j.OK}:1500")
        phone.expect("Delete calls?", f"{size} calls", "Cancel")
        phone.keys(f"{j.LEFT_SOFT}:300")
        phone.expect("deleted", timeout=15)
        after = phone.call_log()
        if after != before[size:]:
            raise j.JourneyError("after the group's Delete the log is not exactly the other calls")
        phone.steps.append(f"the group's Delete removed its {size} calls and nothing else")
    phone.home()
