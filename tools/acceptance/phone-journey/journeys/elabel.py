"""*#07# opens the E-Label as soon as it is typed (stock SpecialCharSequenceMgr.handleRegulatoryInfoDisplay, which
opens TctSettings' E-Label on this phone; docs/ui/regulatory.md): from Home the code is typed (no Call key) and the
page "E-Label" opens with stock's rows. The model number, the CU reference and the FCC ID on the page are what
flip-device-identity label answers on the phone; scrolled to its end, both pictograms are drawn (the build extracted
them from the phone's own firmware: two separate inked shapes in the middle of the screen under the last row); OK
closes it to the cleared dialler. Then Settings > About phone > E-Label opens the same page and Back returns to About
phone. Changes nothing. Never published: the page shows the serial number and the IMEI (compared, never printed).
Written 2026-11-25 with the page; not run on the phone yet."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import journey as j
from journeys import about

MARKS = "/opt/android/media/regulatory"


def inked_shapes(image, top, bottom):
    """Runs of at least 20 consecutive screen rows between TOP and BOTTOM whose middle 48 columns hold pixels unlike
    the page's own background (read at the left edge of each row): each pictogram is one such run."""
    grey, runs, length = image.convert("L"), 0, 0
    for y in range(top, bottom):
        background = grey.getpixel((4, y))
        inked = sum(abs(grey.getpixel((x, y)) - background) > 60 for x in range(96, 144))
        if inked >= 2:
            length += 1
        else:
            runs, length = runs + (length >= 20), 0
    return runs + (length >= 20)


LOOKALIKE = str.maketrans("oilsbz", "011582")    # OCR reads a code's 0 as O, 1 as I or l, 5 as S, 8 as B, 2 as Z


def code_shown(read, value):
    """VALUE (a model, CU reference or FCC ID) on the screen as OCR read it: compared without spaces, case or the letters
    OCR confuses with digits (2ACCJN059 came back as 2ACCJNO59, 2026-11-25)."""
    fold = lambda s: "".join(s.lower().split()).translate(LOOKALIKE)
    return fold(value) in fold(read)


def run(phone):
    told = dict(line.split("\t", 1) for line in phone.ssh("flip-device-identity label").splitlines() if "\t" in line)
    if not told.get("model") or not told.get("fcc_id"):
        raise j.JourneyError("the phone's identity tool gave no model or no FCC ID for the E-Label")
    present = phone.ssh(f"test -s {MARKS}/audio_warning.bgra && test -s {MARKS}/trash_can.bgra && echo present; true").strip()
    if present != "present":
        raise j.JourneyError(f"the build put no E-Label pictograms in {MARKS} (tools/extract-regulatory.py)")
    phone.home()
    phone.keys(f"{j.STAR}:300,{j.HASH}:300,{j.digit('0')}:300,{j.digit('7')}:300,{j.HASH}:3000")
    phone.expect("E-Label", "Model number", "OK", timeout=10)
    read = j.read(j.Image.open(phone.last))
    for name in ("model", "cu_reference", "fcc_id"):
        if told.get(name) and not code_shown(read, told[name]):
            raise j.JourneyError(f"the E-Label's {name} is not what the phone's own tool answers")
    phone.steps.append("*#07# opened the E-Label at once: model, CU reference and FCC ID are the phone's own (compared)")
    phone.keys(",".join([f"{j.DOWN}:300"] * 7 + [f"{j.DOWN}:900"]))
    phone.expect("IMEI", "OK")
    shapes = inked_shapes(j.Image.open(phone.last), 120, 290)
    if shapes < 2:
        raise j.JourneyError(f"under the E-Label's rows {shapes} pictogram(s) drawn, not 2")
    phone.steps.append("scrolled to its end: both pictograms drawn under the rows")
    phone.keys(f"{j.OK}:1200")
    phone.expect("Phone", "Call", absent=("E-Label",), timeout=8)
    phone.steps.append("OK closed it: back to the dialler, its digits cleared")
    about.about(phone)
    phone.focus_option("E-Label")
    phone.keys(f"{j.OK}:3000")
    phone.expect("E-Label", "Model number", "FCC ID")
    phone.steps.append("About phone > E-Label opens the same page")
    phone.keys(f"{j.BACK}:1200")
    phone.expect("About phone", "E-Label", absent=("Model number",))
    phone.steps.append("Back: About phone again")
    phone.home()
