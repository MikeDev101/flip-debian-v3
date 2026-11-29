"""An abrupt kernel reset while Contacts saves (crash coverage: reset modes for
contacts writes). Twice a new contact "Test" (a fictional number) is saved in Contacts and the phone is reset by the
kernel (sysrq b: no sync, no orderly shutdown) at a coarse moment of the save (contacts.c fc_save: a temporary
contacts.XXXXXX written and synced, renamed over contacts, the folder synced):
  temp     the temporary file has appeared
  renamed  the contacts file has been replaced (its inode changed)
After each restart the book must hold either what it held before or that plus the new contact, never a damaged file:
flip-contacts reads it, every contact that was there before is there unchanged (their lines compared), and nothing
else; a temporary file the reset left is swept by the next save (a minute later: contacts.c sweep_stale). Safety, from sms_power_cut: the book is backed up on the phone first (root only,
synced), a run does not start while an earlier backup is there, the phone must be on no call (checked again by the
trigger just before the reset), the trigger has its own lifetime and is killed and confirmed gone. At the end the
test contact, if kept, is deleted through Contacts and the backup removed when every check passed. Silent; two
restarts."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import secrets
import subprocess
import time

import journey as j
from journeys import contacts
from journeys import sms_power_cut as cut

BOOK = "/var/lib/flip/contacts"
BACKUPS = "/var/lib/flip/.contacts-power-cut-backup"           # + "-RUN"
MODES = ("temp", "renamed")
TRIGGER = cut.CALLS + r'''import os, sys, time
mode, place, life = sys.argv[1], sys.argv[2], float(sys.argv[3])
folder, book = "/var/lib/flip", "/var/lib/flip/contacts"
inode = os.stat(book).st_ino if os.path.exists(book) else None
def temporaries():
    return {n for n in os.listdir(folder) if n.startswith("contacts.") and len(n) == len("contacts.") + 6}
old = temporaries()                          # an earlier cut-short save's leftover is not this save's moment
open(place + "/ready", "x").close()
def temporary():
    return bool(temporaries() - old)
end = time.monotonic() + life
while time.monotonic() < end:
    if mode == "temp" and temporary():
        break
    if mode == "renamed":
        try:
            if os.stat(book).st_ino != inode:
                break
        except OSError:
            pass
    time.sleep(0.0005)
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
BACKUP = r'''import glob, os, sys
book, backup, prefix = sys.argv[1], sys.argv[2], sys.argv[3]
if glob.glob(prefix + "-*"):
    print("UNRESOLVED"); sys.exit(0)
with open(book, "rb") as source:
    data = source.read()
fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
with os.fdopen(fd, "wb") as out:
    out.write(data); out.flush(); os.fsync(out.fileno())
folder = os.open(os.path.dirname(backup), os.O_DIRECTORY | os.O_RDONLY)
os.fsync(folder); os.close(folder)
print("MADE")
'''


def book(phone):
    """The book's contacts as flip-contacts lists them (one line each), or None when it cannot be read."""
    done = phone.ssh("flip-contacts list 2>/dev/null; echo \"rc=$?\"")
    lines = done.splitlines()
    if not lines or lines[-1] != "rc=0":
        return None
    return sorted(lines[:-1])


def is_test(line):
    fields = line.split("\t")
    return len(fields) >= 3 and fields[1].lstrip("*") == "Test" and [f[2:] for f in fields[2:]] == [contacts.NUMBER]


def save_test_contact(phone):
    phone.home()
    phone.keys(f"{contacts.CONTACTS_KEY}:2000,{j.LEFT_SOFT}:1200")
    phone.expect("Options", "New", "Import", "Export")
    phone.keys(f"{j.OK}:2000")
    phone.expect("New contact", "Name", "Number", "Save")
    phone.keys(contacts.NAME + f",{j.DOWN}:800," + contacts.digits(contacts.NUMBER))
    phone.expect("New contact", "Test", contacts.NUMBER)
    phone.keys(f"{j.OK}:100")                                       # Save: the write the trigger waits for


