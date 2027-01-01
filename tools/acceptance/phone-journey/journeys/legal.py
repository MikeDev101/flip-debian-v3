"""Settings > About phone > Legal info (docs/ui/about-phone.md, part 3): stock's entry, after Software information and
before E-Label, lists this system's licences: flipian first (the phone's /usr/share/doc/flipian/copyright must be exactly
what tools/open-source/phone-notice.py makes from this checkout), then every directory of /usr/share/doc that holds a
copyright file, sorted, 40 rows a page. Checked on the phone: the first rows are the phone's own first names; flipian
opens its text; Down through flipian's text turns from the first window (PAGE_TEXT_WINDOW, 16384 bytes) to the next
(the first line of the second window is shown) and Up returns to the end of the first; More shows the next page of
rows with Previous; typing "lvgl" finds LVGL's row and it opens LVGL's licence; Back to About phone. Changes nothing.
The list (package names only) is published; the texts are not (licences name their authors).
Written 2026-11-25 with the page; not run on the phone yet."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import hashlib
import subprocess

import journey as j
from journeys import about

DOCS = "/usr/share/doc"
WINDOW = 16384                                       # PAGE_TEXT_WINDOW, build/gui/flipui.h
REPO = pathlib.Path(__file__).resolve().parents[4]


def listed(phone):
    """The phone's own Legal info rows, in the page's order: flipian first, then the others sorted (byte order)."""
    names = phone.ssh(f"cd {DOCS} && for d in *; do [ -f \"$d/copyright\" ] && printf '%s\\n' \"$d\"; done; true").split()
    return (["flipian"] if "flipian" in names else []) + sorted((n for n in names if n != "flipian"), key=lambda n: n.encode())


def words(lines):
    """The first six words of the first of LINES that holds any: enough to know the line, few for OCR to misread."""
    return " ".join(next(line.split() for line in lines if line.split())[:6])


def window_edges(data):
    """(the end of the first window, the start of the second) as the reader cuts a file: at the last line break in its
    first 16384 bytes."""
    cut = data.rfind(b"\n", 0, WINDOW) + 1
    first, second = data[:cut].decode(errors="replace"), data[cut:].decode(errors="replace")
    return words(reversed(first.split("\n"))), words(second.split("\n"))


def run(phone):
    want = subprocess.run([sys.executable, "-I", "-B", str(REPO / "tools/open-source/phone-notice.py")], capture_output=True,
                          check=True).stdout
    have = phone.ssh(f"cat {DOCS}/flipian/copyright", binary=True)
    if hashlib.sha256(have).digest() != hashlib.sha256(want).digest():
        raise j.JourneyError("the phone's flipian licence text is not what tools/open-source/phone-notice.py makes (deploy it)")
    if phone.ssh(f"test -s {DOCS}/lvgl/copyright && echo present; true").strip() != "present":
        raise j.JourneyError("the phone has no LVGL licence (tools/install/manifest.txt installs it)")
    names = listed(phone)
    if len(names) <= 40:
        raise j.JourneyError(f"only {len(names)} licences on the phone: Debian's packages are missing their copyright files")
    phone.steps.append(f"{len(names)} licences on the phone, flipian's text is this checkout's, LVGL's is there")

    about.about(phone)
    phone.focus_option("Legal info")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Legal info", *names[:3], "Open", "Back")
    phone.publish("legal-info", "Settings > About phone > Legal info: this system's licences, its own first")

    phone.keys(f"{j.OK}:2000")                       # flipian, focused first
    phone.expect("flipian", "Debian for Flip Phones", "Vortex V3", "Back")
    phone.steps.append("flipian opens this system's own licence text")
    last, target = window_edges(want)
    for _ in range(100):                             # about 200 steps of 48 pixels to the first window's end, read every
        phone.burst(j.DOWN, 3, 0.08)                 # 3: the window's first line scrolls away within 10 (2026-11-26)
        if j.shows(j.read(phone.screen()), target):
            break
    else:
        raise j.JourneyError(f"Down never reached the second window of flipian's text ({target!r})")
    phone.steps.append("Down turned from the first window of the text to the second")
    for _ in range(40):
        phone.keys(f"{j.UP}:400")                    # read after each: Up's turn shows the first window's end, and the
                                                     # next Up would scroll its last line away (2026-11-26)
        if j.shows(j.read(phone.screen()), last):
            break
    else:
        raise j.JourneyError(f"Up never returned to the end of the first window ({last!r})")
    phone.steps.append("Up returned to the end of the first window")
    phone.keys(f"{j.BACK}:1500")
    phone.expect("Legal info", names[0])

    phone.focus_option("More", limit=45)
    phone.keys(f"{j.OK}:2000")
    phone.expect("Previous", names[40] if len(names) > 40 else names[-1])
    phone.steps.append("More: the next 40 rows, under Previous")
    phone.keys(f"{j.BACK}:1500")                     # the list page closes
    phone.expect("About phone", "Legal info")

    phone.keys(f"{j.OK}:2000")                       # Legal info again (still focused)
    phone.keys(",".join(f"{j.digit(c)}:400" for c in "5845"))     # l v g l on the keypad
    phone.expect("lvgl", absent=("flipian",))
    phone.keys(f"{j.OK}:2000")
    phone.expect("lvgl", "MIT", "Permission is hereby granted")
    phone.steps.append("typing lvgl found LVGL's row; it opens LVGL's licence")
    phone.keys(",".join([f"{j.BACK}:1200"] * 5 + [f"{j.BACK}:1500"]))   # the text, the four letters, the list
    phone.expect("About phone", "Legal info")                     # E-Label is below the fold here
    phone.home()
