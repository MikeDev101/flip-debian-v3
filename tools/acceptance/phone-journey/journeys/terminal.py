"""The Terminal on the phone, an app of the GUI (docs/ui/terminal.md): open it from the Menu, run a command, open a
second terminal from Options and run another, switch back and find the first as it was; Keys › Ctrl-L clears the
screen; Zoom in and Zoom out reach both shells (their size read on the phone); Back to Home and Terminal again finds
both still running; Close terminal asks (Cancel first, then Close) and closes only that one; `exit` in the last one
returns to the Menu and leaves no shell. The text size setting is put back as it was. Runs only when the GUI holds no
terminal (they could hold someone's work)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

SETTING = "/etc/flip/terminal_text_size"
# each terminal's shell: the child of its login. The GUI (not root since step 3, privileges.md) hands the login to
# flip-hookd, which runs it as root on the terminal's pty: its parent is flip-hookd (flipterm's logins are flipterm's)
SHELLS = ("for l in $(pgrep -x login); do [ \"$(cat /proc/$(cut -d' ' -f4 /proc/$l/stat)/comm 2>/dev/null)\" = flip-hookd ] "
          "&& pgrep -P $l | head -1; done")
SIZES = f"for s in $({SHELLS}); do stty -F $(readlink /proc/$s/fd/0) size; done"
HOMES = f"for s in $({SHELLS}); do readlink /proc/$s/cwd; done"
STAR = 522
LETTERS = {c: d for d, letters in enumerate(("", "", "abc", "def", "ghi", "jkl", "mno", "pqrs", "tuv", "wxyz")) for c in letters}


def tap(phone, character, times=1):
    key = j.digit(str(LETTERS[character]))
    if times == 1:
        phone.keys(f"{key}:250")
    else:
        phone.burst(key, times, 0.25)


def lines(phone, command):
    return [s.strip() for s in phone.ssh(command + " || true").split("\n") if s.strip()]


def option(phone, name):
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Keys")
    phone.focus_option(name)
    phone.keys(f"{j.OK}:1500")


def run(phone):
    if lines(phone, SHELLS):
        raise j.JourneyError("the GUI holds terminals already; this journey only runs when it holds none")
    setting_before = phone.ssh(f"cat {SETTING} 2>/dev/null || true").strip()
    try:
        phone.open_app("Terminal")
        phone.expect("Terminal", "Options", "Enter", "Back", absent=("Debian",), timeout=12)
        if lines(phone, HOMES) != ["/root"]:
            raise j.JourneyError("the terminal's shell did not start in the home folder")
        tap(phone, "i", 3); tap(phone, "d")                       # id
        phone.keys(f"{j.OK}:1500")
        phone.expect("gid")
        phone.publish("open", "Terminal in the GUI: its soft keys and title")
        phone.steps.append("Terminal opens at home under the GUI's bars and ran id")

        option(phone, "New terminal")
        phone.expect("Terminal 2/2", absent=("gid",), timeout=12)
        tap(phone, "w"); phone.keys(f"{j.OK}:1500")
        phone.expect("USER", "Terminal 2/2")
        phone.steps.append("New terminal: a shell of its own; it ran w")

        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Keys", "Close terminal")
        phone.publish("options", "Options with two terminals")
        phone.keys(f"{j.OK}:1500")                               # the first row: terminal 1
        phone.expect("gid", "Terminal 1/2", absent=("USER",))
        phone.steps.append("Options › 1: terminal 1 as it was")

        option(phone, "Keys")
        phone.expect("Options", "Tab", "Esc", "Ctrl-C")
        phone.publish("keys", "Keys: what the keypad lacks")
        phone.keys(",".join([f"{j.DOWN}:250"] * 7) + f",{j.OK}:1500")   # the eighth: Ctrl-L (OCR reads it poorly)
        phone.expect("Terminal 1/2", absent=("gid",))
        phone.steps.append("Keys › Ctrl-L cleared the screen")

        # Symbols: `cat>x` with > from the table, then ¡ and € (page two), Enter, Keys › Ctrl-D: the file holds them
        phone.ssh("rm -f /root/x")
        tap(phone, "c", 3); phone.keys("0:1100"); tap(phone, "a"); tap(phone, "t")
        phone.keys(f"{STAR}:1500")
        phone.expect("Symbols")
        phone.publish("symbols", "Symbols: stock's table, * in the Terminal")
        phone.keys(",".join([f"{j.DOWN}:250"] * 4 + [f"{j.RIGHT}:250"] * 4) + f",{j.OK}:1200")      # >
        tap(phone, "x", 2); phone.keys(f"0:1100,{j.OK}:1200")
        phone.keys(f"{STAR}:1500," + ",".join([f"{j.DOWN}:250"] * 3 + [f"{j.RIGHT}:250"]) + f",{j.OK}:1200")   # ¡
        phone.keys(f"{STAR}:1500,{STAR}:800," + ",".join([f"{j.DOWN}:250"] * 3 + [f"{j.RIGHT}:250"] * 4) + f",{j.OK}:1200")  # €
        phone.keys(f"{j.OK}:1000")
        option(phone, "Keys")
        phone.keys(",".join([f"{j.DOWN}:250"] * 5) + f",{j.OK}:1500")          # Ctrl-D ends cat
        got = phone.ssh("od -An -tx1 /root/x 2>/dev/null; rm -f /root/x").split()
        if got != ["c2", "a1", "e2", "82", "ac", "0a"]:
            raise j.JourneyError(f"the symbols reached the shell as {got}, not ¡ € and a new line")
        phone.steps.append("Symbols › > ¡ € typed into a shell: cat wrote exactly c2 a1 e2 82 ac 0a")

        option(phone, "Zoom in")
        if lines(phone, SIZES) != ["12 24", "12 24"]:
            raise j.JourneyError(f"after Zoom in the shells are {lines(phone, SIZES)}, not 12 24")
        option(phone, "Zoom out"); option(phone, "Zoom out")
        if lines(phone, SIZES) != ["20 40", "20 40"]:
            raise j.JourneyError(f"after Zoom out twice the shells are {lines(phone, SIZES)}, not 20 40")
        phone.expect("Terminal 1/2", "Enter", absent=("Keys",))       # the terminal, not the Options it came from
        phone.publish("small", "Zoomed out: 40 columns")
        option(phone, "Zoom in")
        if lines(phone, SIZES) != ["15 30", "15 30"]:
            raise j.JourneyError(f"back at Medium the shells are {lines(phone, SIZES)}, not 15 30")
        phone.steps.append("Zoom in 12x24, Zoom out twice 20x40, Zoom in 15x30: both shells, on the phone")

        phone.keys(f"{j.RIGHT_SOFT}:2000")                        # Back: the terminals live on
        phone.expect("Menu", absent=("Terminal 1/2",), timeout=10)
        if len(lines(phone, SHELLS)) != 2:
            raise j.JourneyError("after Back the two shells are not both running")
        phone.home()
        phone.open_app("Terminal")
        phone.expect("Terminal 1/2", timeout=12)
        phone.steps.append("Back to the Menu and Terminal again: terminal 1 of 2, both shells running")

        option(phone, "Close terminal")
        phone.expect("Close terminal?", "Close", "Cancel")
        phone.publish("close", "Close terminal asks")
        phone.keys(f"{j.RIGHT_SOFT}:1500")                        # Cancel
        if len(lines(phone, SHELLS)) != 2:
            raise j.JourneyError("Cancel closed a terminal")
        option(phone, "Close terminal")
        phone.expect("Close terminal?")
        phone.keys(f"{j.LEFT_SOFT}:2000")                         # Close
        phone.expect("Terminal", "abc")            # (no "1/2" check on the screen: a shell's output can read like it)
        if len(lines(phone, SHELLS)) != 1:
            raise j.JourneyError("Close did not leave exactly one shell")
        phone.steps.append("Close terminal: Cancel kept it, Close closed one")

        tap(phone, "e", 2); tap(phone, "x", 2); tap(phone, "i", 3); tap(phone, "t")    # exit
        phone.keys(f"{j.OK}:4000")
        phone.expect("Menu", absent=("Enter",), timeout=12)
        if lines(phone, SHELLS):
            raise j.JourneyError("exit in the last terminal left a shell")
        phone.steps.append("exit in the last terminal: back to the Menu, no shell left")
        phone.home()
    finally:                                                     # its own terminals (none ran before it)
        phone.ssh("for l in $(pgrep -P $(pidof flip-ui) -x login); do kill -HUP $l; done; true")
        phone.ssh(f"printf '%s\\n' {setting_before} > {SETTING}" if setting_before else f"rm -f {SETTING}")
