"""A picture message that fails, then Resend, with the phone silenced: one photo is taken and shared
from Gallery into a new message to the far end (its number typed, never printed); the next MMS submission is refused
before any byte of it leaves (mms_net's one-shot: root's marker in root's folder /run/flip-test, made over the cable
and consumed by the send), so the message is definitely Failed. The composer must close as stock's does ("Not sent",
no draft left) and the far end's conversation hold the message as Failed. Its Options then offer Resend,
which sends it ("Message sent", Sent in the store) and the far end shows one more picture message. Afterwards,
whatever happened: the marker is removed, the photo deleted through Gallery, the far end's conversation deleted
through Messages (the others unchanged), the saved drafts as they were. Needs tools/telephony/far-end."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j
from journeys import copy_text, mms_heads_up

SHARE = j.load("share_photos")
MARKER = "/run/flip-test/mms-refuse-next"


def outgoing(phone, thread):
    """The status of the conversation's newest message, which must be outgoing."""
    message, _ = mms_heads_up.newest(phone, thread)
    if not message or message[1] != "outgoing":
        raise j.JourneyError("the far end's conversation does not end with the message just sent")
    return message[2]


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    digits = SHARE.far_end_digits()
    rows = phone.conversations()
    if any(digits[-10:] in mms_heads_up.digits(field) for row in rows for field in row):
        raise j.JourneyError("the phone holds a conversation with the far end already: left alone")
    others = [row[0] for row in rows]
    pictures = SHARE.far_end_pictures()
    drafts, keys = phone.ssh(SHARE.SAVED_DRAFTS).strip(), SHARE.draft_keys(phone)
    before, made = phone.take_photos(1)
    try:
        with phone.silent():
            body(phone, digits, others, pictures, before)
    finally:
        phone.ssh(f"rm -f {MARKER}; rmdir /run/flip-test 2>/dev/null; true")
        SHARE.delete_photos(phone, made)
        SHARE.clear_new_drafts(phone, keys)
        new = [row[0] for row in phone.conversations() if row[0] not in others]
        if new:
            copy_text.select_head(phone, new[0])
            phone.delete_ticked(1, "Delete conversations?", "1 conversation")
        if [row[0] for row in phone.conversations()] != others:
            raise j.JourneyError("after Delete the conversations are not what they were before the journey")
        phone.steps.append("the photo and the far end's conversation deleted; the others as before")
    if phone.ssh(SHARE.SAVED_DRAFTS).strip() != drafts:
        raise j.JourneyError("the saved drafts changed")
    if sorted(phone.files(SHARE.CAMERA)) != sorted(before):
        raise j.JourneyError("the camera folder is not what it was before the journey")
    phone.home()


def body(phone, digits, others, pictures, before):
    phone.ssh(f"install -d -o root -g root -m 700 /run/flip-test && : > {MARKER} && chmod 600 {MARKER}")
    SHARE.share_newest(phone, 1, before)
    SHARE.type_far_end(phone, digits)
    phone.expect("New message", "Send")
    phone.watch_start(150)
    phone.keys(f"{j.OK}:1500")
    phone.expect("Gallery", absent=("New message",), timeout=120)  # the composer closed
    if not phone.watch_find("Not sent"):
        raise j.JourneyError("no \"Not sent\" after the refused send")
    if phone.ssh(f"test -e {MARKER} && echo left; true").strip():
        raise j.JourneyError("the send did not reach the MMS connection (the one-shot marker is still there)")
    new = [row for row in phone.conversations() if row[0] not in others]
    if len(new) != 1 or outgoing(phone, new[0][0]) != "Failed":
        raise j.JourneyError("the far end's conversation does not hold the message as Failed")
    phone.steps.append("the refused send: \"Not sent\", the composer closed, the message Failed in its conversation")

    phone.open_app("Messages")
    phone.expect("Messages", "Open")
    phone.keys(f"{j.OK}:2500")                                       # the newest conversation: the far end's
    phone.keys(f"{j.LEFT_SOFT}:1500")
    phone.expect("Options", "Resend")
    phone.focus_option("Resend", limit=4)
    phone.watch_start(200)
    phone.keys(f"{j.OK}:1500")
    deadline = time.monotonic() + 180
    while outgoing(phone, new[0][0]) != "Sent":
        if time.monotonic() > deadline:
            raise j.JourneyError("Resend did not send it within 3 minutes")
        time.sleep(5)
    if not phone.watch_find("Message sent"):
        raise j.JourneyError("no \"Message sent\" after Resend")
    deadline = time.monotonic() + 150
    while SHARE.far_end_pictures() <= pictures:
        if time.monotonic() > deadline:
            raise j.JourneyError("the far end shows no new picture message")
        time.sleep(10)
    phone.steps.append("Resend: \"Message sent\", Sent in the store, and the far end shows one more picture message")
    phone.home()
