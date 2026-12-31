"""Settings > Display & Home > Appearance on the phone: Dark is chosen on the keypad, the phone's store says dark and the
page really is dark (the screen is measured); then Light again, the store and the screen as before. Runs only from
Light, and puts Light back if it stops in between."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

MENU_SETTINGS, DISPLAY_ROW = j.digit("6"), 5
THEME = "/etc/flip/theme"
LEFT = "if this stopped with the phone dark: Settings > Display & Home > Appearance > Light"


def theme(phone):
    return phone.ssh(f"[ -e {THEME} ] && cat {THEME} || echo light").strip()   # none yet: Light (build/gui/shell.c)


def choose(phone, step, word):
    """On the Appearance row: open the choice, move, read the focus on WORD, OK."""
    phone.keys(f"{j.OK}:1200,{step}:500")
    phone.expect_focus(word)
    phone.keys(f"{j.OK}:1800")


def run(phone):
    if theme(phone) != "light":
        raise j.JourneyError("the phone is not in Light appearance; this journey only runs from Light")
    phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000," + ",".join([f"{j.DOWN}:250"] * DISPLAY_ROW))
    phone.expect_focus("Display")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Display", "Brightness", "Screen timeout", "Appearance", "Light")
    light = j.page_shade(phone.screen())
    if light < 200:
        raise j.JourneyError("the Display page is not light although the store says light")
    phone.publish("light", "Settings > Display & Home, Light appearance")
    phone.keys(f"{j.DOWN}:400,{j.DOWN}:500")                       # Brightness, Screen timeout, Appearance
    try:
        choose(phone, j.DOWN, "Dark")
        if theme(phone) != "dark":
            raise j.JourneyError("Dark was chosen and the store does not say dark")
        phone.expect("Display", "Appearance", "Dark")
        if j.page_shade(phone.screen()) > 80:
            raise j.JourneyError("the store says dark but the page on the screen is not dark")
        phone.steps.append("Dark: the store says dark and the page is dark")
        phone.publish("dark", "The same page after choosing Dark")
        choose(phone, j.UP, "Light")
        deadline = time.monotonic() + 5
        while theme(phone) != "light":
            if time.monotonic() > deadline:
                raise j.JourneyError("Light was chosen and the store does not say light")
            time.sleep(0.5)
        phone.expect("Display", "Appearance", "Light")
        if j.page_shade(phone.screen()) < 200:
            raise j.JourneyError("the store says light but the page on the screen is not light")
        phone.steps.append("Light again: the store and the page as before")
    except j.JourneyError as problem:
        raise j.JourneyError(f"{problem} ({LEFT})") from None