def one_cut(phone, mode, run, before):
    cut.reset_during(phone, f"{cut.WATCHERS}-{run}-contacts-{mode}", mode, TRIGGER, lambda: save_test_contact(phone), 120)
    after = book(phone)
    if after is None:
        raise j.JourneyError(f"{mode}: the contacts book cannot be read after the reset")
    kept = [line for line in after if not is_test(line)]
    tests = [line for line in after if is_test(line)]
    if kept != before or len(tests) > 1:
        raise j.JourneyError(f"{mode}: the book is neither what it was nor that plus the new contact "
                             f"({len(kept)} of {len(before)} kept unchanged, {len(tests)} test contacts)")
    left = leftovers(phone)
    phone.steps.append(f"{mode}: reset during the save; after the restart the book is "
                       f"{'the old one plus the new contact' if tests else 'the old one'}, readable, every earlier "
                       "contact unchanged" + (f"; {left} temporary file left (the next save sweeps it)" if left else ""))
    return bool(tests)


def leftovers(phone):
    return int(phone.ssh("ls -A /var/lib/flip | grep -cE '^contacts[.][A-Za-z0-9]{6}$'; true").strip() or 0)


def swept(phone, since):
    """A save cut short leaves its temporary file; the next save sweeps one over a minute old (contacts.c
    sweep_stale). When one is left: a minute after SINCE, the test contact saved and deleted through Contacts (two
    saves), and none may be left."""
    if not leftovers(phone):
        return
    time.sleep(max(0, since + 65 - time.monotonic()))
    save_test_contact(phone)
    phone.expect("Contact saved", "Test", timeout=8)
    delete_test(phone)
    if leftovers(phone):
        raise j.JourneyError("the next saves did not sweep the temporary file a cut-short save left")
    phone.steps.append("the next saves swept the temporary file the reset left")


def delete_test(phone):
    """The test contact, if the book kept it, deleted through Contacts (search, Options > Delete)."""
    if not any(is_test(line) for line in book(phone) or []):
        return
    phone.home()
    phone.keys(f"{contacts.CONTACTS_KEY}:2000," + contacts.NAME)
    phone.expect("Contacts", "Test", "Open")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Contact", "Test")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Share", "Edit")
    phone.focus_option("Delete", limit=15)
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete contact?", "Test")
    phone.keys(f"{j.LEFT_SOFT}:1500")


def run(phone):
    if phone.ssh("cat /run/flip-root").strip() != "main":
        raise j.JourneyError("the phone is not on its main root")
    before = book(phone)
    if before is None:
        raise j.JourneyError("the contacts book cannot be read before the test")
    if any(is_test(line) for line in before) or any("\tTest\t" in line or "\t*Test\t" in line for line in before):
        raise j.JourneyError("a contact named Test exists already: left alone")
    cut.ensure_idle(phone)
    run = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    backup = f"{BACKUPS}-{run}"
    made = phone.ssh(f"python3 - {BOOK} {backup} {BACKUPS}", stdin=BACKUP).strip()
    if made == "UNRESOLVED":
        raise j.JourneyError(f"a backup of the contacts from an earlier run is on the phone ({BACKUPS}-*): resolve it first")
    if made != "MADE":
        raise j.JourneyError("the contacts book's backup could not be made; nothing started")
    phone.steps.append("the contacts book is backed up on the phone first, into a new file of this run")
    try:
        for mode in MODES:
            if one_cut(phone, mode, run, before):
                delete_test(phone)                                  # each round starts from the book as it was
            if book(phone) != before:
                raise j.JourneyError(f"{mode}: after the test contact's Delete the book is not what it was")
            reset_at = time.monotonic()
        swept(phone, reset_at)
        if book(phone) != before:
            raise j.JourneyError("after the sweep's saves the book is not what it was")
        phone.steps.append("the test contact deleted through Contacts after each round; the book as it was")
    except BaseException as problem:
        kept = f"the contacts' backup is kept at {backup} (no later run starts until it is resolved)"
        if isinstance(problem, (j.JourneyError, subprocess.SubprocessError)):
            raise j.JourneyError(f"{problem}; {kept}") from problem
        raise
    phone.ssh(f"rm -- {backup}")
    phone.steps.append("every check passed: the run's backup is removed")
    phone.home()
