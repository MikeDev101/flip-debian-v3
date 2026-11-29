"""Select several and Delete, in Gallery and in Files, on the phone, on photos this journey takes with the
phone's own camera. Nothing that was on the phone before is touched: the journey stops unless the photos it made are
the newest, and it confirms a deletion only when the question on the screen names the expected count."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

CAMERA = "/var/lib/flip/media/DCIM/Camera"
MENU_CAMERA, MENU_GALLERY, MENU_FILES = j.digit("7"), j.digit("8"), j.digit("5")   # a digit moves the Menu's focus
ROWS = 8                                           # the journey walks one page of Files' rows


def run(phone):
    if len(phone.files(CAMERA)) + 3 > ROWS:
        raise j.JourneyError("too many photos in the camera folder for this journey's one page of rows")
    before, made = phone.take_photos(3)

    # Gallery (newest first): Select, tick the first two, Delete
    phone.keys(f"{j.OK}:1500,{MENU_GALLERY}:600,{j.OK}:3500")
    phone.expect("Gallery", "Options", "Open")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Share", "Details")
    phone.publish("gallery-options", "A photo's Options in Gallery (Select further down)")
    phone.keys(",".join([f"{j.DOWN}:300"] * 6) + f",{j.OK}:1500")            # ... View favourites, Select
    phone.expect("Gallery", "Select", "Back", absent=("Open",))
    phone.keys(f"{j.OK}:800")
    phone.expect("Deselect")
    phone.keys(f"{j.RIGHT}:500,{j.OK}:800")
    phone.expect("Deselect")
    # Share: the two photos become the attachments of one new message; they are taken out again, nothing is sent
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Select all", "Share", "Delete")
    phone.publish("gallery-select-options", "Gallery, two photos ticked: the Options of the selection")
    phone.keys(f"{j.DOWN}:500")
    phone.expect_focus("Share")
    phone.keys(f"{j.OK}:2500")
    phone.keep_saved_draft()
    phone.expect("New message", "2 attachments", "Send")
    phone.publish("gallery-select-share", "Share: one new message with both photos")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    # Voice note is there only where the SIM's carrier allows audio (stock allowAttachAudio; not on Verizon)
    phone.expect("Options", "Image", "Video", "File", "Attachments")
    phone.focus_option("Attachments")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Attachments", "Remove", "Back")
    phone.keys(f"{j.LEFT_SOFT}:900,{j.LEFT_SOFT}:900")
    phone.expect("Attachments", "No attachments")
    phone.keys(f"{j.BACK}:1200")
    phone.expect("New message", absent=("attachments", "attachment"))
    phone.keys(f"{j.BACK}:1800")                                           # an empty message leaves no draft
    phone.expect("Gallery", "Deselect", "Back")                            # still selecting, the two still ticked
    phone.steps.append("shared into a message, taken out again, nothing sent")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Select all", "Share", "Delete")
    phone.keys(f"{j.DOWN}:300,{j.DOWN}:500")
    phone.expect_focus("Delete")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete photos?", "2 photos", "Cancel")                     # only then is it confirmed
    phone.publish("gallery-delete-question", "Delete of the selection asks once, with the count")
    phone.keys(f"{j.LEFT_SOFT}:300")
    phone.expect("Photos deleted", timeout=5)
    left = phone.files(CAMERA)
    if sorted(left) != sorted(before + made[:1]):
        raise j.JourneyError("after Gallery's Delete the folder is not the old photos plus the oldest test photo")
    phone.steps.append("the folder lost exactly the two newest test photos")
    phone.expect("Gallery", "Open", absent=("Deselect",))                    # the mode is left
    phone.home()

    # Files: the last row of DCIM/Camera is the remaining test photo
    phone.keys(f"{j.OK}:1500,{MENU_FILES}:600,{j.OK}:1500")
    phone.expect("Files", "Phone storage")
    phone.keys(f"{j.OK}:1500")
    phone.expect("DCIM")
    phone.keys(f"{j.OK}:1500")
    phone.expect("DCIM", "Camera")
    phone.keys(f"{j.OK}:2500")
    phone.expect("Camera", "Options", "Open")
    phone.keys(",".join([f"{j.DOWN}:400"] * (len(left) - 1)) + f",{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Rename", "Select", "Delete")
    phone.publish("files-options", "A file's Options in Files")
    phone.keys(f"{j.DOWN}:300,{j.DOWN}:300,{j.DOWN}:500,{j.OK}:1500")        # Share, Rename, Details, Select
    phone.expect("Camera", "Select", "Back", absent=("Open",))
    phone.keys(f"{j.OK}:900")
    phone.expect("Deselect")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Select all", "Share", "Delete")
    phone.keys(f"{j.DOWN}:300,{j.DOWN}:500")
    phone.expect_focus("Delete")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete files?", "1 file", "Cancel")
    phone.publish("files-delete-question", "Files: Delete of the selection")
    phone.keys(f"{j.LEFT_SOFT}:300")
    phone.expect("File deleted", timeout=5)
    if sorted(phone.files(CAMERA)) != sorted(before):
        raise j.JourneyError("after Files' Delete the folder is not exactly what it was before the journey")
    phone.steps.append("the folder is exactly what it was before the journey")
