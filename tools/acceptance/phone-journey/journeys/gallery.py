"""Gallery on the phone, on one photo this journey takes with the camera (the newest, so the first tile): the
viewer, Details, favourites (Mark, View favourites, Remove), and the single Delete with Cancel first. The media
parser that reads the photo for the tile and the viewer runs as its own user (flip-parse: no groups, no
capabilities, no new privileges, 256 MiB), never as the GUI's or root (privileges.md, the media parser)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

CAMERA = "/var/lib/flip/media/DCIM/Camera"
FAVOURITES = "/var/lib/flip/media/.favourites"
MENU_CAMERA, MENU_GALLERY = j.digit("7"), j.digit("8")
# uid, gid, groups, NoNewPrivs, CapEff, address-space limit (our-ids flip-parse; flip-hookd's drop_to)
PARSER = ["10101", "10101", "-", "1", "0000000000000000", str(256 << 20)]
# a photo's Options, in order
SHARE, DETAILS, WALLPAPER, CONTACT_PHOTO, FAVOURITE, VIEW_FAVOURITES, SELECT, DELETE = range(8)


def favourites(phone):
    return int(phone.ssh(f"wc -l < {FAVOURITES} 2>/dev/null || echo 0").strip() or 0)


def gallery(phone, total):
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_GALLERY}:600,{j.OK}:3500")
    phone.expect("Gallery", f"1/{total}", "Options", "Open")       # the first tile: the newest photo


def option(phone, downs, row):
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Share", "Details")
    phone.keys(",".join([f"{j.DOWN}:300"] * downs))
    phone.expect_focus(row)
    phone.keys(f"{j.OK}:1800")


def run(phone):
    marked = favourites(phone)
    before, _ = phone.take_photos(1)
    total = len(before) + 1

    phone.parsers_start(90)
    gallery(phone, total)
    phone.keys(f"{j.OK}:2500")                                     # the viewer
    phone.expect("Photo", f"1/{total}", "Options", "Back")
    phone.keys(f"{j.BACK}:1500")
    phone.expect("Gallery", f"1/{total}")
    seen = phone.parsers_seen()
    if not seen:
        raise j.JourneyError("no media parser was seen while the new photo's tile and viewer were made")
    if any(row != PARSER for row in seen):
        raise j.JourneyError(f"a media parser ran with another identity: {seen}")
    phone.steps.append("the photo's tile and viewer were read by the media parser as flip-parse alone "
                       "(no groups, no capabilities, no new privileges, 256 MiB)")

    option(phone, DETAILS, "Details")
    phone.expect("Details", "Name", "Type", "Size")
    phone.publish("details", "Details of a photo taken for the test")
    phone.keys(f"{j.BACK}:1200")

    gallery(phone, total)
    option(phone, FAVOURITE, "Mark as favourite")
    if favourites(phone) != marked + 1:
        raise j.JourneyError("Mark as favourite did not add one favourite to the store")
    phone.steps.append("the store holds one more favourite")
    option(phone, VIEW_FAVOURITES, "View favourites")
    phone.expect("Favourites", f"1/{marked + 1}")                  # the newest favourite first
    option(phone, FAVOURITE, "Remove as favourite")
    if favourites(phone) != marked:
        raise j.JourneyError("Remove as favourite did not take it out of the store")
    phone.steps.append("the store holds as many favourites as before")
    if not marked:
        phone.expect("Favourites", "No favourites")
        phone.publish("no-favourites", "Removed as favourite: none left")
    phone.keys(f"{j.BACK}:2000")
    phone.expect("Gallery", f"1/{total}")

    option(phone, DELETE, "Delete")
    phone.expect("Delete photo?", "Cancel")
    phone.publish("delete-question", "Delete names the file")
    phone.keys(f"{j.RIGHT_SOFT}:1200")                             # Cancel first
    if len(phone.files(CAMERA)) != total:
        raise j.JourneyError("Cancel deleted the photo")
    phone.steps.append("Cancel kept the photo")
    gallery(phone, total)
    option(phone, DELETE, "Delete")
    phone.expect("Delete photo?", "Cancel")
    phone.keys(f"{j.LEFT_SOFT}:300")
    deadline = time.monotonic() + 6
    while sorted(phone.files(CAMERA)) != sorted(before):
        if time.monotonic() > deadline:
            raise j.JourneyError("after Delete the folder is not exactly what it was before the journey")
        time.sleep(0.5)
    phone.steps.append("the folder is exactly what it was before the journey")
    phone.expect("Gallery", f"1/{len(before)}" if before else "No photos")

    # a photo that cannot be shown (a file cut short, as a power loss leaves one): the viewer says so and stays
    # black, as it is around every photo, in the light theme too
    broken = time.strftime("Photo_%Y%m%d_%H%M%SZ_journey_broken.jpg")
    phone.ssh(f"printf 'not a picture' > {CAMERA}/{broken}")
    try:
        gallery(phone, len(before) + 1)                            # the newest file: the first tile
        phone.keys(f"{j.OK}:3000")
        phone.expect("Photo", "Media unavailable", "Options", "Back")
        shade = j.page_shade(j.Image.open(phone.last))
        if shade > 40:
            raise j.JourneyError(f"the viewer's page is not black around 'Media unavailable' (shade {shade} of 255)")
        phone.publish("unavailable", "A photo that cannot be shown: the viewer stays black")
    finally:
        phone.ssh(f"rm -f {CAMERA}/{broken}")
    if sorted(phone.files(CAMERA)) != sorted(before):
        raise j.JourneyError("the broken test file was not removed")
    phone.steps.append("a file that is not a picture: 'Media unavailable' on black; the file removed")
    phone.home()
