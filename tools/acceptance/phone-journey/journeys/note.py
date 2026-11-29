"""Note on the phone: write two notes on the keypad, read one, edit one, look at Details, then Select all and
Delete, and a single Delete. Runs only when the phone has no notes, so every note it touches is its own."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j
import re

NOTES = "/var/lib/flip/media/Note"
WORD = ",".join(f"{j.digit(c)}:400" for c in "8378")          # T9: "Test"
NOTE_OPTIONS = ("New", "Edit", "Share", "Details", "Select")     # then Delete, below the fold


def new_note(phone, from_options):
    phone.keys(f"{j.LEFT_SOFT}:1200,{j.OK}:1800" if from_options else f"{j.OK}:1800")
    phone.expect("New Note", "Save")
    phone.publish("editor", "New Note")
    phone.keys(WORD + f",{j.OK}:400")
    phone.expect("Saved", "Note List", "Test", timeout=5)
    phone.publish("saved", "Saved: the list with the date and weekday")


def run(phone):
    if phone.files(NOTES):
        raise j.JourneyError("the phone has notes; this journey only runs on an empty Note list")
    try:
        walk(phone)
    finally:                    # it started from no notes, so every note left is its own (a run stopped midway)
        left = [name for name in phone.files(NOTES) if re.fullmatch(r"[0-9]{1,20}\.txt", name)]
        if left:
            phone.ssh(f"cd {NOTES} && rm -f -- " + " ".join(left))
            phone.steps.append(f"removed the {len(left)} note(s) this run left")


def walk(phone):
    phone.open_app("Note")                                       # the Menu's second page
    phone.expect("Note List", "No note", "New")
    phone.publish("empty", "Note, empty")
    new_note(phone, from_options=False)
    mode = phone.ssh(f"stat -c %a {NOTES}/* {NOTES}").split()
    if mode != ["600", "700"]:
        raise j.JourneyError(f"the note and its folder are not 600 in 700: {' '.join(mode)}")
    phone.steps.append("the note is a file, 600 in a 700 folder")
    new_note(phone, from_options=True)
    if len(phone.files(NOTES)) != 2:
        raise j.JourneyError("two notes were saved but the folder does not hold two files")

    phone.keys(f"{j.OK}:1500")                                   # open the focused note
    phone.expect("Test", "Back", absent=("Note List",))
    phone.keys(f"{j.BACK}:1200")
    phone.expect("Note List")

    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", *NOTE_OPTIONS)
    phone.publish("options", "A note's Options")
    phone.keys(f"{j.DOWN}:400,{j.OK}:1800")                      # Edit: one more word, Save
    phone.expect("Save", "Test")
    phone.keys(f"{j.digit('0')}:500," + WORD + f",{j.OK}:400")
    phone.expect("Saved", "Test Test", timeout=5)
    phone.publish("edited", "Edited and saved")
    if len(phone.files(NOTES)) != 2:
        raise j.JourneyError("editing a note changed how many files there are")

    phone.keys(f"{j.LEFT_SOFT}:1200,{j.DOWN}:300,{j.DOWN}:300,{j.DOWN}:400,{j.OK}:1500")   # Details
    phone.expect("Details", "Name", "Size")
    phone.publish("details", "Details")
    phone.keys(f"{j.BACK}:1200")
    phone.expect("Note List")

    phone.keys(f"{j.LEFT_SOFT}:1200,{j.DOWN}:300,{j.DOWN}:300,{j.DOWN}:300,{j.DOWN}:400,{j.OK}:1500")   # Select
    phone.expect("Note List", "Select", "Back", absent=("Open",))
    phone.keys(f"{j.OK}:800")
    phone.expect("Deselect")
    phone.publish("selected", "Select: a note ticked")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Select all", "Share", "Delete")
    phone.keys(f"{j.OK}:1200,{j.LEFT_SOFT}:1200")                # Select all; its Options again
    phone.expect("Options", "Deselect all", "Delete")
    phone.publish("select-options", "After Select all: the Options of the selection")
    phone.keys(f"{j.DOWN}:300,{j.DOWN}:400")
    phone.expect_focus("Delete")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete these notes?", "Cancel")
    phone.publish("delete-question", "Delete of the selection asks once")
    phone.keys(f"{j.RIGHT_SOFT}:1200")                           # Cancel first: nothing goes
    if len(phone.files(NOTES)) != 2:
        raise j.JourneyError("Cancel deleted a note")
    phone.steps.append("Cancel kept both notes")
    phone.keys(f"{j.LEFT_SOFT}:1200,{j.DOWN}:300,{j.DOWN}:400")
    phone.expect_focus("Delete")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete these notes?", "Cancel")
    phone.keys(f"{j.LEFT_SOFT}:300")
    phone.expect("Notes deleted", "No note", timeout=5)
    phone.publish("deleted", "Deleted")
    if phone.files(NOTES):
        raise j.JourneyError("the notes' files are still there")
    phone.steps.append("the Note folder is empty again")

    new_note(phone, from_options=False)                          # and one note deleted by itself
    phone.keys(f"{j.LEFT_SOFT}:1200," + ",".join([f"{j.DOWN}:300"] * 5))
    phone.expect_focus("Delete")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete this note?", "Test", "Cancel")
    phone.publish("delete-one", "Deleting a single note")
    phone.keys(f"{j.LEFT_SOFT}:300")
    phone.expect("No note", timeout=5)
    if phone.files(NOTES):
        raise j.JourneyError("the single note's file is still there")
    phone.steps.append("the single Delete left no file")
