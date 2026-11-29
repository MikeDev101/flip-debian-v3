"""A live speed-dial call: a contact "Test" with the far end's number (typed from its private file,
never printed) is made in Contacts; Settings > Call settings > Speed dial gives it key 9 (only when 9 is free: the
person's keys are read with `flip-contacts speed` and left alone; an occupied tile opens Options, not the contact
list, and the journey stops there with nothing changed); holding 9 on Home calls it; the far end answers and the call
connects; the far end hangs up. Then, whatever happened: key 9 is removed (Options > Remove), the contact deleted, the
call's row deleted through Call history; the speed-dial keys, the contacts and the call log are as they were. Silent;
needs tools/telephony/far-end."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import subprocess

import journey as j
from journeys import call_audio, contacts

KEY = 9
NUMBER_FILE = pathlib.Path.home() / ".local/share/flip-far-end/voice-number"


def speed(phone):
    return [tuple(line.split("\t")) for line in phone.ssh("flip-contacts speed").splitlines() if line.strip()]


def mine(phone):
    """The id of this journey's contact "Test", or None."""
    for row in phone.ssh("flip-contacts list").splitlines():
        fields = row.split("\t")
        if len(fields) >= 2 and fields[1].lstrip("*") == "Test":
            return fields[0]
    return None


def speed_grid(phone):
    """Settings > Call settings > Speed dial, the focus moved from key 2 to key 9 (three columns: down, down, right)."""
    phone.open_app("Settings")
    phone.keys(",".join(f"{j.digit(c)}:300" for c in "225") + f",{j.digit('5')}:1200")   # "call" typed: Call settings
    phone.expect("Call settings")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Call settings", "Speed dial")
    phone.focus_option("Speed dial")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Speed dial", "Select")
    phone.keys(f"{j.DOWN}:400,{j.DOWN}:400,{j.RIGHT}:600")


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    far_number = "".join(c for c in NUMBER_FILE.read_text() if c.isdigit())[-10:]
    keys_before, count_before, calls_before = speed(phone), contacts.count(phone), phone.call_log()
    if any(k == str(KEY) for k, _, _ in keys_before):
        raise j.JourneyError(f"speed-dial key {KEY} is the person's: left alone")
    if mine(phone):
        raise j.JourneyError("a contact named Test exists already: left alone (this journey makes its own)")
    failed = None
    try:
        with phone.silent():
            body(phone, far_number, count_before, keys_before)
    except Exception as error:
        failed = error
    try:
        cleanup(phone, keys_before, count_before, calls_before)
    except Exception as error:                                       # both are reported: the cause is the body's
        if failed:
            raise j.JourneyError(f"{failed}; then the clean-up failed too: {error}") from failed
        raise
    if failed:
        raise failed
    phone.home()


def body(phone, far_number, count_before, keys_before):
    phone.home()
    phone.keys(f"{contacts.CONTACTS_KEY}:2000,{j.LEFT_SOFT}:1200")
    phone.expect("Options", "New", "Import", "Export")
    phone.keys(f"{j.OK}:2000")
    phone.expect("New contact", "Name", "Number", "Save")
    phone.keys(contacts.NAME + f",{j.DOWN}:800," + contacts.digits(far_number) + f",{j.OK}:400")
    phone.expect("Contact saved", "Test", timeout=5)
    ident = mine(phone)
    if not ident or contacts.count(phone) != count_before + 1:
        raise j.JourneyError("Contact saved, but the store does not hold this journey's contact")
    phone.steps.append("a contact Test with the far end's number (typed, not printed)")

    speed_grid(phone)
    phone.keys(f"{j.OK}:1500")
    phone.expect("Assign speed dial")                               # an empty key: the contacts to choose from
    phone.keys(contacts.NAME)
    phone.expect("Assign speed dial", "Test", timeout=5)
    phone.keys(f"{j.OK}:1500")
    phone.expect("Speed dial", "Test")
    added = [k for k in speed(phone) if k not in keys_before]
    if added != [(str(KEY), ident, "0")]:
        raise j.JourneyError(f"the store's speed-dial keys did not gain key {KEY} for this contact only")
    phone.steps.append(f"Speed dial: key {KEY} given to Test (the store too)")

    phone.home()
    far = subprocess.Popen([sys.executable, str(j.VOICE), "answer", "--wait", "60", "--hold", "6"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        phone.hold(j.digit(str(KEY)), 1.2)
        phone.expect("Test", "End", timeout=15)                     # the call screen names the contact
        out, _ = far.communicate(timeout=120)
    finally:
        if far.poll() is None:
            far.kill()
    try:
        result = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise j.JourneyError("the far end gave no report")
    if result.get("result") != "connected":
        raise j.JourneyError(f"the far end did not answer the speed-dial call ({result.get('result')!r})")
    phone.steps.append(f"holding {KEY} on Home called Test; the far end answered: connected")
    newest = phone.ssh("flip-call-log list-ui 0 2>/dev/null | head -1").split("\t")
    # id, direction, status, date, peer, duration (flip-call-log list-ui)
    if len(newest) < 5 or newest[1] != "outgoing" or "".join(c for c in newest[4] if c.isdigit())[-10:] != far_number:
        raise j.JourneyError("the newest call in the log is not this call to the far end")
    phone.steps.append("the call log's newest row is this call (compared by digits, not printed)")


def cleanup(phone, keys_before, count_before, calls_before):
    phone.home()
    if any(k == str(KEY) for k, _, _ in speed(phone)) and not any(k == str(KEY) for k, _, _ in keys_before):
        speed_grid(phone)
        phone.keys(f"{j.OK}:1500")                                   # key 9 is taken now: its Options
        phone.expect("Options", "Change", "Remove")
        phone.focus_option("Remove")
        phone.keys(f"{j.OK}:1500")
        phone.expect("Remove speed dial?", "Test")
        phone.keys(f"{j.LEFT_SOFT}:1200")
    if mine(phone):
        phone.home()
        phone.keys(f"{contacts.CONTACTS_KEY}:2000," + contacts.NAME)
        phone.expect("Contacts", "Test", "Open")
        phone.keys(f"{j.OK}:2000")
        phone.expect("Contact", "Test")
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Share", "Edit")                     # Delete is below the fold
        phone.focus_option("Delete", limit=15)
        phone.keys(f"{j.OK}:1500")
        phone.expect("Delete contact?", "Test")
        phone.keys(f"{j.LEFT_SOFT}:1500")
    call_audio.remove(phone, calls_before)
    if speed(phone) != keys_before or contacts.count(phone) != count_before:
        raise j.JourneyError("the speed-dial keys or the contacts are not what they were before the journey")
    phone.steps.append("key 9 removed, the contact deleted, the call's row deleted: all as before")
