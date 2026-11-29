#!/usr/bin/python3 -B
"""Negative controls: each mutant removes one guarantee from a private copy of the code; the suites must fail on it.

The tree is never edited: the files below are copied to a temporary directory with the repository's layout, the
copy is mutated, and the copy's own suites run (test_sqlite_durability.py, tools/telephony/mms/test_mms.py and
bounded-ingest/test_bounded_ingest.py).
The unmutated copy must pass first (its test counts are the reference). A mutant is killed only when every suite runs
all of its tests and at least one functional assertion fails (FAIL); a suite that stops early (import, syntax, setup,
timeout) is INCOMPLETE and one that only errors is ERRORS ONLY: neither counts. Every record names the tests.
Exit status: mutants not killed; 1 if the control fails; 2 for an unknown selection.

    python3 -B tools/platform/sqlite-durability/run_mutations.py [--receipt FILE] [NAME-PREFIX...]
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
COPIED = ["build/rootfs-overlay/usr/local/lib/flip", "build/rootfs-overlay/usr/local/sbin", "tools/telephony/mms",
          "tools/platform/sqlite-durability", "tools/platform/atomic-file"]
LIB = "build/rootfs-overlay/usr/local/lib/flip/"
SBIN = "build/rootfs-overlay/usr/local/sbin/"
MMS = "tools/telephony/mms/"
H = LIB + "sqlite_durable.py"
MUTANTS = [
    ("D1 no directory sync before COMMIT", H,
     "        if wrote:\n            try:\n                sync_directory(self.directory)",
     "        if False:\n            try:\n                sync_directory(self.directory)"),
    ("D2 no directory sync after COMMIT", H, "        if wrote:\n            self._confirm()", "        pass"),
    ("D3 `with` commits in C, past the barriers", H,
     "        if kind_ is None:\n            try:\n                self.commit()",
     "        return super().__exit__(kind_, value, traceback)\n        if kind_ is None:\n            try:\n"
     "                self.commit()"),
    ("D4 executescript commits by itself", H, 'super().executescript("BEGIN;\\n" + script)',
     "super().executescript(script)"),
    ("D5 statements outside a transaction autocommit", H,
     'if self.in_transaction or what in ("read", "control", "dml"):', "if True:"),
    ("D6 every COMMIT error reported as untouched", H,
     "            if code is not None and code & 0xFF in BUSY and self.in_transaction:", "            if True:"),
    ("D7 a COMMIT error with no code reported as untouched", H,
     "            if code is not None and code & 0xFF in BUSY and self.in_transaction:",
     "            if code is None or (code & 0xFF in BUSY and self.in_transaction):"),
    ("D8 a failed COMMIT does not poison the connection", H, "            self.poisoned = str(error)\n", ""),
    ("D9 barrier() succeeds on a poisoned connection", H,
     "on a poisoned connection.\"\"\"\n        self._usable()\n        try:\n            descriptor = os.open(self.file",
     "on a poisoned connection.\"\"\"\n        try:\n            descriptor = os.open(self.file"),
    ("D10 barrier() skips the database file", H,
     "                os.fsync(descriptor)\n            finally:\n                os.close(descriptor)\n        except OSError as error:\n"
     "            raise CommitUncertain(f\"store not confirmed: database sync failed",
     "                pass\n            finally:\n                os.close(descriptor)\n        except OSError as error:\n"
     "            raise CommitUncertain(f\"store not confirmed: database sync failed"),
    ("D11 scripts are not checked", H, "        if refused:\n            raise sqlite3.ProgrammingError(f\"a durable script",
     "        if False:\n            raise sqlite3.ProgrammingError(f\"a durable script"),
    ("D12 autocommit modes accepted", H, '        if self.isolation_level is None or getattr(self, "autocommit", LEGACY) != LEGACY:',
     "        if False:"),
    ("D13 COMMIT statements accepted", H, 'if what in ("commit", "fixed"):', 'if what in ("fixed",):'),
    ("D14 synchronous FULL", H, 'super().execute("PRAGMA synchronous=EXTRA")', 'super().execute("PRAGMA synchronous=FULL")'),
    ("D15 spilling left on", H, '            super().execute(SPILL_OFF)\n', ""),
    ("D16 a failed sync before COMMIT keeps the transaction", H,
     "            except OSError as error:\n                self._abandon()\n                raise sqlite3.OperationalError",
     "            except OSError as error:\n                raise sqlite3.OperationalError"),
    ("D17 a poisoned catch-up lets the command run", H,
     "        if connection.poisoned:\n            raise sqlite3.OperationalError", "        if False:\n            raise sqlite3.OperationalError"),
    ("D18 a failed store open leaves its connection open", H,
     "    except BaseException:\n        connection.close()\n        raise\n", "    except BaseException:\n        raise\n"),
    ("S1 ingest unlinks without its own barrier", LIB + "message_store.py",
     "                self.db.barrier()\n                confirmed = True\n", "                confirmed = True\n"),
    ("B1 ingest: one transaction for the whole spool", LIB + "message_store.py",
     "spool_names(spool, None, self.INGEST_BATCH)", "spool_names(spool, None, 1 << 62)"),
    ("B2 ingest: no budget (a producer ahead of the cursor keeps the call running)", LIB + "message_store.py",
     "            budget -= len(batch)\n", ""),
    ("B3 ingest: the cursor does not move (names behind it are visited again)", LIB + "message_store.py",
     "spool_names(spool, batch[-1], min(", "spool_names(spool, None, min("),
    ("B4 ingest: every mark in one removal page", LIB + "message_store.py",
     "(after, self.INGEST_BATCH)).fetchall()", "(after, 1 << 62)).fetchall()"),
    ("B5 ingest: an unread entry is not counted", LIB + "message_store.py",
     "                    unread += 1\n", ""),
    ("S2 attachment sweep removes before a barrier", LIB + "message_store.py",
     "            if pending:\n                self.db.barrier()", "            if False:\n                self.db.barrier()"),
    ("S3 message store opens plain sqlite3", LIB + "message_store.py",
     "self.db = sqlite_durable.connect(self.path, timeout=15)", "self.db = sqlite3.connect(self.path, timeout=15)"),
    ("S4 call store opens plain sqlite3", LIB + "call_store.py",
     "self.db = sqlite_durable.connect(self.path, timeout=wait)", "self.db = sqlite3.connect(self.path, timeout=wait)"),
    ("C1 flip-sms: an unrecorded acceptance fails the send", SBIN + "flip-sms",
     "                unrecorded = error\n", "                raise\n"),
    ("C2 flip-sms: a bare ERROR after the submit is a refusal", SBIN + "flip-sms",
     'or (final == "ERROR" and not submits)', 'or final == "ERROR"'),
    ("C3 flip-sms: an uncertain delete exits 1", SBIN + "flip-sms",
     "        sys.exit(1 if sys.argv[1] in (\"send\", \"resend\") else 3)", "        sys.exit(1)"),
    ("C4 flip-message: a draft cleanup failure undoes SENT", SBIN + "flip-message",
     "    try:\n        clear()\n    except (OSError, ValueError, sqlite3.Error) as error:\n"
     "        print(f\"Draft not cleared: {error}\", file=sys.stderr)\n",
     "    clear()\n"),
    ("C5 flip-message: uncertain mutations exit 1", SBIN + "flip-message",
     "        print(\"Message unconfirmed\", file=sys.stderr)\n        sys.exit(3)",
     "        print(\"Message unconfirmed\", file=sys.stderr)\n        sys.exit(1)"),
    ("C6 flip-call-log: an uncertain delete exits 1", SBIN + "flip-call-log",
     "        print(str(error),file=sys.stderr);sys.exit(3)", "        print(str(error),file=sys.stderr);sys.exit(1)"),
    ("C7 flip-call-event: a broken history raises through", SBIN + "flip-call-event",
     "    except Exception as error:      # a failed or unconfirmed", "    except OSError as error:      # a failed or unconfirmed"),
    ("M1 mms store opens plain sqlite3", MMS + "mms_store.py",
     'self.db = sqlite_durable.connect(self.root / "messages.sqlite", timeout=15)',
     'self.db = sqlite3.connect(self.root / "messages.sqlite", timeout=15)'),
    ("M2 mms: an unrecorded accepted submission fails", MMS + "mms_store.py",
     '            raise mms_net.Ambiguous("Message sent; its history is unconfirmed") from e', "            raise"),
    ("M3 mms: a kept retrieval is fetched again", MMS + "mms_store.py",
     "    if conf is None and deadline and time.time() > deadline:", "    conf = None\n    if deadline and time.time() > deadline:"),
    ("M4 mms: a write failure after the request is definite", MMS + "mms_net.py",
     '            sent = method == "POST"             # from here', '            sent = False                        # from here'),
    ("M5 mms: a close failure replaces the confirmation", MMS + "mms_net.py",
     "            try:\n                conn.close()                    # never replaces a response already read, nor the failure above\n"
     "            except (OSError, http.client.HTTPException):\n                pass",
     "            conn.close()"),
    ("M6 mms: an uncertain download exits 1", MMS + "flip-mms",
     '            print(json.dumps(dict(error=reason(e), status="Unconfirmed")))\n            return 3',
     '            print(json.dumps(dict(error=reason(e), status="Unconfirmed")))\n            return 1'),
]
SUITES = ["tools/platform/sqlite-durability/test_sqlite_durability.py", "tools/telephony/mms/test_mms.py",
          "tools/platform/sqlite-durability/bounded-ingest/test_bounded_ingest.py"]
HEADER = re.compile(r"^(FAIL|ERROR): (\w+) \(([\w.]+)\)", re.M)


def run(tree):
    """Each suite's outcome: tests run, the names of failed assertions and of errors, or why it did not complete."""
    outcome = {}
    for suite in SUITES:
        script = tree / suite
        try:
            result = subprocess.run([sys.executable, "-I", "-B", script.name], cwd=script.parent,
                                    capture_output=True, text=True, timeout=900)
        except subprocess.TimeoutExpired:
            outcome[suite] = dict(incomplete="timeout")
            continue
        ran = re.search(r"^Ran (\d+) tests? in", result.stderr, re.M)
        found = {"FAIL": [], "ERROR": []}
        for kind, test, case in HEADER.findall(result.stderr):
            found[kind].append(f"{case.split('.')[-2]}.{test}" if "." in case else f"{case}.{test}")
        outcome[suite] = dict(ran=int(ran.group(1)) if ran else None, failed=sorted(set(found["FAIL"])),
                              errored=sorted(set(found["ERROR"])), status=result.returncode)
    return outcome


