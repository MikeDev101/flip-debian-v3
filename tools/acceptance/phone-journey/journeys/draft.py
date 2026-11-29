"""A message draft on the phone, never sent: a number and a text typed in New message, Back keeps them, New message
shows them again, Erase empties both and the draft is gone. On the way, the counter under the message (stock's rule):
nothing for "Test", "10" once 146 spaces make it 150 characters, nothing again once they are erased. OK is never
pressed in the composer (it sends)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

MESSAGES_KEY = 30
NUMBER = "5550100"                                                 # fictional
WORD = ",".join(f"{j.digit(c)}:400" for c in "8378")              # T9: "Test"


def drafted(phone):
    """Whether the store holds a new-message draft with anything in it (flip-message draft-ui new, as the interface
    reads it; an absent row and a row of empty fields are both no draft). The content is never printed."""
    rows = phone.ssh("flip-message draft-ui new 2>/dev/null; true").splitlines()
    return any(field for row in rows for field in row.split("\t")[1:])


def new_message(phone):
    phone.home()
    phone.keys(f"{MESSAGES_KEY}:2500,{j.LEFT_SOFT}:1200")
    phone.expect("Options", "New")
    phone.expect_focus("New")
    phone.keys(f"{j.OK}:2500")
    # a saved draft is offered first (since 2026-11-18); run() lets only this journey's own reach here
    if j.shows(j.read(phone.screen()), "Open saved draft?"):
        phone.keys(f"{j.LEFT_SOFT}:2500")                         # Open
    phone.expect("New message", "Send")


def erase(phone):
    """Empty both fields with Erase (the right key), To first: the draft goes with them."""
    phone.keys(",".join([f"{j.RIGHT_SOFT}:300"] * len(NUMBER)) + f",{j.DOWN}:600," + ",".join([f"{j.RIGHT_SOFT}:300"] * 4))
    phone.expect("To", "Message", "Back", absent=(NUMBER, "Test", "Erase"))
    phone.keys(f"{j.BACK}:2000")
    phone.expect("Messages", "Options", absent=("New message",))


SPACES = 146                                                       # "Test" and these: 150 characters, 10 left


NOTE = (0, 262, 240, 290)                                          # under the message field, above the softkeys


def note(phone):
    """The words of the note under the message (the status bar's clock is outside it)."""
    return str(j.read(phone.screen().convert("RGB").crop(NOTE).resize((720, 84)))).strip()


def counter(phone):
    """In the message (after "Test"): 146 spaces, typed on the phone at a finger's pace, make "10" appear under it;
    erased again, it goes. The focus is on To when a saved draft opens, so Down first."""
    phone.keys(f"{j.DOWN}:600")
    phone.expect("Test")
    if any(c.isdigit() for c in note(phone)):
        raise j.JourneyError("the counter shows before the text is near the end of its part")
    phone.burst(j.digit("0"), SPACES, 0.06)
    time.sleep(1.5)
    if "10" not in note(phone).replace(" ", ""):
        raise j.JourneyError(f"at 150 characters the counter under the message does not read 10 ({note(phone)!r})")
    phone.publish("counter", "150 characters: 10 left in the part, as stock's composer shows")
    phone.burst(j.RIGHT_SOFT, SPACES, 0.06)
    time.sleep(1.5)
    if any(c.isdigit() for c in note(phone)):
        raise j.JourneyError("erased back to 4 characters, the counter is still shown")
    phone.expect("New message", "Test")
    phone.steps.append("the counter: 10 at 150 characters, gone again at 4")
    phone.keys(f"{j.UP}:600")                                      # back to To, where erase() starts


def own_draft(phone):
    """Whether the saved new-message draft is one this journey left (its fictional number and its word): compared on the
    phone, nothing of the draft is printed."""
    return phone.ssh(f"flip-message draft-ui new 2>/dev/null | grep -q '{NUMBER}' && "
                     "flip-message draft-ui new | grep -qw Test && echo own; true").strip() == "own"


def run(phone):
    # another draft (the person's, or one another journey left) is not this journey's to open or erase
    if drafted(phone) and not own_draft(phone):
        raise j.JourneyError("a new-message draft is saved already, not this journey's: left as it is (it starts from none)")
    new_message(phone)
    if not j.seen(j.read(phone.screen()), [NUMBER, "Test"]):       # this journey's own draft, left by a run that stopped
        erase(phone)
        phone.steps.append("a draft left by an earlier run of this journey was erased")
        new_message(phone)
    phone.expect("To", "Message", absent=(NUMBER,))                # no draft waiting: what follows is this journey's
    phone.keys(f"{j.BACK}:2000")
    if drafted(phone):
        raise j.JourneyError("the store holds a draft although New message opened empty")
    new_message(phone)
    phone.keys(",".join(f"{j.digit(c)}:300" for c in NUMBER) + f",{j.DOWN}:600," + WORD)
    phone.expect(NUMBER, "Test", "Erase")
    phone.publish("typed", "A number and a word typed (never sent)")
    phone.keys(f"{j.BACK}:2000")
    phone.expect("Messages", "Options", absent=("New message",))
    if not drafted(phone):
        raise j.JourneyError("Back left the composer but no draft was kept")
    phone.steps.append("the draft is kept")

    new_message(phone)
    phone.expect(NUMBER, "Test")                                   # it comes back
    phone.publish("restored", "After Back and New again: the draft is back")
    counter(phone)
    erase(phone)
    if drafted(phone):
        raise j.JourneyError("the emptied draft is still in the store")
    phone.steps.append("the store holds no draft again")
    new_message(phone)
    phone.expect("To", "Message", absent=(NUMBER, "Test"))
