"""The dialler's number on the phone stays whole in view as it grows: the digits get smaller at 13 and at 18
characters (measured on the phone's screen), every digit typed is read back, and erased short again it is large
again. Fictional digits; Call is never pressed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

FIELD = (8, 47, 232, 91)                   # inside the number field's frame (the interface's own layout)
SHORT, MIDDLE, LONG = "5550100", "555010012345678", "55501001234567890123"       # 7, 15 and 20 digits


def digits(text):
    return ",".join(f"{j.digit(c)}:250" for c in text)


def height(phone):
    """How tall the digits in the field are: the first digit's own rows (the caret at the other end blinks and is
    taller than the digits, so the whole field's rows would not do)."""
    field = phone.screen().convert("L").crop(FIELD)
    shade = max(field.getcolors(field.width * field.height))[1]
    inked = lambda x, y: abs(field.getpixel((x, y)) - shade) > 90
    columns = [x for x in range(field.width) if any(inked(x, y) for y in range(field.height))]
    if not columns:
        raise j.JourneyError("no digits are drawn in the number field")
    band = range(columns[0], min(columns[0] + 5, field.width))
    rows = [y for y in range(field.height) if any(inked(x, y) for x in band)]
    return rows[-1] - rows[0] + 1


def run(phone):
    phone.home()
    phone.keys(digits(SHORT))
    phone.expect("Phone", SHORT, "Call", "Erase")
    large = height(phone)
    phone.publish("short", "The dialler: a short number at the large size")
    phone.keys(digits(MIDDLE[len(SHORT):]))
    phone.expect("Phone", MIDDLE, "Call")                         # all fifteen digits are on the screen
    middle = height(phone)
    phone.publish("fifteen", "Fifteen digits: smaller, still whole")
    phone.keys(digits(LONG[len(MIDDLE):]))
    phone.expect("Phone", LONG, "Call")                           # and all twenty
    small = height(phone)
    phone.publish("twenty", "Twenty digits: smaller again, still whole")
    if not large > middle > small >= 8:
        raise j.JourneyError(f"the digits do not get smaller as the number grows: {large}, {middle}, {small} pixels tall")
    phone.steps.append(f"the digits are {large}, {middle} and {small} pixels tall at 7, 15 and 20 characters")
    phone.keys(",".join([f"{j.RIGHT_SOFT}:200"] * (len(LONG) - len(SHORT) - 1)) + f",{j.RIGHT_SOFT}:900")     # Erase
    phone.expect("Phone", SHORT, "Erase")
    again = height(phone)
    if again != large:
        raise j.JourneyError(f"erased short again the digits are {again} pixels tall, not {large}")
    phone.steps.append("erased to seven digits: the large size again")
    phone.home()
