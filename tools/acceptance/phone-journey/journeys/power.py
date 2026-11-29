"""The Power menu on the phone (End held): Screen off really turns the screen off and a key only wakes it; Restart
and Power off ask first and Cancel does nothing; Restart confirmed restarts the phone, which is waited for until
its interface runs again. Power off is not confirmed: nobody is there to switch the phone on again.
The phone restarts once during this journey."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

BRIGHTNESS = "/sys/class/leds/lcd-backlight/brightness"


def lit(phone):
    return int(phone.ssh(f"cat {BRIGHTNESS}").strip()) > 0


def uptime(phone):
    return float(phone.ssh("cat /proc/uptime").split()[0])


def menu(phone):
    phone.home()
    phone.hold(j.END, 1.2)
    time.sleep(0.8)
    phone.expect("Power", "Screen off", "Restart", "Power off", "Select", absent=("Restart interface", "Reboot"))


def question(phone, downs, row, words):
    """From the menu: the focus read on ROW, OK, the question read."""
    phone.keys(",".join([f"{j.DOWN}:400"] * downs))
    phone.expect_focus(row)
    phone.keys(f"{j.OK}:1500")
    phone.expect(*words, "Cancel")


def run(phone):
    menu(phone)
    phone.publish("menu", "End held: Power")
    phone.expect_focus("Screen off")
    phone.keys(f"{j.OK}:1500")
    if lit(phone):
        raise j.JourneyError("Screen off was chosen and the backlight is still on")
    phone.steps.append("Screen off: the backlight is off")
    phone.keys(f"{j.OK}:1500")                                     # a key with the screen off only wakes it
    if not lit(phone):
        raise j.JourneyError("a key did not wake the screen")
    woken = j.read(phone.screen())                                 # Home (its centre key says "Menu"), not the Menu's tiles
    if any(j.shows(woken, word) for word in ("Power off", "Messages", "Contacts", "Settings")):
        raise j.JourneyError("the key that woke the screen also acted (the Power menu or the Menu is shown)")
    phone.steps.append("a key woke the screen and did nothing else")

    started = uptime(phone)
    menu(phone)
    question(phone, 1, "Restart", ("Restart phone?", "Restart"))
    phone.publish("restart-question", "Restart asks first")
    phone.keys(f"{j.RIGHT_SOFT}:1500")                             # Cancel
    phone.expect("Power", "Screen off", "Restart", "Power off")
    question(phone, 1, "Power off", ("Power off phone?", "Power off"))        # from Restart one down
    phone.publish("power-off-question", "Power off asks first")
    phone.keys(f"{j.RIGHT_SOFT}:1500")
    phone.expect("Power", "Screen off", "Restart", "Power off")
    time.sleep(4)
    if uptime(phone) < started:
        raise j.JourneyError("Cancel restarted the phone")
    phone.steps.append("Cancel, twice: the phone went on running")

    menu(phone)
    question(phone, 1, "Restart", ("Restart phone?", "Restart"))
    before = phone.boot_id()
    asked = time.monotonic()
    phone.keys(f"{j.LEFT_SOFT}:300")                               # Restart
    try:
        phone.expect("Restarting", timeout=3)                      # shown until the system stops; it may be gone already
    except Exception:                                              # not read in time, or the phone already unreachable
        phone.steps.append("'Restarting...' was not caught on the screen before the phone went down")
    phone.come_back(before, "after Restart", 240)                 # another boot, committed
    deadline = time.monotonic() + 120
    while phone.ssh("pidof flip-ui >/dev/null && echo up; true").strip() != "up":
        if time.monotonic() > deadline:
            raise j.JourneyError("the interface did not start within two minutes of the restart")
        time.sleep(3)
    phone.steps.append(f"Restart: the phone was up again with its interface {round(time.monotonic() - asked)} s after the key")
    time.sleep(8)
    phone.home()
    if not lit(phone):
        raise j.JourneyError("after the restart the screen is not on")
