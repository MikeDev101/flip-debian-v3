"""Recover a known interrupted test's call rows through the real Call history UI.

FLIP_TEST_CALL_IDS is an explicit comma-separated set of identities already proven
by the operator to belong to that test. This module never guesses by time, number
or direction. Only a complete newest prefix of groups may be removed. The exact
count is read in the confirmation before Delete, and the entire remaining store
must match. No numbers or names leave the handset; only the count is published.
"""
import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import journey as j


def groups(phone):
    script = '''import sqlite3,json
with sqlite3.connect("file:/var/lib/flip/calls.sqlite?mode=ro",uri=True) as db:
 rows=db.execute("select id,peer,ended from calls order by started desc,id desc").fetchall()
result=[];previous=None
for ident,peer,ended in rows:
 if not ended: raise SystemExit("a call is unfinished")
 if result and peer==previous: result[-1].append(ident)
 else: result.append([ident])
 previous=peer
print(json.dumps(result))
'''
    return json.loads(phone.ssh("python3 -c " + shlex.quote(script)))


def selection(before, targets):
    if not targets or len(targets) != len(set(targets)) or any(not re.fullmatch(r"[0-9a-f]{32}", t) for t in targets):
        raise j.JourneyError("explicit unique test-call identities are required")
    wanted = set(targets)
    seen = set()
    count = 0
    for group in before:
        if seen == wanted:
            break
        if not group or not set(group) <= wanted or seen.intersection(group):
            raise j.JourneyError("test calls are not a complete newest prefix of groups")
        seen.update(group)
        count += 1
    if seen != wanted:
        raise j.JourneyError("some approved test calls are absent")
    return count


def run(phone):
    targets = os.environ.get("FLIP_TEST_CALL_IDS", "").split(",")
    before = groups(phone)
    rows = selection(before, targets)
    expected = before[rows:]
    phone.call_history_select()
    phone.delete_ticked(rows, "Delete calls?", f"{len(targets)} calls" if len(targets) != 1 else "1 call",
                        "confirmation", "Delete only the known interrupted test calls")
    after = groups(phone)
    if after != expected:
        raise j.JourneyError("the remaining call history differs from the preserved groups")
    phone.steps.append(f"deleted exactly {len(targets)} known test calls; all older groups preserved")
