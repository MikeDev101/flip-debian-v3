"""Smart dial on the phone, to its end: a caller saved as a contact from Call history, found in the dialler by the
digits that spell its name, called from its row and answered. The contact is the far-end test line, the one
number a journey may call: it rings the phone unanswered (a missed-call row), the row's "Add to contacts" names
it "Test" (the list names the caller at once), and the call placed from the dialler's row is answered by the far
end, which hangs up. Then the same from Messages: the far end's text, its sender saved from the message's
Options, and the conversation's title is the name at once. In between and afterwards the contact, the calls and
the conversation of this journey are deleted on the phone and the stores are compared with before.
Needs tools/telephony/far-end. The far end's number is never typed, printed or published here (its screens stay
private); the phone is silent for the incoming call."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import subprocess
import time

import journey as j

CONTACTS_KEY = 138
NAME = ",".join(f"{j.digit(c)}:400" for c in "8378")              # T9: "Test"; the same digits find it


def contacts(phone):
    """The names in the phone's contact store (the store's own listing; the numbers are not kept)."""
    return sorted(row.split("\t")[1] for row in phone.ssh("flip-contacts list").splitlines() if "\t" in row)


def remove(phone, people, calls, threads=None, text=None):
    """Delete, on the phone, what this journey made: its contact in Contacts, its calls in Call history, and (TEXT
    given) the far-end line's conversation in Messages. Each store is then compared with what it held before
    (PEOPLE, CALLS, THREADS)."""
    phone.home()
    if contacts(phone) != people:
        phone.keys(f"{CONTACTS_KEY}:2000," + NAME)
        phone.expect("Contacts", "Search", "Test", "Open")
        phone.keys(f"{j.OK}:2000")
        phone.expect("Contact", "Test", "Call")
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Send message", "Edit")
        phone.focus_option("Delete")
        phone.keys(f"{j.OK}:1800")
        phone.expect("Delete contact?", "Test", "Cancel")
        phone.keys(f"{j.LEFT_SOFT}:2000")
        if contacts(phone) != people:
            raise j.JourneyError("after Delete the contacts are not exactly those from before the journey")
    phone.steps.append("the contacts are exactly those from before the journey")
    made = [row for row in phone.call_log() if row not in calls]
    if made:
        if phone.call_log()[len(made):] != calls:
            raise j.JourneyError("the call log is not the older calls under this journey's new rows; nothing deleted")
        phone.call_history_select()
        phone.delete_ticked(1, "Delete calls?", "1 call" if len(made) == 1 else f"{len(made)} calls")
    if phone.call_log() != calls:
        raise j.JourneyError("after Delete the call log is not what it was before the journey")
    phone.steps.append("the call log is what it was before the journey")
    phone.home()
    if text and [row[0] for row in phone.conversations()] != threads:
        phone.messages_select(text)
        phone.delete_ticked(1, "Delete conversations?", "1 conversation")
        if [row[0] for row in phone.conversations()] != threads:
            raise j.JourneyError("after Delete the conversations are not those from before the journey")
        phone.steps.append("the conversations are those from before the journey")
        phone.home()


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    people, calls = contacts(phone), phone.call_log()
    if any("test" in name.lower() for name in people):
        raise j.JourneyError("a contact named like this journey's is already on the phone")
    threads = [row[0] for row in phone.conversations()]
    made = {}                                                      # the far end's text, once it is sent
    for part in (call_from_the_row, named_in_its_conversation):
        problem = None
        try:
            part(phone, people, calls, made)
        except j.JourneyError as error:
            problem = error
        try:                                                       # whatever happened, the phone is left as found
            remove(phone, people, calls, [t for t in threads if t != made.get("thread")], made.get("text"))
        except j.JourneyError as error:
            raise j.JourneyError(f"{problem}; and its data could not be removed: {error}") if problem else error
        if problem:
            raise problem


def named_in_its_conversation(phone, people, calls, made):
    """The far end texts; in the conversation (its title is the sender's number) a message's Options save the
    sender; back in the conversation its title is the name."""
    phone.home()
    made["text"], made["thread"] = phone.far_end_text("named")
    phone.keys(f"{phone.MESSAGES_KEY}:2500")
    phone.expect("Messages", "Options", "Open", made["text"])
    phone.expect_focus(made["text"])                               # the first row: the far-end line's conversation
    phone.keys(f"{j.OK}:2500")
    phone.expect(made["text"], "Options", "Reply", absent=("Test",))
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Reply", "Add to contacts")
    phone.focus_option("Add to contacts")
    phone.keys(f"{j.OK}:2000")
    phone.expect("New contact", "Name", "Number", "Save")
    phone.keys(NAME + f",{j.OK}:1500")
    phone.expect("Test", made["text"], "Options", "Reply")         # the conversation again, under the name
    if contacts(phone) != sorted(people + ["Test"]):
        raise j.JourneyError("saved, but the store is not the old contacts plus 'Test'")
    phone.steps.append("the conversation's title is the contact's name")


def call_from_the_row(phone, people, calls, made):
    with phone.silent():
        phone.missed_call()
    phone.steps.append("the far end's unanswered call is the newest row of the call log")

    # Call history: the caller is not a contact yet; its Options save it under a name typed on the keypad
    phone.home()
    phone.keys(f"{phone.CALL_KEY}:1500,{j.LEFT_SOFT}:2000")
    phone.expect("Call history", "Options", "Open")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Add to contacts", "Details")
    phone.focus_option("Add to contacts")
    phone.keys(f"{j.OK}:2000")
    phone.expect("New contact", "Name", "Number", "Save")
    phone.keys(NAME + f",{j.OK}:1500")
    phone.expect("Call history", "Options", "Open")                # back in the list, whose row now has the name
    phone.expect_focus("Test")
    if contacts(phone) != sorted(people + ["Test"]):
        raise j.JourneyError("saved, but the store is not the old contacts plus 'Test'")
    phone.steps.append("the store holds the old contacts and 'Test'; Call history names the caller")

    # the dialler: the digits that spell the name list it; Down reaches the row; Call on the row calls its number
    phone.home()
    phone.keys(NAME)
    phone.expect("Phone", "8378", "Test", "Call")
    phone.keys(f"{j.DOWN}:600")
    phone.expect_focus("Test")
    far = subprocess.Popen([sys.executable, str(j.VOICE), "answer", "--wait", "60", "--hold", "8"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        time.sleep(4)                                              # the far end is waiting before the phone calls
        phone.keys(f"{phone.CALL_KEY}:2500")
        phone.expect("Call", "Test", "End", timeout=15)            # the call page, under the contact's name
        answered, _ = far.communicate(timeout=120)
    finally:
        if far.poll() is None:
            far.kill()
        phone.home()                                               # End: no call is left up, whatever happened
    try:
        result = json.loads(answered.strip().splitlines()[-1]).get("result")
    except (ValueError, IndexError):
        result = None
    if far.returncode or result != "connected":
        raise j.JourneyError("the far end did not answer a call from the phone")       # its output may name a number
    phone.steps.append("the far end answered the call placed from the dialler's row, then hung up")
    made = [row for row in phone.call_log() if row not in calls]
    if not 1 <= len(made) <= 2 or phone.call_log()[len(made):] != calls:
        raise j.JourneyError("the call log is not the older calls under this journey's one or two new rows")
