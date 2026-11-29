"""The callback modes' screen on the phone: what the radio adapter publishes when the modem enters a mode
(/run/flip-device/<mode>, <mode>-ends and its journal line "+FLIP<MODE>: entered") is written here as the adapter
writes it, for the emergency-call mode and then OP12's SMS one, and the real screen is driven with the real keys:
the notice when it begins, the Notifications row first in the list with its countdown, Open asks stock's question,
Cancel keeps the mode, Exit sends the real request through flip-modemd (the modem is not in the mode, so it is
answered and nothing changes: the toast is checked). Afterwards the published state is put back ("exited").
Not proven here: the modem entering a mode, which takes an emergency call or text (never made in a test), and the
adapter's own timer, which the host tests run (tools/telephony/emergency/patches). Silent; nothing published (the
screens are 470-477 in docs/ui). Last, both modes at once: the row moved to keeps the focus through the rebuilds."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

MODES = (("ecbm", "ECBM", "Emergency Callback Mode", "Emergency Callback"),
         ("scbm", "SCBM", "SMS Callback Mode", "Emergency SMS Callback"))


def publish(phone, flag, word, on):
    ends = int(time.time()) + 299 if on else 0
    phone.ssh(f"printf '{1 if on else 0}\\n' > /run/flip-device/{flag}; printf '{ends}\\n' > /run/flip-device/{flag}-ends; "
              f"printf '%s +FLIP{word}: {'entered' if on else 'exited'}\\n' \"$(date +%s)\" >> /run/flip-modem.events")


def one(phone, flag, word, title, words):
    phone.home()
    publish(phone, flag, word, True)
    phone.expect("Callback mode", "Entered", timeout=8)
    phone.steps.append(f"{flag}: the notice when it begins")
    phone.keys(f"{j.BACK}:1000")                                       # dismissed: the row stays
    phone.keys(f"{j.LEFT_SOFT}:1500")                                  # Home's Notifications
    phone.expect("Notifications", title.split()[0], timeout=8)
    phone.expect_focus(title.split()[0])
    phone.steps.append(f"{flag}: the row first in Notifications, with its countdown")
    phone.keys(f"{j.OK}:1500")
    phone.expect(words.split()[0], "exit now", "Exit", "Cancel", timeout=8)
    phone.keys(f"{j.RIGHT_SOFT}:1200")                                 # Cancel: nothing sent, the row stays
    phone.expect("Notifications", title.split()[0], timeout=8)
    phone.keys(f"{j.OK}:1500")
    phone.expect("exit now", "Exit", timeout=8)
    phone.keys(f"{j.OK}:300")                                          # Exit
    phone.expect_brief("Exiting", 5)
    phone.steps.append(f"{flag}: Exit asked the radio (the toast); Cancel had kept it")
    publish(phone, flag, word, False)
    time.sleep(2)
    phone.home()
    phone.keys(f"{j.LEFT_SOFT}:1500")
    phone.expect("Notifications", absent=(title,), timeout=8)
    phone.steps.append(f"{flag}: ended: its row gone")
    phone.home()


def both(phone):
    """Both modes at once: two rows, rebuilt every second for the countdowns; the row the reader moved to stays
    focused (2026-11-28: every rebuild put the focus back on the first row)."""
    phone.home()
    for flag, word, _, _ in MODES:
        publish(phone, flag, word, True)
    time.sleep(2)
    phone.keys(f"{j.BACK}:1000,{j.BACK}:1000")                         # the notices
    phone.home()
    phone.keys(f"{j.LEFT_SOFT}:1500")
    phone.expect("Notifications", "Emergency Callback", "SMS Callback", timeout=8)
    phone.expect_focus("Emergency")
    phone.keys(f"{j.DOWN}:500")
    phone.expect_focus("SMS")
    time.sleep(4)                                                      # four rebuilds
    phone.expect_focus("SMS")
    phone.steps.append("both modes: the second row stays focused through the countdown's rebuilds")
    for flag, word, _, _ in MODES:
        publish(phone, flag, word, False)
    time.sleep(2)
    phone.home()


def run(phone):
    try:
        with phone.silent():
            for flag, word, title, words in MODES:
                one(phone, flag, word, title, words)
            both(phone)
    finally:
        for flag, word, _, _ in MODES:
            phone.ssh(f"[ \"$(cat /run/flip-device/{flag} 2>/dev/null)\" = 0 ] || {{ printf '0\\n' > /run/flip-device/{flag}; "
                      f"printf '0\\n' > /run/flip-device/{flag}-ends; }}; true")
        phone.home()
