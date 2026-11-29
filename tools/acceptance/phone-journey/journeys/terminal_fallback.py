"""The terminal without the GUI (flip-session's fallback: `/etc/flip/no-gui`, or a GUI that keeps crashing): the
first terminal opens the text menu (flip-menu); Options (the left soft key held) opens a second terminal, which is a
shell, not a second menu; switching back finds the menu. Then the GUI is put back (no-gui removed, the terminal
ended: flip-session starts the GUI again) and checked. Runs only when no terminal is open and the GUI is on."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

NO_GUI = "/etc/flip/no-gui"


def options(phone):
    phone.hold(j.LEFT_SOFT, 1.0)
    phone.expect("Terminals", "New terminal", "Text size")


def run(phone):
    if phone.ssh("pgrep -x flipterm || true").strip() or not phone.ssh("pgrep -x flip-ui || true").strip():
        raise j.JourneyError("a terminal is open or the GUI is off; this journey starts from the GUI")
    if phone.ssh(f"test -e {NO_GUI} && echo yes || true").strip():
        raise j.JourneyError(f"{NO_GUI} exists already")
    try:
        phone.ssh(f"touch {NO_GUI}; pkill -x flip-ui")
        phone.expect("Terminal", "WiFi", "Reboot", timeout=25)        # flip-session: flipterm, the text menu
        phone.steps.append("no-gui: flip-session runs the terminal and its first shell opens the text menu")
        options(phone)
        phone.keys(f"{j.DOWN}:300,{j.OK}:3000")                       # New terminal
        phone.expect("2/2", absent=("Reboot", "WiFi"), timeout=12)
        menus = ("for p in $(pgrep -x flip-menu); do ps -o comm= -p $(ps -o ppid= -p $p); done | grep -vcx flip-menu")
        if phone.ssh(menus + " || true").strip() != "1":                # (whiptail runs in a $( ) subshell of it)
            raise j.JourneyError("the second terminal opened the text menu too")
        phone.steps.append("New terminal: a shell (one flip-menu on the phone)")
        options(phone)
        phone.keys(f"{j.UP}:300,{j.OK}:1500")                         # back to terminal 1
        phone.expect("1/2", "Reboot")
        phone.steps.append("terminal 1: the text menu as it was")
    finally:
        phone.ssh(f"rm -f {NO_GUI}; pkill -x flipterm || true")
    phone.expect("Menu", absent=("Reboot",), timeout=30)
    if not phone.ssh("pgrep -x flip-ui || true").strip() or phone.ssh("pgrep -x flipterm || true").strip():
        raise j.JourneyError("the GUI did not come back alone")
    phone.steps.append("no-gui removed, the terminal ended: the GUI is back, no flipterm left")
