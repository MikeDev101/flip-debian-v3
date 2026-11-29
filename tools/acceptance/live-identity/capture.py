#!/usr/bin/env python3
"""Before/after identity of the live phone around a guarded packet run: nothing private leaves the phone.

usage: tools/acceptance/live-identity/capture.py capture FILE      (read-only on the phone; writes FILE on the host)
       tools/acceptance/live-identity/capture.py compare BEFORE AFTER  (exit 0 only if every compared field is equal)
       tools/acceptance/live-identity/capture.py backup LABEL     (on the phone: an online SQLite backup of the message
           store to /var/lib/flip/.backup-LABEL.sqlite, root 0600, never overwriting; checked: integrity_check ok and
           every table's row count equal to the live store's at the copy; prints the copy's sha256)

Captured (all read-only; the store is opened ?mode=ro):
- tables: for each of the 16 message-store tables, the row count and the sha256 of every field of every row in a
  deterministic order (the same shape as the e28c run's live-store-*.json);
- call_idle: the running radio's own call snapshot says idle (the journeys' rule, sms_power_cut.CALLS);
- sending_receiving: rows whose status is still "Sending ..." or "Receiving ..." (an outgoing send or an incoming
  multipart in progress), and MMS rows in a transfer state;
- identity: boot id; the GUI's PID, start time and executable sha256; the radio backend (comm flip-rild: the stock RIL
  with our adapter preloaded) PID, start time and executable sha256; the ringer mode; processes named
  flip-spool-test; /var/tmp/flip-run.* stages.
compare requires every field equal, ringer Silent, call idle, nothing sending or receiving, no flip-spool-test and no
flip-run stage in AFTER.
"""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FLIP = ROOT / "tools/flip"
STORE = "/var/lib/flip/messages.sqlite"
TABLES = ("message_conversations", "message_draft_deletions", "message_draft_heads", "message_drafts",
          "message_file_cleanup", "message_notification_dismissed", "message_notification_outbox",
          "message_own_addresses", "message_read_state", "messages", "mms", "mms_part_roles", "mms_parts", "outbound",
          "parts", "raw_pdus")


def journey_calls():
    """The journeys' call-idle rule (one copy: sms_power_cut.CALLS), loaded without running the journey."""
    path = ROOT / "tools/acceptance/phone-journey/journeys/sms_power_cut.py"
    source = path.read_text()
    start = source.index("CALLS = r'''") + len("CALLS = r'''")
    return source[start:source.index("'''", start)]


PHONE = journey_calls() + r'''
import glob, hashlib, json, sqlite3, sys
STORE, TABLES = sys.argv[1], sys.argv[2].split(",")
def sha(path):
    try:
        return hashlib.sha256(open(path, "rb").read()).hexdigest()
    except OSError as error:
        return "unreadable: %s" % error.strerror
def process(name):
    found = []
    for comm in glob.glob("/proc/[0-9]*/comm"):
        try:
            if open(comm).read().strip() == name:
                pid = comm.split("/")[2]
                found.append(dict(pid=int(pid), start=int(open("/proc/%s/stat" % pid).read().rsplit(")", 1)[1].split()[19]),
                                  exe_sha256=sha("/proc/%s/exe" % pid)))
        except (OSError, ValueError, IndexError):
            pass
    return sorted(found, key=lambda p: p["pid"])
db = sqlite3.connect("file:%s?mode=ro" % STORE, uri=True)
def encode(value):
    return "bytes:" + bytes(value).hex() if isinstance(value, (bytes, bytearray, memoryview)) else value
tables = {}
for table in TABLES:
    columns = [row[1] for row in db.execute("PRAGMA table_info(%s)" % table)]
    if not columns:
        tables[table] = dict(missing=True)
        continue
    order = ", ".join('"%s"' % c for c in columns)
    rows = [[encode(v) for v in row] for row in db.execute('SELECT %s FROM "%s" ORDER BY %s' % (order, table, order))]
    tables[table] = dict(count=len(rows), sha256=hashlib.sha256(json.dumps(rows).encode()).hexdigest())
busy = db.execute("SELECT count(*) FROM messages WHERE status LIKE 'Sending %' OR status='Sending' OR status LIKE 'Receiving%'").fetchone()[0]
try:
    busy += db.execute("SELECT count(*) FROM mms WHERE state IN ('sending','retrieving','downloading')").fetchone()[0]
except sqlite3.Error:
    pass
try:
    ringer = open("/etc/flip/ringer_mode").read().strip()
except OSError:
    ringer = None
print(json.dumps(dict(root="main", tables=tables, call_idle=calls_busy() is None, call_reason=calls_busy(),
                      sending_receiving=busy, boot_id=open("/proc/sys/kernel/random/boot_id").read().strip(),
                      gui=process("flip-ui"), radio=process("flip-rild"), ringer_mode=ringer,
                      test_adapters=process("flip-spool-test"), stages=sorted(glob.glob("/var/tmp/flip-run.*"))),
                 sort_keys=True))
'''


