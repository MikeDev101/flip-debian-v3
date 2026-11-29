"""Gallery's Select all on the phone takes every photo of the album: after it the Options offer Deselect all and
Delete names as many photos as the folder holds. Delete is answered Cancel: nothing is deleted, the folder is
compared afterwards. Makes no data; needs at least two photos."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

CAMERA = "/var/lib/flip/media/DCIM/Camera"
MENU_GALLERY = j.digit("8")


def run(phone):
    before = phone.files(CAMERA)
    photos = [name for name in before if name.lower().endswith((".jpg", ".jpeg", ".png"))]
    if len(photos) < 2 or len(photos) > 100:
        raise j.JourneyError("this journey needs between 2 and 100 photos in the camera folder")
    phone.keys(f"{j.OK}:1500,{MENU_GALLERY}:600,{j.OK}:3500")
    phone.expect("Gallery", f"1/{len(photos)}", "Options", "Open")
    phone.keys(f"{j.LEFT_SOFT}:1200," + ",".join([f"{j.DOWN}:300"] * 6))
    phone.expect_focus("Select")
    phone.keys(f"{j.OK}:1500,{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Select all", "Delete")
    phone.expect_focus("Select all")
    phone.publish("options", "Gallery, Select: the Options of the selection")
    phone.keys(f"{j.OK}:2500")
    phone.expect("Gallery", "Deselect", "Back", absent=("Open",))
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Deselect all", "Share", "Delete")
    phone.keys(f"{j.DOWN}:300,{j.DOWN}:500")
    phone.expect_focus("Delete")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete photos?", f"{len(photos)} photos", "Cancel")       # every photo of the album
    phone.publish("delete-question", "After Select all, Delete names every photo of the album (answered Cancel)")
    phone.keys(f"{j.RIGHT_SOFT}:1500")                                    # Cancel: never confirmed
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Deselect all")
    phone.expect_focus("Deselect all")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Gallery", "Select", "Back", absent=("Deselect",))
    phone.keys(f"{j.BACK}:1500")
    phone.expect("Gallery", "Open")
    if sorted(phone.files(CAMERA)) != sorted(before):
        raise j.JourneyError("the folder changed although Delete was cancelled")
    phone.steps.append("the folder is unchanged")