def verdict(outcome, control):
    """killed: every suite ran all of its tests and at least one functional assertion failed. Anything that stops a
    suite early (import, syntax, setup, timeout) or only raises errors is not a kill."""
    for suite, result in outcome.items():
        if "incomplete" in result or result["ran"] != control[suite]["ran"]:
            return "INCOMPLETE"
    if any(result["failed"] for result in outcome.values()):
        return "killed"
    return "ERRORS ONLY" if any(result["errored"] for result in outcome.values()) else "SURVIVED"


def main(arguments):
    receipt = None
    if "--receipt" in arguments:
        receipt = Path(arguments.pop(arguments.index("--receipt") + 1)); arguments.remove("--receipt")
    unknown = [n for n in arguments if not any(name.startswith(n) for name, *_ in MUTANTS)]
    if unknown:
        print("unknown mutant selection: " + ", ".join(unknown))
        return 2
    chosen = [m for m in MUTANTS if not arguments or any(m[0].startswith(n) for n in arguments)]
    records = []
    with tempfile.TemporaryDirectory(prefix="flip-durable-mutants-") as work:
        tree = Path(work)
        for part in COPIED:
            shutil.copytree(ROOT / part, tree / part, ignore=shutil.ignore_patterns("__pycache__"))
        control = run(tree)
        if any("incomplete" in r or r["status"] or r["failed"] or r["errored"] or not r["ran"] for r in control.values()):
            print("CONTROL FAILED: the unmutated copy does not pass", json.dumps(control))
            return 1
        print("control: unmutated copy passes", json.dumps({s: r["ran"] for s, r in control.items()}))
        for name, path, old, new in chosen:
            target = tree / path
            original = target.read_text()
            if original.count(old) != 1:
                record = dict(mutant=name, result="STALE")
            else:
                target.write_text(original.replace(old, new, 1))
                try:
                    outcome = run(tree)
                finally:
                    target.write_text(original)
                record = dict(mutant=name, result=verdict(outcome, control),
                              failed=[t for r in outcome.values() for t in r.get("failed", [])],
                              errored=[t for r in outcome.values() for t in r.get("errored", [])])
            records.append(record)
            print(json.dumps(record), flush=True)
    killed = sum(r["result"] == "killed" for r in records)
    summary = (f"control only / 0 attempted" if not records else
               f"{killed} of {len(records)} killed" + ("" if killed == len(records) else
                                                      f"; not killed: {[r['mutant'] for r in records if r['result'] != 'killed']}"))
    print(summary)
    if receipt:
        receipt.write_text(json.dumps(dict(control=control, mutants=records, summary=summary), indent=1) + "\n")
    return len(records) - killed


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
