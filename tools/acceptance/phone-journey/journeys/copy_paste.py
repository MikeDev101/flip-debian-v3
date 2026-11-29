"""Copy and Paste in text fields on the phone, in New message, never sent (OK is never pressed in the
composer). A fictional number typed in To, Options › Copy: "Copied". Down to the empty message: its Options end with
Paste, not Copy; Paste puts the number in the message (the saved draft's text is that number, compared on the phone).
The message emptied and "Test" typed, copied; Up to To, emptied, Options › Paste: "No number to paste" and To stays
empty. Everything erased: no draft is left. Like `draft`, it starts only from no new-message draft (or its own)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j
from journeys import draft

NUMBER, WORD = draft.NUMBER, draft.WORD


def option(phone, name):
    """The left key's Options, then NAME chosen."""
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", name)
    phone.focus_option(name)
    phone.keys(f"{j.OK}:300")


def erase_all(phone, count):
    phone.keys(",".join([f"{j.RIGHT_SOFT}:300"] * count))


def body_is(phone, text):
    """Whether the saved new-message draft's text is TEXT (compared on the phone; nothing of the draft is printed)."""
    return phone.ssh(f"flip-message draft-ui new 2>/dev/null | awk -F'\\t' '$1 == \"new\" && $3 == \"{text}\" {{print \"same\"}}'; true").strip() == "same"


def run(phone):
    if draft.drafted(phone) and not draft.own_draft(phone):
        raise j.JourneyError("a new-message draft is saved already, not this journey's: left as it is (it starts from none)")
    draft.new_message(phone)
    phone.expect("To", "Message", absent=(NUMBER,))
    phone.keys(",".join(f"{j.digit(c)}:300" for c in NUMBER))
    phone.expect("New message", NUMBER, "Options")              # a field with text: the left key is Options
    option(phone, "Copy")
    phone.expect_brief("Copied", 3)
    phone.steps.append("To's number copied")

    phone.keys(f"{j.DOWN}:600")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Image", "Paste", absent=("Copy",))  # the composer's own entries, then the field's
    phone.publish("options", "New message › Options: the composer's entries, then Paste")
    phone.focus_option("Paste")
    phone.keys(f"{j.OK}:1200")
    phone.expect("New message", NUMBER)
    phone.publish("pasted", "The copied number pasted into the message")
    phone.keys(f"{j.BACK}:2000")                                  # leaving keeps the draft: its text is read on the phone
    phone.expect("Messages", "Options", absent=("New message",))
    if not body_is(phone, NUMBER):
        raise j.JourneyError("the draft's message is not the pasted number")
    phone.steps.append("the draft's message is the pasted number")

    draft.new_message(phone)
    phone.expect(NUMBER)
    phone.keys(f"{j.DOWN}:600")
    erase_all(phone, len(NUMBER))
    phone.keys(WORD + f",{j.RIGHT}:400")
    phone.expect("Test")
    option(phone, "Copy")
    phone.expect_brief("Copied", 3)
    phone.keys(f"{j.UP}:600")
    erase_all(phone, len(NUMBER))
    phone.expect("To", "Test", absent=(NUMBER,))
    option(phone, "Paste")
    phone.expect_brief("No number to paste", 3)                  # a number field takes no letters
    phone.expect("To", "Test", absent=(NUMBER,))
    phone.steps.append("a word pasted into To: refused, To empty")

    phone.keys(f"{j.DOWN}:600")
    erase_all(phone, 4)
    phone.keys(f"{j.BACK}:2000")
    phone.expect("Messages", "Options", absent=("New message",))
    time.sleep(1)
    if draft.drafted(phone):
        raise j.JourneyError("the emptied draft is still in the store")
    phone.steps.append("everything erased: no draft")
    phone.home()
