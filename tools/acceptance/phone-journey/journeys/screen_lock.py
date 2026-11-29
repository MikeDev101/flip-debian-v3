"""The phone lock on the phone, with a synthetic PIN that is removed again: set in Settings > Security > Screen lock,
locked by closing and opening the lid, a wrong PIN refused, the PIN unlocks, a wrong current PIN does not remove
the lock, the right one does. Runs only when no lock is set. The lock screen's left key (Emergency) is never
pressed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

MENU_SETTINGS, SECURITY_ROW = j.digit("6"), 8
PIN, WRONG = "1234", "0000"                                        # synthetic, public: never a real lock code
STORE = "/var/lib/flip/lock"
LEFT = f"if this stopped with the lock set: unlock with {PIN}, then Settings > Security > Screen lock > None"


def typed(code):
    return ",".join(f"{j.digit(c)}:300" for c in code) + f",{j.OK}:2000"


def credentials(phone):
    """Files of the lock store other than the failure counter (names are fixed, not secret)."""
    return [name for name in phone.files(STORE) if name != "failures"]


def security(phone):
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000," + ",".join([f"{j.DOWN}:250"] * SECURITY_ROW))
    phone.expect_focus("Security")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Security", "Screen lock", "SIM card lock")


def run(phone):
    if credentials(phone):
        raise j.JourneyError("a screen lock is set on the phone; this journey only runs without one")
    security(phone)
    phone.expect_focus("Screen lock", "None")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Screen lock", "None", "PIN", "Password", "Select")
    phone.publish("choice", "Screen lock: None, PIN, Password")
    phone.keys(f"{j.DOWN}:500")
    phone.expect_focus("PIN")
    try:
        phone.keys(f"{j.OK}:2000")
        phone.expect("New PIN", "Back")
        phone.publish("new-pin", "New PIN")
        phone.keys(typed(PIN))
        phone.expect("Confirm PIN", "Back")
        phone.keys(typed(PIN))
        phone.expect("Security", "Screen lock", "PIN")
        phone.publish("set", "Security says PIN")
        phone.expect_focus("Screen lock", "PIN")
        if not credentials(phone):
            raise j.JourneyError("Security says PIN but the lock store holds no credential")
        phone.steps.append("the lock store holds a credential")

        phone.lid(True, 3); phone.lid(False, 2.5)
        phone.expect("Lock code", "Emergency", absent=("Security",))
        phone.publish("locked", "The lid closed and opened: locked")
        phone.keys(typed(WRONG))
        phone.expect("Lock code", "Wrong PIN", absent=("Security",))
        phone.publish("wrong-pin", "A wrong PIN")
        phone.keys(typed(PIN))
        phone.expect("Security", "Screen lock", absent=("Lock code",))
        phone.steps.append("the lid locked it, a wrong PIN kept it locked, the PIN opened it")

        phone.keys(f"{j.OK}:2000")
        phone.expect("Screen lock", "None", "PIN", "Password")
        phone.keys(f"{j.UP}:500")
        phone.expect_focus("None")
        phone.keys(f"{j.OK}:2000")
        phone.expect("Current PIN", "Back")
        phone.keys(typed(WRONG))
        if not credentials(phone):
            raise j.JourneyError("a wrong current PIN removed the lock")
        phone.steps.append("a wrong current PIN did not remove the lock")
        phone.expect("Current PIN")
        phone.publish("current-wrong", "Removing the lock with a wrong current PIN: said, the page stays")
        phone.keys(typed(PIN))
        phone.expect("Security", "Screen lock", "None")
        phone.publish("removed", "Removed with the right PIN")
        phone.expect_focus("Screen lock", "None")
        if credentials(phone):
            raise j.JourneyError("Security says None but the lock store still holds a credential")
        phone.steps.append("the lock store holds no credential again")
        phone.lid(True, 3); phone.lid(False, 2.5)       # and the lid no longer locks
        phone.expect("Security", absent=("Lock code",))
    except j.JourneyError as problem:
        raise j.JourneyError(f"{problem} ({LEFT})") from None
