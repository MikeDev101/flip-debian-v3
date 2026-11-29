"""The Note editor on the phone takes the page (until 2026-11-21 its field kept a small height and left half the page
empty). Runs whatever notes the phone holds: it writes one note of its own ("Test"), measures the editor's field on
the phone's screen (its frame reaches down to the softkeys), saves it, opens it again in the editor and measures
again, and deletes only that note with the single Delete, after reading "Test" on the question. The Note folder is
then compared with what it held before."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

NOTES = "/var/lib/flip/media/Note"
WORD = ",".join(f"{j.digit(c)}:400" for c in "8378")             # T9: "Test"
SOFTKEYS_TOP = 290                                               # the softkey bar starts here (240x320 screen)


def field_bottom(phone):
    """The lowest row of the editor field's frame: the last row, above the softkeys, where the accent-coloured
    border crosses the middle column."""
    im = phone.screen().convert("RGB")
    rows = [y for y in range(60, SOFTKEYS_TOP) if (lambda p: p[2] > 180 and p[2] - p[0] > 60)(im.getpixel((120, y)))]
    if not rows:
        raise j.JourneyError("the editor's field frame was not found on the screen")
    return rows[-1]


def run(phone):
    before = phone.files(NOTES)
    phone.open_app("Note")
    phone.expect("Note List", "Back")
    phone.keys(f"{j.LEFT_SOFT}:1200" if before else "")           # with notes, New is in Options; empty: the centre key
    if before:
        phone.expect("Options", "New")
        phone.focus_option("New")
    phone.keys(f"{j.OK}:1800")
    phone.expect("New Note", "Save")
    bottom = field_bottom(phone)
    if bottom < SOFTKEYS_TOP - 20:
        raise j.JourneyError(f"the New Note field ends at row {bottom}, not near the softkeys ({SOFTKEYS_TOP})")
    phone.steps.append(f"New Note: the field's frame reaches row {bottom} of 320 (softkeys from {SOFTKEYS_TOP})")
    phone.publish("new", "New Note: the field takes the page")
    phone.keys(WORD + f",{j.RIGHT}:400,522:1500")                # the word ended (Right), * opens Symbols
    phone.expect("Symbols")
    phone.keys(",".join([f"{j.RIGHT}:250"] * 3) + f",{j.OK}:1200")  # the fourth: @
    phone.expect("New Note", "Test@")
    phone.steps.append("Symbols from a text field: @ typed after the word")
    phone.keys(f"{j.OK}:400")
    phone.expect("Saved", "Note List", "Test", timeout=5)
    mine = sorted(set(phone.files(NOTES)) - set(before))
    if len(mine) != 1:
        raise j.JourneyError("saving did not add exactly one note file")
    if phone.ssh(f"cat {NOTES}/{mine[0]}").strip() != "Test@":
        raise j.JourneyError("the saved note is not Test@")
    phone.expect_focus("Test")                                   # newest first: this journey's note
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Edit")
    phone.focus_option("Edit")
    phone.keys(f"{j.OK}:1800")
    phone.expect("Edit", "Test", "Save")
    bottom = field_bottom(phone)
    if bottom < SOFTKEYS_TOP - 20:
        raise j.JourneyError(f"the Edit field ends at row {bottom}, not near the softkeys")
    phone.steps.append(f"Edit: the field's frame reaches row {bottom}")
    phone.keys(f"{j.BACK}:1500")                                 # nothing changed: nothing to save
    phone.expect("Test")
    if j.shows(j.read(phone.screen()), "Edit"):
        phone.keys(f"{j.BACK}:1500")
    phone.expect("Note List", "Test")
    phone.expect_focus("Test")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Edit")
    phone.focus_option("Delete", unless=("all",))
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete this note?", "Test", "Cancel")           # only ever this journey's note
    phone.keys(f"{j.LEFT_SOFT}:1500")
    if sorted(phone.files(NOTES)) != sorted(before):
        raise j.JourneyError("after Delete the Note folder is not what it held before")
    phone.steps.append("the journey's note deleted; the Note folder as before")
    phone.home()