def capture(output):
    done = subprocess.run([str(FLIP), "ssh", "python3 - %s %s" % (STORE, ",".join(TABLES))], input=PHONE,
                          capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        sys.exit("capture failed: " + done.stderr.strip()[-500:])
    data = json.loads(done.stdout.strip().splitlines()[-1])
    Path(output).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    print("captured: boot %s, gui %s, radio %s, %d tables, call_idle=%s, sending_receiving=%s, ringer=%s, "
          "test adapters %d, stages %d" % (data["boot_id"][:8], [p["pid"] for p in data["gui"]],
                                           [p["pid"] for p in data["radio"]], len(data["tables"]), data["call_idle"],
                                           data["sending_receiving"], data["ringer_mode"], len(data["test_adapters"]),
                                           len(data["stages"])))
    return 0


BACKUP = r'''import hashlib, os, re, sqlite3, sys
store, label = sys.argv[1], sys.argv[2]
if not re.fullmatch(r"[0-9A-Za-z._-]{1,64}", label):
    sys.exit("invalid label")
target = os.path.join(os.path.dirname(store), ".backup-%s.sqlite" % label)
descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
os.close(descriptor)
source = sqlite3.connect("file:%s?mode=ro" % store, uri=True)
copy = sqlite3.connect(target)
source.backup(copy)
tables = [r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
live = {t: source.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0] for t in tables}
saved = {t: copy.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0] for t in tables}
check = copy.execute("PRAGMA integrity_check").fetchone()[0]
copy.close(); source.close()
fd = os.open(target, os.O_RDONLY); os.fsync(fd); os.close(fd)
fd = os.open(os.path.dirname(store), os.O_RDONLY); os.fsync(fd); os.close(fd)
if check != "ok" or live != saved:
    sys.exit("backup NOT verified: integrity %s, counts equal %s" % (check, live == saved))
print("backup %s ok: %d tables, %d rows, sha256 %s" % (target, len(tables), sum(saved.values()),
      hashlib.sha256(open(target, "rb").read()).hexdigest()))
'''


def backup(label):
    done = subprocess.run([str(FLIP), "ssh", "python3 - %s %s" % (STORE, label)], input=BACKUP, capture_output=True,
                          text=True, timeout=300)
    print((done.stdout + done.stderr).strip()[-600:])
    return done.returncode


SILENT = ("silent", "0")    # the ringer file's Silent value(s), as the GUI writes it


def compare(before_path, after_path):
    before, after = (json.loads(Path(p).read_text()) for p in (before_path, after_path))
    problems = [f"{key} changed" for key in ("tables", "boot_id", "gui", "radio", "ringer_mode")
                if before.get(key) != after.get(key)]
    for name, data in (("before", before), ("after", after)):
        if not data.get("call_idle"):
            problems.append(f"{name}: a call or an unreadable call snapshot ({data.get('call_reason')})")
        if data.get("sending_receiving"):
            problems.append(f"{name}: {data['sending_receiving']} rows sending or receiving")
        if len(data.get("gui", [])) != 1 or len(data.get("radio", [])) != 1:
            problems.append(f"{name}: not exactly one GUI and one radio backend")
        if str(data.get("ringer_mode")).lower() not in SILENT:
            problems.append(f"{name}: ringer is {data.get('ringer_mode')!r}, not Silent")
    if after.get("test_adapters"):
        problems.append("a flip-spool-test process is left")
    if after.get("stages"):
        problems.append("a /var/tmp/flip-run.* stage is left")
    for problem in problems:
        print("DIFFERENT: " + problem)
    print("IDENTICAL" if not problems else f"{len(problems)} problem(s)")
    return 0 if not problems else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["capture"] and len(sys.argv) == 3:
        sys.exit(capture(sys.argv[2]))
    if sys.argv[1:2] == ["backup"] and len(sys.argv) == 3:
        sys.exit(backup(sys.argv[2]))
    if sys.argv[1:2] == ["compare"] and len(sys.argv) == 4:
        sys.exit(compare(sys.argv[2], sys.argv[3]))
    sys.exit(__doc__)
