#!/usr/bin/python3 -B
"""The storage exhausted for every unprivileged writer, and back, without the photo and
picture-message steps of storage_full (held: a photo cannot be checked before Send at full storage, and picture
messages need mobile data this line lacks).

  before     a far-end text is received, stored once and shown (the run's conversation);
  threshold  usable space at stock's FULL level: the SMS memory reported full before any failed save (RIL 102, 0);
  full       the ballast grown as nobody until the kernel refuses one more block (root's reserve whole): Settings >
             Storage agrees; a far-end text is held by the network (no receipt, no row, no spool file; a bridge NACK is
             a finding); a draft written then is kept or refused on the screen (lost without a word is a finding); a
             text sent then is sent or refused on the screen (an unknown outcome is a finding); every store intact;
  after      the ballast removed: memory available reported (RIL 102, 1), the held text delivered once after it, a new
             far-end text arrives, a text goes; every store intact, the spool empty.
Admission, the ballast and its keeper, the draft proof and the tidy-up are storage_full's. The phone is silent."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import secrets
import subprocess
import time

import journey as j

FULL = j.load("storage_full")


def run(phone):
    facts, number, drafts = FULL.admit(phone)
    findings, problem = [], None
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    camera_before = phone.files(FULL.CAMERA)
    with phone.silent():
        try:
            FULL.receive(phone, number, "before")               # reception works, and the conversation exists
            with FULL.ballast(phone, stamp, FULL.free(facts["space"]) + FULL.CAP_SLACK) as held:
                FULL.threshold(phone, held)
                now = held.fill(0, exhaust=True)
                if now["bavail"] or FULL.reserve(now) < FULL.RESERVE_FLOOR:
                    raise j.JourneyError("full: the storage could not be held full with root's reserve kept")
                phone.steps.append(f"full: 0 blocks free for unprivileged users; root's reserve "
                                   f"{FULL.reserve(now) // FULL.MIB} MiB kept")
                FULL.storage_shown(phone)
                held_text = FULL.refused_text(phone, held, number, findings)
                FULL.draft_at_full(phone, number, drafts, findings)
                held.fill(0, exhaust=True)
                FULL.send_text(phone, number, drafts, findings, "full: a text")
                if FULL.integrity(phone):
                    raise j.JourneyError("full: a store fails its integrity check")
                phone.steps.append("full: every store passes SQLite's integrity check")
                removed = FULL.clock(phone) - 1
            if FULL.free(FULL.space(phone)) < FULL.free(facts["space"]) - 2 * FULL.CAP_SLACK:
                raise j.JourneyError("after: the free space did not come back with the ballast removed")
            FULL.recovery(phone, number, drafts, held_text, removed, findings)
        except (j.JourneyError, subprocess.SubprocessError) as failed:
            problem = failed
        try:
            FULL.tidy(phone, number, drafts, [], camera_before)
        except (j.JourneyError, subprocess.SubprocessError) as untidy:
            problem = j.JourneyError((f"{problem}; and " if problem else "") + f"NOT TIDIED: {untidy}")
        try:
            FULL.untouched(phone, drafts)
        except (j.JourneyError, subprocess.SubprocessError) as touched:
            problem = j.JourneyError((f"{problem}; and " if problem else "") + str(touched))
    if problem:
        raise problem
    if FULL.integrity(phone):
        raise j.JourneyError("a store fails its integrity check at the end")
    if findings:
        raise j.JourneyError("findings: " + "; ".join(findings))
    phone.home()
