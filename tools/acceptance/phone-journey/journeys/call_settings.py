"""Settings > Call settings on the phone, with the real network: what the screen shows is checked against
what the radio adapter answers (AT+FLIPSS over ssh), before and after each change, and every change is put back.
- Call forwarding: the four rows read from the network in turn. If the network refuses, the screen must show
  "Network or SIM card error" and the journey ends there (a result, recorded: this carrier answers no call settings
  over this path).
- When unreachable (only this reason is changed: "When unanswered" usually carries the line's voicemail): if Off,
  Turn on with the SIM's voicemail number, checked on, then Turn off, checked off; if On, Update with its own number.
- Call waiting: flipped on the screen, checked, flipped back, checked.
No number is printed or published (the rows show numbers: nothing is published). Silent."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import re
import time

import journey as j

CALL_SETTINGS = f"{j.OK}:1500,{j.digit('6')}:400,{j.OK}:1500," + ",".join([f"{j.DOWN}:150"] * 11) + f",{j.OK}:1500"


def network(phone, query):
    """The adapter's answer to one AT+FLIPSS query (a status, never printed)."""
    out = phone.ssh(f"printf 'AT+FLIPSS=%s\\n' '{query}' | timeout 80 flip-modemd -c- 2>&1; true", timeout=100)
    if "OK" not in out.split():
        return None
    return out


def forwarding(phone, reason):
    out = network(phone, f"cf?{reason}")
    if out is None:
        return None
    m = re.search(rf"\+FLIPSS: cf,{reason},(\d+),(\d+),(\d+),([+0-9]*)", out)
    return (int(m.group(1)) == 1, m.group(4)) if m else (False, "")


def waiting(phone):
    out = network(phone, "cw?")
    m = out and re.search(r"\+FLIPSS: cw,(\d)", out)
    return None if not m else m.group(1) == "1"


def type_number(phone, number):
    phone.keys(",".join([f"{j.RIGHT_SOFT}:80"] * 45))            # Erase whatever the field holds
    phone.keys(",".join(f"{j.digit(c)}:150" for c in number if c.isdigit()))


def run(phone):
    phone.home()
    with phone.silent():
        phone.keys(CALL_SETTINGS)
        phone.expect("Call settings", "Speed dial", "Call forwarding", "Additional settings")
        phone.publish("call-settings", "Call settings")
        phone.focus_option("Call forwarding")                       # by name: the rows above it change
        phone.keys(f"{j.OK}:1500")
        deadline = time.monotonic() + 200
        while True:
            text = j.read(phone.screen())
            if "error" in text.lower() or "Reading" not in text:
                break
            if time.monotonic() > deadline:
                raise j.JourneyError("Call forwarding still reading after 200 s")
            time.sleep(3)
        unreachable = forwarding(phone, 3)
        if unreachable is None:
            phone.expect("Network or SIM card error")
            phone.steps.append("the network refuses call forwarding over this path: the screen shows stock's error")
        else:
            phone.expect("Always forward", "When unreachable")
            phone.steps.append("forwarding read from the network: the four rows, as the adapter answers")
            was_on, was_number = unreachable
            phone.keys(",".join([f"{j.DOWN}:200"] * 3) + f",{j.OK}:1500")
            phone.expect("When unreachable", "Number")
            if was_on:
                phone.keys(f"{j.OK}:300")                           # Update with its own number
                phone.expect("Updating", timeout=10)
                phone.expect("Call forwarding", timeout=120)
                if forwarding(phone, 3) != unreachable:
                    raise j.JourneyError("Update changed When unreachable")
                phone.steps.append("When unreachable was on: Update with its own number kept it")
            else:
                voicemail = phone.ssh("flip-voicemail-number 2>/dev/null; true").strip()
                if not voicemail:
                    raise j.JourneyError("no voicemail number to forward to")
                type_number(phone, voicemail)
                phone.keys(f"{j.OK}:300")                           # Turn on
                phone.expect("Updating", timeout=10)
                phone.expect("Call forwarding", timeout=120)
                state = forwarding(phone, 3)
                if not state or not state[0]:
                    raise j.JourneyError("Turn on did not turn When unreachable on")
                phone.steps.append("When unreachable: Turn on with the voicemail number, the network says on")
                time.sleep(4)
                phone.keys(",".join([f"{j.DOWN}:200"] * 3) + f",{j.OK}:1500")
                phone.expect("When unreachable", "Turn off")
                phone.keys(f"{j.LEFT_SOFT}:300")                    # Turn off
                phone.expect("Call forwarding", timeout=120)
                if forwarding(phone, 3) != (False, ""):
                    raise j.JourneyError("Turn off did not turn When unreachable off")
                phone.steps.append("Turn off: the network says off again (as it was)")
        phone.home()
        before = waiting(phone)
        if before is None:
            phone.steps.append("call waiting: the network refuses the query")
            return
        phone.keys(CALL_SETTINGS)
        phone.focus_option("Additional settings")
        phone.keys(f"{j.OK}:2000")
        phone.expect("Call waiting", timeout=120)
        phone.expect_focus("Call waiting", timeout=120)
        time.sleep(3)
        phone.keys(f"{j.OK}:500")
        deadline = time.monotonic() + 120
        while waiting(phone) == before:
            if time.monotonic() > deadline:
                raise j.JourneyError("flipping Call waiting did not change it on the network")
            time.sleep(5)
        phone.keys(f"{j.OK}:500")
        deadline = time.monotonic() + 120
        while waiting(phone) != before:
            if time.monotonic() > deadline:
                raise j.JourneyError("Call waiting was not put back")
            time.sleep(5)
        phone.steps.append("Call waiting flipped on the network and put back")
        phone.home()
