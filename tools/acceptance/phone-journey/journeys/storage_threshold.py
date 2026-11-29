#!/usr/bin/python3 -B
"""The SMS memory reported full at stock's FULL level, a far-end text held by the network, and delivered once when the
space comes back (the proactive report; the part of storage_full that needs neither a photo nor mobile data).

  before     a far-end text is received, stored once and shown (its conversation is the run's);
  threshold  storage_full's ballast takes usable space to 1 MiB or less, not exhausted (stock StorageManager
             DEFAULT_FULL_THRESHOLD_BYTES): within the bridge's 30 s check it reports the SMS memory full before any
             save failed (RIL 102 with 0), as stock's SmsStorageMonitor does;
  held       a far-end text sent meanwhile is not received for HOLD_WAIT s: no receipt, no NACK, no spool file, no row,
             the report still full, every store intact;
  after      the ballast removed: the bridge reports the memory available (RIL 102 with 1), the network delivers the
             held text once, after that report; a new far-end text arrives; every store intact, the spool empty.
Admission, the ballast (one file of its own, its keeper), the draft proof and the tidy-up are storage_full's: the run
refuses on any risk, nothing but its ballast is written by the fill, it deletes its own far-end conversation through
the interface and proves every other draft unchanged. No text or picture is sent from the phone (with
FLIP_THRESHOLD_SEND=1 one text is sent while the memory is reported full, to isolate storage_exhausted's held-text
finding). The phone is silent.
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import os
import secrets
import subprocess
import time

import journey as j

FULL = j.load("storage_full")


def run(phone):
    facts, number, drafts = FULL.admit(phone)
    findings, problem = [], None
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    with phone.silent():
        try:
            FULL.receive(phone, number, "before")               # reception works, and the conversation exists
            with FULL.ballast(phone, stamp, FULL.free(facts["space"]) + FULL.CAP_SLACK) as held:
                FULL.threshold(phone, held)
                held_text = FULL.refused_text(phone, held, number, findings, exhaust=False)
                if os.environ.get("FLIP_THRESHOLD_SEND") == "1":     # isolates storage_exhausted's finding: a text
                    FULL.send_text(phone, number, drafts, findings, "threshold: a text")   # sent while reported full
                removed = FULL.clock(phone) - 1
            if FULL.free(FULL.space(phone)) < FULL.free(facts["space"]) - 2 * FULL.CAP_SLACK:
                raise j.JourneyError("after: the free space did not come back with the ballast removed")
            FULL.recovery(phone, number, drafts, held_text, removed, findings, send=False)
        except (j.JourneyError, subprocess.SubprocessError) as failed:
            problem = failed
        try:
            FULL.tidy(phone, number, drafts, [], phone.files(FULL.CAMERA))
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
