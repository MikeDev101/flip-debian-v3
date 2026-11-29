"""A received message's Copy text, pasted into a number field, on the phone with a real incoming text: the far
end texts a code with a fictional number ("Code +1 (555) 010-0199" and two random words); the message opened, its
Options › Copy text: "Copied"; New message, To's Options › Paste: To holds +15550100199 (the first number's dial
characters, the + where the number starts), nothing else of the text. To is erased and the composer left: no draft.
The far-end line's conversation is deleted through Messages (Select, Delete), so the conversations are as they were.
Silent; never sends. Like `draft`, it starts only from no new-message draft. Needs tools/telephony/far-end."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j
from journeys import draft

CODE, PASTED = "Code +1 (555) 010-0199", "+15550100199"


def select_head(phone, thread):
    """Messages in select mode with the far end's conversation focused: it heads the list in the store (the focus starts
    on the first row). The highlighted row's text is not read: OCR garbles this text white on the focus colour."""
    if not phone.conversations() or phone.conversations()[0][0] != thread:
        raise j.JourneyError("the far end's conversation does not head the list")
    phone.home()
    phone.keys(f"{phone.MESSAGES_KEY}:2500")
    phone.expect("Messages", "Options", "Open")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "New")
    phone.focus_option("Select")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Messages", "Select", "Back", absent=("Open",))


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    if draft.drafted(phone):
        raise j.JourneyError("a new-message draft is saved already: left as it is (it starts from none)")
    with phone.silent():
        phone.home()
        others = [row[0] for row in phone.conversations()]
        text, thread = phone.far_end_text(CODE)
        others = [other for other in others if other != thread]
        phone.steps.append("the far end's text is the newest conversation")

        phone.home()
        phone.keys(f"{phone.MESSAGES_KEY}:2500,{j.OK}:2500")            # the newest conversation, its newest message
        phone.keys(f"{j.LEFT_SOFT}:1500")
        phone.expect("Options", "Forward", "Copy text")
        phone.publish("message-options", "A received message's Options: Copy text after Forward")
        phone.focus_option("Copy text")
        phone.keys(f"{j.OK}:600")
        phone.expect_brief("Copied", 3)
        phone.steps.append("the received text copied")

        draft.new_message(phone)
        phone.expect("New message", "To", absent=(PASTED,))
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Paste")
        phone.focus_option("Paste")
        phone.keys(f"{j.OK}:1200")
        phone.expect("New message", PASTED, absent=("Code",))
        phone.publish("pasted", "The code's number pasted into To: its dial characters only")
        phone.steps.append("pasted into To: the number's dial characters only")
        phone.keys(",".join([f"{j.RIGHT_SOFT}:250"] * len(PASTED)))    # erased to empty (one more would be Back)
        phone.expect("New message", "To", absent=(PASTED,))
        phone.keys(f"{j.BACK}:2500")
        time.sleep(1)
        if draft.drafted(phone):
            raise j.JourneyError("the emptied composer left a draft")
        phone.steps.append("To erased: no draft")

        select_head(phone, thread)
        phone.delete_ticked(1, "Delete conversations?", "1 conversation", "conversations-question",
                            "Messages, the far end's conversation ticked: Delete asks with the count")
        left = [row[0] for row in phone.conversations()]
        if thread in left or left != others:
            raise j.JourneyError("after Delete the conversations are not the others, unchanged")
        phone.steps.append("the far-end line's conversation deleted: the others unchanged")
        phone.home()
