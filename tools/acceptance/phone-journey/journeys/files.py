"""Files on the phone, on one photo this journey takes with the camera: Details, Rename (seen in the folder), the
single Delete naming the file. The photo is told from the older ones by its date, read on the focused row before
every step that changes it."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

CAMERA = "/var/lib/flip/media/DCIM/Camera"
MENU_CAMERA, MENU_FILES = j.digit("7"), j.digit("5")
ROWS = 8


def to_my_row(phone, rows, day):
    """Files > Phone storage > DCIM > Camera, the focus on the last row: this journey's photo (its date is read)."""
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_FILES}:600,{j.OK}:1500")
    phone.expect("Files", "Phone storage")
    phone.keys(f"{j.OK}:1500")
    phone.expect("DCIM")
    phone.keys(f"{j.OK}:1500")
    phone.expect("DCIM", "Camera")
    phone.keys(f"{j.OK}:2500")
    phone.expect("Camera", "Options", "Open")
    phone.keys(",".join([f"{j.DOWN}:400"] * (rows - 1)))
    phone.expect_focus(day)


def option(phone, downs, row):
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Share", "Rename", "Details")
    phone.keys(",".join([f"{j.DOWN}:300"] * downs))
    phone.expect_focus(row)
    phone.keys(f"{j.OK}:1800")


def run(phone):
    if len(phone.files(CAMERA)) + 1 > ROWS:
        raise j.JourneyError("too many photos in the camera folder for this journey's one page of rows")
    before, (mine,) = phone.take_photos(1)
    day = mine.split("_")[1]                                       # Photo_YYYYMMDD_...
    if any(day in name for name in before):
        raise j.JourneyError("an older photo has today's date; this journey could not tell its own photo by the date")
    phone.steps.append("one photo taken; no older photo has its date")
    rows = len(before) + 1

    to_my_row(phone, rows, day)
    option(phone, 2, "Details")
    phone.expect("Details", "Name", "Type", "Size")
    phone.publish("details", "Details of a photo taken for the test")
    phone.keys(f"{j.BACK}:1200")

    to_my_row(phone, rows, day)
    option(phone, 1, "Rename")
    phone.expect("Rename", "Save")
    phone.publish("rename", "Rename")
    phone.keys(f"{j.digit('2')}:1200,{j.OK}:400")                  # one more letter, Save
    phone.expect("Camera", "Options", timeout=6)
    after = phone.files(CAMERA)
    renamed = sorted(set(after) - set(before))
    kept_name = len(renamed) == 1 and renamed[0] != mine and renamed[0].startswith(mine[:-4]) and renamed[0].endswith(".jpg")
    if len(after) != rows or not kept_name or set(before) - set(after):
        raise j.JourneyError("Rename did not leave exactly this photo under a longer name with its extension")
    phone.steps.append("the folder shows the photo under its new name, the others unchanged")

    to_my_row(phone, rows, day)                                    # still the last row: the same name and more
    option(phone, 4, "Delete")
    phone.expect("Delete file?", day, "Cancel")
    phone.publish("delete-question", "Delete names the file")
    phone.keys(f"{j.RIGHT_SOFT}:1200")                             # Cancel first
    if sorted(phone.files(CAMERA)) != sorted(after):
        raise j.JourneyError("Cancel changed the folder")
    phone.steps.append("Cancel kept the file")
    to_my_row(phone, rows, day)
    option(phone, 4, "Delete")
    phone.expect("Delete file?", day, "Cancel")
    phone.keys(f"{j.LEFT_SOFT}:300")
    deadline = time.monotonic() + 6
    while sorted(phone.files(CAMERA)) != sorted(before):
        if time.monotonic() > deadline:
            raise j.JourneyError("after Delete the folder is not exactly what it was before the journey")
        time.sleep(0.5)
    phone.steps.append("the folder is exactly what it was before the journey")
    if before:
        phone.expect("Camera", "Options")
    else:                                                          # its only photo gone: the empty state, no Options
        phone.expect("Camera", "No files", absent=("Options",))
        phone.steps.append("the folder is empty again: No files, no Options")
