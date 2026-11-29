"""Messages > Options > Settings on the phone (stock Messaging settings: Auto-retrieve, Roaming auto-retrieve).
With the phone silenced and no conversation with the far end: Auto-retrieve is turned off through the page (the
store's mms_auto_retrieve reads 0); the far end sends a picture (voice.py send-picture); the phone announces it at
arrival as "Multimedia message" and does not retrieve it (no image in the store after 40 s); its conversation's
message Options offer Download, which retrieves it ("Message received", the image in the store). Then, whatever
happened: Auto-retrieve is turned on again through the page (the file reads 1) and the far end's conversation is
deleted through Messages (the others unchanged). Needs tools/telephony/far-end. Nothing is published (the sender is
the far end's number)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j
from journeys import mms_heads_up, ringer


def settings_page(phone):
    """Messages, the focused conversation's Options, its last row (Settings): the page with its two switches."""
    phone.open_app("Messages")
    phone.expect("Messages", "Options")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "New")                                   # Settings, the last row, is below the fold
    phone.focus_option("Settings", limit=10)
    phone.keys(f"{j.OK}:1500")
    phone.expect("Settings", "Auto-retrieve", "Roaming auto-retrieve")


def auto_retrieve(phone, on):
    """Auto-retrieve set to ON through the page (OK on its row turns it over), read back from the store's setting."""
    want = "1" if on else "0"
    settings_page(phone)
    if (phone.ssh("cat /etc/flip/mms_auto_retrieve 2>/dev/null || echo 1").strip() or "1") != want:
        phone.keys(f"{j.OK}:1200")                                   # the first row, focused: Auto-retrieve
    if phone.ssh("cat /etc/flip/mms_auto_retrieve 2>/dev/null || echo 1").strip() != want:
        raise j.JourneyError(f"Auto-retrieve did not turn {'on' if on else 'off'}")
    phone.steps.append(f"Messages > Options > Settings: Auto-retrieve {'on' if on else 'off'} (the setting reads {want})")
    phone.home()


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    far = mms_heads_up.digits(mms_heads_up.NUMBER_FILE.read_text())[-10:]
    rows = phone.conversations()
    if not rows:
        raise j.JourneyError("Messages holds no conversation: its Options (with Settings) need one focused")
    if any(far in mms_heads_up.digits(field) for row in rows for field in row):
        raise j.JourneyError("the phone holds a conversation with the far end already: left alone")
    before, calls = [row[0] for row in rows], phone.call_log()
    try:
        with phone.silent():
            auto_retrieve(phone, False)
            body(phone, before)
    finally:
        try:
            auto_retrieve(phone, True)
        finally:
            ringer.leftovers(phone, before, calls)
            phone.steps.append("the far end's conversation deleted through Messages; the others unchanged")


def body(phone, before):
    phone.home()
    phone.watch_start(200)
    sent = j.far_end("send-picture").stdout.strip()
    if sent != "sent":
        raise j.JourneyError(f"the far end could not send the picture ({sent[:60]})")
    deadline, new = time.monotonic() + 180, []
    while not new:
        if time.monotonic() > deadline:
            raise j.JourneyError("no picture message reached the phone within 3 minutes")
        time.sleep(5)
        new = [row for row in phone.conversations() if row[0] not in before]
    time.sleep(40)                                                   # an automatic retrieval would be done by now
    message, parts = mms_heads_up.newest(phone, new[0][0])
    if not message or message[1] != "incoming" or any(p.startswith("image/") for p in parts):
        raise j.JourneyError("with Auto-retrieve off the picture was retrieved anyway (or is not an incoming message)")
    if not phone.watch_find("Multimedia message"):
        raise j.JourneyError("no heads-up \"Multimedia message\" at arrival")
    phone.steps.append("Auto-retrieve off: announced at arrival, \"Multimedia message\"; not retrieved after 40 s")

    phone.open_app("Messages")
    phone.expect("Messages", "Open")
    phone.keys(f"{j.OK}:2500")                                       # the newest conversation: the far end's
    phone.keys(f"{j.LEFT_SOFT}:1500")                                # its newest message's Options
    phone.expect("Options", "Call", absent=("Forward", "Copy text"))  # not retrieved: nothing of it to forward or copy
    phone.focus_option("Download", limit=12)                         # below the fold
    phone.watch_start(320)
    phone.keys(f"{j.OK}:1000")
    deadline = time.monotonic() + 300                                # flip-message download's own limit (300 s)
    while not any(p.startswith("image/") for p in parts):
        if time.monotonic() > deadline:
            raise j.JourneyError("Download did not retrieve the picture within 5 minutes")
        time.sleep(5)
        message, parts = mms_heads_up.newest(phone, new[0][0])
    if not phone.watch_find("Message received"):
        raise j.JourneyError("no \"Message received\" after Download")
    took = int(time.monotonic() - deadline + 300)
    phone.steps.append(f"the message's Options > Download: \"Message received\", the picture in the store ({took} s)")
    count = phone.ssh(f"flip-message threads-ui | awk -F'\\t' '$1==\"{new[0][0]}\"{{print $5}}'").count(",") + 1
    phone.steps.append(f"its conversation lists {count} participant(s)")             # counted, never printed
    phone.home()
