"""A picture message arriving live ("MMS heads-up on a live arrival"): with the phone on Home and
silenced, the far end sends a picture (voice.py send-picture: a test card made on the host, no caption). The phone must
retrieve it without a key pressed (stock's automatic retrieval) and store it as an incoming picture message with its
image in a new conversation, and then show the heads-up for it: "Picture message" (flip-message's words for a picture
without text; the sender is the far end's number, never read out or published). Then, whatever happened, the far end's conversation is deleted through Messages (the
others unchanged). Needs tools/telephony/far-end and no conversation with the far end on the phone beforehand."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j
from journeys import ringer

NUMBER_FILE = pathlib.Path.home() / ".local/share/flip-far-end/voice-number"


def digits(text):
    return "".join(c for c in text if c.isdigit())


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    far = digits(NUMBER_FILE.read_text())[-10:]
    rows = phone.conversations()
    if any(far in digits(field) for row in rows for field in row):
        raise j.JourneyError("the phone holds a conversation with the far end already: left alone")
    before, calls = [row[0] for row in rows], phone.call_log()
    try:
        with phone.silent():
            body(phone, before)
    finally:
        ringer.leftovers(phone, before, calls)
        phone.steps.append("the far end's conversation deleted through Messages; the others unchanged")


def newest(phone, thread):
    """(the conversation's newest message as thread-ui gives it, its parts' content types)."""
    rows = [r.split("\t") for r in phone.ssh(f"flip-message thread-ui {thread} --parts").splitlines() if r.strip()]
    messages = [r for r in rows if len(r) == 6 and r[1] != "part"]
    if not messages:
        return None, []
    return messages[-1], [r[2] for r in rows if r[0] == messages[-1][0] and r[1] == "part"]


def body(phone, before):
    phone.home()
    phone.watch_start(300)                                       # the heads-up shows for 8 s: every frame is kept
    sent = j.far_end("send-picture").stdout.strip()
    if sent != "sent":
        raise j.JourneyError(f"the far end could not send the picture ({sent[:60]})")
    phone.steps.append("the far end sent a picture message (a test card made on the host)")
    deadline, new, parts, message = time.monotonic() + 240, [], [], None
    while not any(p.startswith("image/") for p in parts):
        if time.monotonic() > deadline:
            seen = message[1:3] if message else "none"           # direction, status: nothing private
            raise j.JourneyError(f"no picture message with its image within 4 minutes (message {seen}, parts {parts})")
        time.sleep(5)
        new = new or [row for row in phone.conversations() if row[0] not in before]
        if new:
            message, parts = newest(phone, new[0][0])
    if message[1] != "incoming":
        raise j.JourneyError("the new conversation's message is not an incoming one")
    phone.steps.append("retrieved without a key pressed: an incoming picture message with its image, in a new conversation")
    time.sleep(3)
    if not phone.watch_find("Picture message"):
        raise j.JourneyError("no heads-up \"Picture message\" after the picture was retrieved")
    phone.steps.append("heads-up over Home: \"Picture message\" (the sender not read out)")
