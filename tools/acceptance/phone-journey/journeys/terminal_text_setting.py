"""Settings › Display › Terminal text on the phone: Large chosen there, the Terminal opens at 24 columns (the shell's
size read on the phone); Medium chosen again, the open terminal follows at once (30 columns). The setting is put back
and the journey's terminal closed. Runs only when the GUI holds no terminal."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j
from journeys.terminal import SHELLS, SIZES, SETTING, lines


def display(phone):
    phone.open_app("Settings")
    phone.expect("Settings", "Display")
    phone.focus_option("Display")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Display", "Appearance")
    phone.keys(",".join([f"{j.DOWN}:300"] * 4))         # Brightness, Screen timeout, Appearance, Wallpaper, then it
    phone.expect("Terminal text")                       # the last row, below the screen until here


def choose(phone, size):
    """The Terminal text dropdown: open it, the row SIZE (Small, Medium, Large), OK."""
    phone.keys(f"{j.OK}:1200")
    phone.keys(",".join([f"{j.UP}:250"] * 3) + "," + ",".join([f"{j.DOWN}:250"] * ("Small", "Medium", "Large").index(size))
               + f",{j.OK}:1200")


def run(phone):
    if lines(phone, SHELLS):
        raise j.JourneyError("the GUI holds terminals already; this journey only runs when it holds none")
    before = phone.ssh(f"cat {SETTING} 2>/dev/null || true").strip()
    try:
        display(phone)
        choose(phone, "Large")
        phone.expect("Large")
        phone.publish("setting", "Settings > Display > Terminal text")
        if phone.ssh(f"cat {SETTING}").strip() != "2":
            raise j.JourneyError("Large was not stored")
        phone.home()
        phone.open_app("Terminal")
        phone.expect("Terminal", "Options", timeout=12)
        if lines(phone, SIZES) != ["12 24"]:
            raise j.JourneyError(f"with Large the shell is {lines(phone, SIZES)}, not 12 24")
        phone.steps.append("Large in Settings: the Terminal opens at 12 x 24")
        phone.keys(f"{j.RIGHT_SOFT}:1500")
        phone.home()
        display(phone)
        choose(phone, "Medium")
        phone.expect("Medium")
        if lines(phone, SIZES) != ["15 30"]:
            raise j.JourneyError(f"Medium in Settings left the open terminal at {lines(phone, SIZES)}")
        phone.steps.append("Medium in Settings: the open terminal follows at once, 15 x 30")
        phone.home()
    finally:
        phone.ssh("for l in $(pgrep -P $(pidof flip-ui) -x login); do kill -HUP $l; done; true")
        phone.ssh(f"printf '%s\\n' {before} > {SETTING}" if before else f"rm -f {SETTING}")
