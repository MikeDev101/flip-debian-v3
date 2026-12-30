"""First boot's pages on the phone (docs/ui/first-boot.md). The mark flip-firstboot leaves on a first
boot (/etc/flip/setup_pending = 1, the person's store) is written and the interface restarted, as on that boot: the
pages come over Home. This phone has a SIM, so the SIM page is skipped; the Date & time page shows only when the
network has not set the clock. Walked with the real keys: Minimal mode (Next: not taken), Wi-Fi (Set up opens the real Wi-Fi networks page, Back
returns), Next, Date & time if shown (Next), "Ready to go!" (Back to the page before, then Got it!). Checked: the mark
is 0 afterwards and Home is up; a second restart shows no setup page. Silent; Wi-Fi is not changed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

MARK = "/etc/flip/setup_pending"


def restart_ui(phone):
    phone.ssh("pkill -x flip-ui; true")
    time.sleep(6)                                                       # flip-session starts it again


def run(phone):
    if phone.ssh(f"cat {MARK} 2>/dev/null; true").strip() == "1":
        raise j.JourneyError("setup is pending already: this journey starts from a set-up phone")
    try:
        phone.ssh(f"printf '1\\n' > {MARK} && chown flip-ui:flip-ui {MARK}")
        restart_ui(phone)
        phone.expect("Minimal mode", "Turn on", "Next", timeout=25)
        phone.steps.append("setup pending, the interface restarted: the Minimal mode page first (a SIM is in: no SIM page)")
        phone.keys(f"{j.LEFT_SOFT}:1500")                               # Next: not taken
        phone.expect("Wi-Fi", "Set up", "Next", timeout=10)
        if phone.ssh("cat /etc/flip/minimal_mode 2>/dev/null; true").strip() == "1":
            raise j.JourneyError("Next turned Minimal mode on")
        phone.keys(f"{j.OK}:2500")                                      # Set up: the real Wi-Fi networks page
        phone.expect("Wi-Fi", absent=("Set up",), timeout=10)
        phone.steps.append("Set up opened the Wi-Fi networks page")
        phone.keys(f"{j.BACK}:1500")
        phone.expect("Set up", "Next", timeout=10)
        phone.keys(f"{j.LEFT_SOFT}:1500")                               # Next
        if phone.ssh("test -e /run/flip/nitz-last || echo none; true").strip() == "none":
            phone.expect("Date & time", "Next", timeout=10)
            phone.keys(f"{j.LEFT_SOFT}:1500")
            phone.steps.append("no network time: the Date & time page, Next")
        phone.expect("Ready to go", "Setup complete", "Got it", timeout=10)
        phone.keys(f"{j.RIGHT_SOFT}:1500")                              # Back: the page before
        phone.expect("Set up" if phone.ssh("test -e /run/flip/nitz-last && echo y; true").strip() else "Date & time",
                     "Next", timeout=10)
        phone.keys(f"{j.LEFT_SOFT}:1500")
        phone.expect("Ready to go", "Got it", timeout=10)
        phone.keys(f"{j.OK}:2000")                                      # Got it!
        phone.expect("Menu", absent=("Got it",), timeout=10)
        if phone.ssh(f"cat {MARK} 2>/dev/null; true").strip() != "0":
            raise j.JourneyError("Got it! did not clear the setup mark")
        phone.steps.append("Back went to the page before; Got it! cleared the mark, Home is up")
        restart_ui(phone)
        phone.expect("Menu", absent=("Set up", "Got it"), timeout=25)
        phone.steps.append("restarted again: no setup page")
    finally:
        phone.ssh(f"[ \"$(cat {MARK} 2>/dev/null)\" != 1 ] || printf '0\\n' > {MARK}; true")
        phone.home()
