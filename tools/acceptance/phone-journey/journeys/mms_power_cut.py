"""An abrupt kernel reset while a picture message is retrieved, and the next boot finishing it.
Three times the far end sends a picture (voice.py send-picture) and the phone, which
retrieves it by itself (stock's automatic retrieval), is reset by the kernel at one of these coarse moments (sysrq b:
no sync, no orderly shutdown; not removal of electrical power):
  retrieve  a flip-mms download is running (the bearer coming up, the fetch)
  files     a new folder of parts appears under /var/lib/flip/mms (the retrieval is writing them)
  store     the message store's rollback journal exists after that (its rows are being committed)
After each restart the next boot must finish it: flip-stock-radio runs flip-sms-event, which resumes the retrieval
the reset cut short (flip-mms --wait-service). Checked: the store passes SQLite's integrity check; exactly one new
incoming picture message, retrieved, with its image; nothing pending; every message there before the test unchanged.
It uses sms_power_cut's safety machinery, unchanged: the store backed up first under its admission lock, no run while
an earlier backup is unresolved, the phone on no call (checked again by the trigger just before the reset), a trigger
with its own lifetime that is killed and confirmed gone. At the end the far end's conversation is deleted through
Messages and the backup removed only when every check passed. Restarts the phone three times; silent."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import secrets
import subprocess
import time

import journey as j
from journeys import mms_heads_up, ringer
from journeys import sms_power_cut as cut

MODES = ("retrieve", "files", "store")
MEDIA = "/var/lib/flip/mms"
TRIGGER = cut.CALLS + r'''import os, sys, time
mode, place, life = sys.argv[1], sys.argv[2], float(sys.argv[3])
media, journal = "/var/lib/flip/mms", "/var/lib/flip/messages.sqlite-journal"
old = set(os.listdir(media)) if os.path.isdir(media) else set()
open(place + "/ready", "x").close()
def downloading():
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    argv = f.read().split(b"\0")
            except OSError:
                continue
            if any(a.endswith(b"flip-mms") for a in argv) and b"download" in argv:
                return True
    return False
def new_folder():
    return os.path.isdir(media) and any(name not in old for name in os.listdir(media))
end = time.monotonic() + life
seen = False
while time.monotonic() < end:
    if mode == "retrieve" and downloading():
        break
    if mode == "files" and new_folder():
        break
    if mode == "store":
        seen = seen or new_folder()
        if seen and os.path.exists(journal):
            break
    time.sleep(0.001 if mode != "retrieve" else 0.05)
else:
    sys.exit(0)
busy = calls_busy()
if busy:
    with open(place + "/aborted", "x") as marker:
        marker.write(busy + "\n")
    sys.exit(0)
with open("/proc/sysrq-trigger", "w") as trigger:
    trigger.write("b")
'''


def pictures(phone, ids):
    """For each message id in IDS: (direction, kind, image parts) from the store."""
    out = {}
    for mid in ids:
        rows = cut.rows(phone, "SELECT direction, kind FROM messages WHERE id=?", mid)
        parts = cut.query(phone, "SELECT count(*) FROM mms_parts WHERE message=? AND content_type LIKE 'image/%'", mid)
        out[mid] = (rows[0][0], rows[0][1], int(parts or 0)) if rows else None
    return out


def one_cut(phone, mode, run, before_ids, before):
    def send():
        sent = j.far_end("send-picture").stdout.strip()
        if sent != "sent":
            raise j.JourneyError(f"{mode}: the far end could not send the picture ({sent[:60]})")
    cut.reset_during(phone, f"{cut.WATCHERS}-{run}-mms-{mode}", mode, TRIGGER, send)
    deadline = time.monotonic() + 480                               # the radio, the network (3 min wait at most), the fetch
    while True:
        new = [r[0] for r in cut.rows(phone, "SELECT id FROM messages WHERE kind='mms' AND direction='incoming'")
               if r[0] not in before_ids]
        state = pictures(phone, new)
        if len(new) == 1 and state[new[0]][2] >= 1:
            break
        if time.monotonic() > deadline:
            raise j.JourneyError(f"{mode}: 8 minutes after the restart the picture is not retrieved "
                                 f"({len(new)} new picture messages, {[s[2] for s in state.values()]} images)")
        time.sleep(10)
    time.sleep(15)                                                  # a late second copy or retrieval would show by now
    new = [r[0] for r in cut.rows(phone, "SELECT id FROM messages WHERE kind='mms' AND direction='incoming'")
           if r[0] not in before_ids]
    if cut.query(phone, "PRAGMA integrity_check") != "ok":
        raise j.JourneyError(f"{mode}: the message store fails SQLite's integrity check after the reset")
    if len(new) != 1:
        raise j.JourneyError(f"{mode}: {len(new)} new picture messages, not one")
    if cut.query(phone, "SELECT count(*) FROM mms_auto_pending") != "0":
        raise j.JourneyError(f"{mode}: a retrieval is still pending after it finished")
    changed = cut.altered(before, cut.fingerprints(phone))
    if changed:
        raise j.JourneyError(f"{mode}: {changed} messages that were in the store before the test are gone or changed")
    phone.steps.append(f"{mode}: the next boot finished the retrieval: one picture message with its image; the store "
                       "passes its integrity check; nothing pending; every older message unchanged")
    return new[0]


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    if phone.ssh("cat /run/flip-root").strip() != "main":
        raise j.JourneyError("the phone is not on its main root")
    if phone.ssh("cat /etc/flip/mms_auto_retrieve 2>/dev/null || echo 1").strip() == "0":
        raise j.JourneyError("Auto-retrieve is off on the phone: this journey needs the automatic retrieval")
    far = mms_heads_up.digits(mms_heads_up.NUMBER_FILE.read_text())[-10:]
    rows = phone.conversations()
    if any(far in mms_heads_up.digits(field) for row in rows for field in row):
        raise j.JourneyError("the phone holds a conversation with the far end already: left alone")
    if cut.query(phone, "PRAGMA integrity_check") != "ok":
        raise j.JourneyError("the message store fails its integrity check before the test")
    cut.ensure_idle(phone)
    run = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    backup = f"{cut.BACKUPS}-{run}.sqlite"
    made = phone.ssh(f"python3 - {cut.STORE} {backup} {cut.ADMISSION}", stdin=cut.BACKUP).split()
    if made != ["MADE", "ok"]:
        raise j.JourneyError(f"the message store's backup could not be made ({' '.join(made)[:40]}); nothing started")
    phone.steps.append("the message store is backed up on the phone first, into a new file of this run")
    others, calls = [row[0] for row in rows], phone.call_log()
    try:
        with phone.silent():
            before = cut.fingerprints(phone)
            for mode in MODES:
                before_ids = {r[0] for r in cut.rows(phone, "SELECT id FROM messages")}
                one_cut(phone, mode, run, before_ids, before)
                before = cut.fingerprints(phone)                    # the next round's "older" includes this picture
        ringer.leftovers(phone, others, calls)
        phone.steps.append("the far end's conversation deleted through Messages; the others as before")
        if cut.query(phone, "PRAGMA integrity_check") != "ok":
            raise j.JourneyError("the message store fails its integrity check after the conversation was deleted")
    except BaseException as problem:
        kept = f"the store's backup is kept at {backup} (no later run starts until it is resolved)"
        if isinstance(problem, (j.JourneyError, subprocess.SubprocessError)):
            raise j.JourneyError(f"{problem}; {kept}") from problem
        raise
    phone.ssh(f"rm -- {backup}")
    phone.steps.append("every check passed: the run's backup is removed")
    phone.home()
