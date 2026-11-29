"""A picture message of two photos, read in its conversation (stock MessageListItem): share_photos sends two photos taken
with the camera to the far end (its own cleanup removes them from the camera folder; the message keeps its copies).
Then Messages: the newest conversation is the one just sent to (checked in the store, never printed); its newest
bubble shows the first photo and "2 attachments" with Open on the centre key; OK opens the viewer at "Photo 1/2", Right
shows "Photo 2/2", Back returns to the conversation. The store's own count of the message's attachments is two images.
The conversation it sent to is deleted through Messages at the end, whatever happened (the others unchanged). Needs the
far end (tools/telephony/far-end). PASS on the phone 2026-11-26."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j
from journeys import copy_text

SHARE = j.load("share_photos")


def sent_message(phone):
    """The newest conversation and its newest message: the picture message just sent, with its attachments' types."""
    threads = phone.conversations()
    if not threads:
        raise j.JourneyError("no conversation in the store")
    rows = [r.split("\t") for r in phone.ssh(f"flip-message thread-ui {threads[0][0]} --parts").splitlines() if r.strip()]
    messages = [r for r in rows if len(r) == 6 and r[1] != "part"]          # oldest first, as the bubbles
    if not messages or messages[-1][1] != "outgoing":
        raise j.JourneyError("the newest conversation's last message is not the one just sent")
    newest = messages[-1][0]
    return newest, [r[2] for r in rows if r[0] == newest and r[1] == "part"]


def run(phone):
    before = [row[0] for row in phone.conversations()]
    try:
        check(phone)
    finally:
        made = [row[0] for row in phone.conversations() if row[0] not in before]
        if made:                                                      # the conversation sent to: the newest, deleted
            copy_text.select_head(phone, made[0])
            phone.delete_ticked(1, "Delete conversations?", "1 conversation")
        if [row[0] for row in phone.conversations()] != before:
            raise j.JourneyError("after Delete the conversations are not what they were before the journey")
        phone.steps.append("the conversation sent to is deleted: the others as before")
        phone.home()


def check(phone):
    SHARE.run(phone)                                                  # sent, the camera folder as before
    message, kinds = sent_message(phone)
    if len(kinds) != 2 or not all(k.startswith("image/") for k in kinds):
        raise j.JourneyError(f"the sent message holds {len(kinds)} attachments, not two photos")
    parts = [r for r in phone.ssh(f"flip-message parts-ui {message}").splitlines() if r.strip()]
    if len(parts) != 2:
        raise j.JourneyError("its Attachments do not list two")
    phone.steps.append("the store: the sent message holds two photos")
    phone.open_app("Messages")
    phone.expect("Messages", "Open")
    phone.keys(f"{j.OK}:2500")                                        # the newest conversation: the one just sent to
    phone.expect("2 attachments", "Open", timeout=10)                 # its newest bubble, focused: the first photo shown
    phone.keys(f"{j.OK}:2500")
    phone.expect("Photo 1/2", timeout=10)
    phone.keys(f"{j.RIGHT}:2000")
    phone.expect("Photo 2/2", timeout=10)
    phone.keys(f"{j.BACK}:1500")
    phone.expect("2 attachments", "Open")
    phone.steps.append("its bubble: the first photo, \"2 attachments\", Open; OK: Photo 1/2, Right: Photo 2/2, Back")
