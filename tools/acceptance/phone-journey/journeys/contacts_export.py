"""Contacts' Export on the phone ("vCard export on the handset"): Contacts > Options > Export says
"Contacts exported" and writes exactly one new file, Phone storage's Contacts-<date>.vcf, holding as many cards as the
contacts store holds (flip-contacts count; the cards are counted on the phone, none is read out). The file holds the
person's contacts, so it is deleted again at once through Files (found by typing its name, Options > Delete, named in
the question), and Phone storage is as it was. Nothing is published."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

MEDIA = "/var/lib/flip/media"
T9_CONTACTS = "26682287"                                         # c o n t a c t s on the keypad


def exports(phone):
    return [n for n in phone.ssh(f"ls -1 {MEDIA} 2>/dev/null; true").split() if n.startswith("Contacts-") and n.endswith(".vcf")]


def run(phone):
    before = exports(phone)
    count = int(phone.ssh("flip-contacts count").strip() or -1)
    if count < 1:
        raise j.JourneyError("the phone holds no contacts: nothing to export (make one first, as the contacts journey does)")
    phone.open_app("Contacts")
    phone.expect("Contacts", "Options")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "New", "Import", "Export")
    phone.focus_option("Export")
    phone.watch_start(10)
    phone.keys(f"{j.OK}:300")
    if not phone.watch_find("Contacts exported"):
        raise j.JourneyError("no \"Contacts exported\" after Export")
    made = []
    try:
        deadline = time.monotonic() + 10
        while not made and time.monotonic() < deadline:
            made = [n for n in exports(phone) if n not in before]
            time.sleep(0.5)
        if len(made) != 1:
            raise j.JourneyError(f"Export made {len(made)} new files in Phone storage, not one")
        cards = int(phone.ssh(f"grep -c '^BEGIN:VCARD' {MEDIA}/{made[0]}").strip() or -1)
        if cards != count:
            raise j.JourneyError(f"the export holds {cards} cards; the store holds {count} contacts")
        phone.steps.append(f"\"Contacts exported\": one new file in Phone storage with all {count} contacts (counted, not read)")
    finally:
        for name in made:
            phone.open_app("Files")
            phone.expect("Files", "Phone storage")
            phone.keys(f"{j.OK}:1500")
            phone.keys(",".join(f"{j.digit(c)}:300" for c in T9_CONTACTS[:-1]) + f",{j.digit(T9_CONTACTS[-1])}:1200")
            phone.expect("Search", "Open", absent=("No matches",))   # one match (the store has one export), focused: OCR cannot read the highlight
            phone.keys(f"{j.LEFT_SOFT}:1200")
            phone.expect("Options", "Delete")
            phone.focus_option("Delete")
            phone.keys(f"{j.OK}:1500")
            phone.expect("Delete file?", "Cancel")
            phone.keys(f"{j.LEFT_SOFT}:300")                         # Delete: no toast on success (Files' rule)
            deadline = time.monotonic() + 6
            while name in exports(phone) and time.monotonic() < deadline:
                time.sleep(0.5)
        if exports(phone) != before:
            raise j.JourneyError("the export file is still in Phone storage")
    phone.steps.append("the export deleted through Files: Phone storage as it was")
    phone.home()
