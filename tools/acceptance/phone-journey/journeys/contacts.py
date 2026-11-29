"""Contacts on the phone: a contact made on the keypad, found by search, opened, given a second number in Edit,
routed to voicemail and back, deleted with Cancel first. Then a contact card file (a Work number and an e-mail) is
opened in Files and imported: the contact page shows the number as "Work" and the e-mail as a row; it is deleted
again and the file removed. Every step that changes or deletes is taken only on the contact page that shows this
journey's own name and number."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

CONTACTS_KEY = 138
NAME = ",".join(f"{j.digit(c)}:400" for c in "8378")              # T9: "Test"; the same digits search for it
NUMBER, SECOND = "5550100", "5550101"                             # fictional numbers
MENU_FILES = j.digit("5")
CARD_FILE = "/var/lib/flip/media/Journey.vcf"                     # in Phone storage, as a card received or copied there
CARD = "BEGIN:VCARD\\nVERSION:3.0\\nFN:Journey Mail\\nTEL;TYPE=WORK:5550102\\nEMAIL:mail@example.invalid\\nEND:VCARD\\n"
JOURNEY = ",".join(f"{j.digit(c)}:400" for c in "5687639")        # the keypad's digits of "Journey": Files and Contacts search by them


def digits(number):
    return ",".join(f"{j.digit(c)}:300" for c in number)


def count(phone):
    return int(phone.ssh("flip-contacts count").strip())


KEYPAD = {letter: digit for digit, letters in {"2": "abc", "3": "def", "4": "ghi", "5": "jkl", "6": "mno", "7": "pqrs",
                                              "8": "tuv", "9": "wxyz"}.items() for letter in letters}


def only_mine(phone, typed):
    """True when no contact of the phone but this journey's own could be listed for TYPED in the dialler: no other
    number holds the digits, no other name spells them (anywhere in its words, or by its initials). Stricter than
    the dialler's own matching, so a screen it lets through shows only the journey's contact."""
    for row in phone.ssh("flip-contacts list").splitlines():
        fields = row.split("\t")
        if len(fields) < 2 or (fields[1].lstrip("*") == "Test" and [f[2:] for f in fields[2:]] == [NUMBER]):
            continue
        spelled = ["".join(KEYPAD.get(c, c if c.isdigit() else "?") for c in word.lower()) for word in fields[1].lstrip("*").split()]
        numbers = ["".join(c for c in field if c.isdigit()) for field in fields[2:]]
        if any(typed in number for number in numbers) or typed in "".join(spelled) or typed in "".join(w[:1] for w in spelled):
            return False
    return True


def open_mine(phone):
    """From Home to this journey's contact page, through the list's search."""
    phone.home()
    phone.keys(f"{CONTACTS_KEY}:2000," + NAME)
    phone.expect("Contacts", "Search", "Test", "Open")
    phone.publish("search", "Found by its T9 digits")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Contact", "Test", NUMBER, "Mobile", "Call")           # the number with its kind under it


def options(phone, downs, row):
    """The contact's Options: OK is pressed only with the focus on ROW."""
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Send message", "Share", "Edit")
    phone.keys(",".join([f"{j.DOWN}:300"] * downs))
    phone.expect_focus(row)
    phone.keys(f"{j.OK}:1800")


def card_contact(phone):
    """From Home to the imported contact's page, through the list's search."""
    phone.home()
    phone.keys(f"{CONTACTS_KEY}:2000," + JOURNEY)
    phone.expect("Contacts", "Search", "Journey", "Open")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Contact", "Journey", "5550102", "Call")


def delete_card_contact(phone, before):
    """Delete the imported contact on the phone; the store then holds what it held before."""
    card_contact(phone)
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Send message", "Edit")
    phone.focus_option("Delete")
    phone.keys(f"{j.OK}:1800")
    phone.expect("Delete contact?", "Journey", "Cancel")
    phone.keys(f"{j.LEFT_SOFT}:2000")
    if count(phone) != before:
        raise j.JourneyError("after Delete the store does not hold what it held before the import")


