"""Voicemail waiting on the phone (stock NotificationMgr.updateMwi). The count the radio adapter keeps
(/var/lib/flip/radio/voicemail, written as the adapter writes it, and its journal line "+FLIPVOICEMAIL: n") is set
to 2, then to waiting-without-count (-1), and the real screen is read: the status-bar icon (a pixel check: the bar
differs from the bar with none), the Notifications row "New voicemail (2)" / "New voicemail" with "Dial ..." under
it, Clear all hides it until the count changes. Open is not pressed (it would call voicemail). The count is put back
as it was. Not proven here: a live indication from the network (a message left on the line), ROADMAP 17. Silent;
nothing published (the row shows the voicemail number)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

STORE = "/var/lib/flip/radio/voicemail"


def set_count(phone, count):
    # as the adapter writes it (flip_write_file as aid_radio, 0640): the interface reads it through that group
    phone.ssh(f"printf '{count}\\n' > {STORE}.journey && chown aid_radio:aid_radio {STORE}.journey && "
              f"chmod 0640 {STORE}.journey && mv {STORE}.journey {STORE}; "
              f"printf '%s +FLIPVOICEMAIL: {count}\\n' \"$(date +%s)\" >> /run/flip-modem.events")
    time.sleep(2)


def status_bar(phone):
    """The right side of the status bar (the icons), not the clock on the left, which moves with the minute."""
    image = phone.screen()
    return image.crop((image.width // 2, 0, image.width, 18)).tobytes()


def run(phone):
    existed = phone.ssh(f"test -e {STORE} && echo y; true").strip() == "y"
    saved = phone.ssh(f"cat {STORE} 2>/dev/null; true").strip()
    if saved not in ("", "0"):
        raise j.JourneyError("a voicemail is waiting on this line: the journey starts from none")
    try:
        phone.home()
        set_count(phone, 0)
        phone.home()
        none = status_bar(phone)
        for count, title in ((2, "New voicemail (2)"), (-1, "New voicemail")):
            set_count(phone, count)
            phone.home()
            if status_bar(phone) == none:
                raise j.JourneyError(f"count {count}: the status bar did not change (no voicemail icon)")
            phone.keys(f"{j.LEFT_SOFT}:1500")
            phone.expect("Notifications", title, "Dial", timeout=8)
            phone.steps.append(f"count {count}: the status-bar icon, the row \"{title}\" with Dial under it")
        phone.keys(f"{j.LEFT_SOFT}:1500")                              # Clear all
        phone.home()
        phone.keys(f"{j.LEFT_SOFT}:1500")
        phone.expect(absent=("New voicemail",), timeout=6)
        set_count(phone, 3)                                           # a new count: shown again
        phone.home()
        phone.keys(f"{j.LEFT_SOFT}:1500")
        phone.expect("New voicemail (3)", timeout=8)
        phone.steps.append("Clear all hid it; a new count showed it again")
        set_count(phone, 0)
        phone.home()
        if status_bar(phone) != none:
            time.sleep(2)
            if status_bar(phone) != none:
                raise j.JourneyError("count 0: the icon stayed")
        phone.keys(f"{j.LEFT_SOFT}:1500")
        phone.expect(absent=("New voicemail",), timeout=6)
        phone.steps.append("count 0: the icon and the row gone")
    finally:
        if existed:
            set_count(phone, saved or 0)
        else:                                                         # as before: none written yet by the radio
            phone.ssh(f"rm -f {STORE}; printf '%s +FLIPVOICEMAIL: 0\\n' \"$(date +%s)\" >> /run/flip-modem.events")
        phone.home()
