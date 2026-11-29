"""An emergency alert's page on the phone looks urgent: its title bar is the alert red, the pages around it are
not. No alert is received for this (that would sound the alert tone): the journey puts one alert that is already
read into the phone's empty alert history (a record as the receiver writes them, marked as a test in its text),
opens it from Settings > Notifications > Emergency alerts > Alert history, measures the title bar on the phone's
own screen, reads it through with Down (four quick presses, timed on the phone, must show exactly what four slow
ones show: each press a full step), deletes the alert through the history's Options and leaves the store as it
was. It refuses to run when the phone's history holds any alert."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import base64
import json
import time

import journey as j

MENU_SETTINGS = j.digit("6")
STORE = "/var/lib/flip/alerts/alerts.jsonl"
TEXT = "Journey test. This is not a real alert. " + " ".join(
    f"Line {n} of the test text goes on so that the alert is longer than its page." for n in range(1, 13))
RED, PLAIN = (0xb4, 0x23, 0x18), (0x16, 0x1b, 0x23)             # build/gui/shell.c TITLE_WARNING_HEX, TITLE_BAR_HEX
BAR = (4, 20)                                                    # a pixel of the title bar, left of the title
TEXT_AREA = (0, 40, 240, 290)                                    # between the title bar and the softkeys


def text_area(phone):
    """What the page shows between title and softkeys, as bytes (the status bar's clock is outside it)."""
    return phone.screen().convert("RGB").crop(TEXT_AREA).tobytes()


def alerts(phone):
    return [row for row in phone.ssh("flip-alert list-ui").splitlines() if row.strip()]


def bar(phone):
    return j.Image.open(phone.last).convert("RGB").getpixel(BAR)


def run(phone):
    if alerts(phone):
        raise j.JourneyError("the phone's alert history is not empty; this journey only runs on an empty one")
    had_file = phone.ssh(f"[ -e {STORE} ] && echo yes; true").strip() == "yes"
    record = json.dumps({"received": int(time.time()), "serial": 1, "msg_id": 4371, "language": "en", "text": TEXT,
                         "category": "cmas_alert_extreme", "read": True}, sort_keys=True)
    # under the store's own lock, as the receiver writes it (base64: the record's quotes never meet the shell)
    blob = base64.b64encode((record + "\n").encode()).decode()
    # 0660 group radio, as the receiver leaves it (shared with the GUI, which reads and deletes; privileges.md step 3)
    phone.ssh(f"umask 007; flock /var/lib/flip/alerts/alerts.lock sh -c 'echo {blob} | base64 -d > {STORE} && "
              f"chgrp 1001 {STORE} && chmod 0660 {STORE}'")
    try:
        if len(alerts(phone)) != 1:
            raise j.JourneyError("the test alert is not in the phone's history")
        phone.home()
        phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000")
        phone.expect("Settings", "Open", "Back")
        phone.focus_option("Notifications")
        phone.keys(f"{j.OK}:2000")
        phone.expect("Notifications", "Emergency alerts", "Message previews")
        phone.focus_option("Emergency alerts")
        phone.keys(f"{j.OK}:2000")
        phone.expect("Emergency alerts", "Extreme alerts", "Back")     # its switches; no OK is pressed on them
        phone.focus_option("Alert history", limit=14)                  # the last row, below the switches
        phone.keys(f"{j.OK}:2500")
        phone.expect("Alert history", "Extreme alert", "Open", "Back")
        if bar(phone) != PLAIN:
            raise j.JourneyError(f"the history list's title bar is not the ordinary one: {bar(phone)}")
        phone.keys(f"{j.OK}:2500")
        phone.expect("Emergency alert", "Extreme alert", "Journey test", "not a real alert", "OK")
        if bar(phone) != RED:
            raise j.JourneyError(f"the alert's title bar is not the alert red: {bar(phone)}")
        phone.steps.append("the alert's title bar is the alert red; the history list's is the ordinary bar")
        phone.publish("alert", "An emergency alert's page (a test record, read from the history)")

        # reading it through: four slow presses, back to the top, four quick ones (60 ms apart, timed on the phone)
        top = text_area(phone)
        phone.keys(f"{j.DOWN}:800,{j.DOWN}:800,{j.DOWN}:800,{j.DOWN}:1800")
        slow = text_area(phone)
        if slow == top:
            raise j.JourneyError("Down did not scroll the alert's text")
        phone.keys(",".join([f"{j.UP}:500"] * 7) + f",{j.UP}:1800")
        if text_area(phone) != top:
            raise j.JourneyError("Up did not bring the alert's text back to its top")
        phone.burst(j.DOWN, 4, 0.06)
        time.sleep(1.8)
        if text_area(phone) != slow:
            raise j.JourneyError("four quick presses of Down do not show what four slow ones show")
        phone.steps.append("four quick presses of Down scroll exactly as far as four slow ones; Up returns to the top")
        phone.keys(f"{j.OK}:1500")                                 # OK leaves the alert
        phone.expect("Alert history", "Extreme alert", "Options")
        if bar(phone) != PLAIN:
            raise j.JourneyError("the red bar stayed after the alert was left")
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Delete")
        phone.focus_option("Delete", unless=("all",))
        phone.keys(f"{j.OK}:1500")
        phone.expect("Delete alert?", "Cancel")
        phone.keys(f"{j.LEFT_SOFT}:2000")
        if alerts(phone):
            raise j.JourneyError("Delete was confirmed and the alert is still in the history")
        phone.steps.append("the test alert deleted through the history's Options: the history is empty again")
    finally:
        # Whatever happened: a history that holds nothing but this journey's record is emptied (under the lock), and
        # a store that had no history file has none again.
        left = phone.ssh(f"cat {STORE} 2>/dev/null; true").splitlines()
        if len(left) == 1 and TEXT in left[0]:
            phone.ssh(f"flock /var/lib/flip/alerts/alerts.lock sh -c ': > {STORE}'")
        if not alerts(phone) and not had_file:
            phone.ssh(f"[ -s {STORE} ] || rm -f {STORE}")
        phone.home()
    if alerts(phone):
        raise j.JourneyError("an alert is in the phone's history after the journey")