def imported_card(phone, before):
    """A card file in Phone storage, opened in Files (found by the keypad search), imported; the contact page."""
    if int(phone.ssh("flip-contacts list | cut -f2 | grep -ci journey; true").strip() or 0):
        raise j.JourneyError("a contact named like the card's is already on the phone")
    phone.ssh(f"[ -d {CARD_FILE.rsplit('/', 1)[0]} ] || install -d -m 700 -o flip-ui -g flip-ui {CARD_FILE.rsplit('/', 1)[0]}")
    phone.ssh(f"printf '{CARD}' > {CARD_FILE}")                             # Phone storage as the apps make it
    try:
        phone.home()
        phone.keys(f"{j.OK}:1500,{MENU_FILES}:600,{j.OK}:1500")
        phone.expect("Files", "Phone storage")
        phone.keys(f"{j.OK}:2000," + JOURNEY)
        phone.expect("Search", "Journey", "Open")
        phone.expect_focus("Journey")
        phone.keys(f"{j.OK}:2500")
        phone.expect("Import contacts", "Import", "Cancel")
        phone.keys(f"{j.OK}:3000")
        if count(phone) != before + 1:
            raise j.JourneyError("Import was pressed and the store does not hold one more contact")
        phone.steps.append("the card file was imported: the store holds one more contact")
        card_contact(phone)
        phone.expect("Journey Mail", "5550102", "Work", "example", "Email")       # the kind under the number; the e-mail row
        phone.publish("imported", "An imported contact: the number's kind and the e-mail")
        phone.keys(f"{j.DOWN}:700")                                # Down reaches the e-mail row; no action is offered on it
        phone.expect_focus("Email")
        phone.expect("Options", "Back", absent=("Call",))
    finally:
        phone.ssh(f"rm -f {CARD_FILE}")
        if count(phone) != before:
            delete_card_contact(phone, before)
    phone.steps.append("the imported contact is deleted, the card file removed, the store as before")
    phone.home()


def run(phone):
    before = count(phone)
    phone.keys(f"{CONTACTS_KEY}:2000,{j.LEFT_SOFT}:1200")
    phone.expect("Options", "New", "Import", "Export")
    phone.keys(f"{j.OK}:2000")
    phone.expect("New contact", "Name", "Number", "Save")
    phone.publish("new", "New contact")
    phone.keys(NAME + f",{j.DOWN}:800," + digits(NUMBER) + f",{j.OK}:400")
    phone.expect("Contact saved", "Test", timeout=5)
    if count(phone) != before + 1:
        raise j.JourneyError("Contact saved, but the store does not hold one more contact")
    phone.steps.append("the store holds one more contact")

    # the dialler finds it (stock's smart dial): by the digits that spell its name, and by digits of its number.
    # A row is focused; nothing is called here (journey smart_dial calls from the row). Published only when no
    # other contact of the phone could be listed beside it.
    phone.home()
    phone.keys(NAME)
    phone.expect("Phone", "8378", "Test", NUMBER, "Call")
    alone = only_mine(phone, "8378")
    if alone:
        phone.publish("dial-matches", "The dialler lists the contact whose name the digits spell")
    phone.keys(f"{j.DOWN}:600")
    phone.expect_focus("Test", NUMBER)
    if alone:
        phone.publish("dial-match-focused", "Down reaches the contact; OK or Call calls it")
    phone.home()
    phone.keys(digits(NUMBER))
    phone.expect("Phone", "Test", "Call")
    phone.home()
    phone.steps.append("the dialler lists the contact for the digits of its name and of its number")

    open_mine(phone)
    options(phone, 2, "Edit")                                              # Edit: a second number
    phone.expect("Edit contact", "Mobile", "Add number", "Save")
    phone.publish("edit", "Edit contact")
    phone.keys(f"{j.DOWN}:500,{j.DOWN}:500," + digits(SECOND) + f",{j.OK}:400")
    phone.expect("Contact", "Test", NUMBER, SECOND, timeout=6)
    phone.publish("two-numbers", "A second number added")

    options(phone, 4, "Route to voicemail")                                              # Route to voicemail, then back
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Unroute to voicemail")
    phone.publish("routed", "Routed to voicemail: the Options offer Unroute")
    phone.keys(",".join([f"{j.DOWN}:300"] * 4))
    phone.expect_focus("Unroute to voicemail")
    phone.keys(f"{j.OK}:1800,{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Route to voicemail", absent=("Unroute to voicemail",))
    phone.keys(f"{j.BACK}:1200")

    open_mine(phone)
    options(phone, 5, "Delete")
    phone.expect("Delete contact?", "Test", "Cancel")
    phone.publish("delete-question", "Delete asks")
    phone.keys(f"{j.RIGHT_SOFT}:1200")                             # Cancel first
    if count(phone) != before + 1:
        raise j.JourneyError("Cancel deleted the contact")
    phone.steps.append("Cancel kept the contact")
    phone.expect("Contact", "Test", NUMBER)
    options(phone, 5, "Delete")
    phone.expect("Delete contact?", "Test", "Cancel")
    phone.keys(f"{j.LEFT_SOFT}:300")
    phone.expect("Contact deleted", timeout=5)
    if count(phone) != before:
        raise j.JourneyError("the store does not hold what it held before the journey")
    phone.steps.append("the store holds as many contacts as before")
    phone.home()
    phone.keys(f"{CONTACTS_KEY}:2000," + NAME)
    phone.expect("Contacts", "Search", absent=("Test",))

    imported_card(phone, before)
