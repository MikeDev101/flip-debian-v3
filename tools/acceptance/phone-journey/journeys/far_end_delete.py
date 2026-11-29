"""Select and Delete in Call history and in Messages, on test data the far end makes: a call the phone does not
answer (a missed-call row) and a text (a conversation with the far-end test line). The phone is silent for the
test (ringtone, tone and vibration off, put back afterwards). Only the new call and the far-end line's
conversation are ticked: each is checked in the phone's store before the deletion is confirmed.
Needs tools/telephony/far-end. The far end's number is never typed or printed here."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import journey as j

def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    with phone.silent():
        # ---- a missed call, then Call history: Select, Delete ----
        before = phone.call_log()
        mine = phone.missed_call()
        phone.steps.append("the far end's unanswered call is the newest row of the call log")
        phone.call_history_select()
        phone.delete_ticked(1, "Delete calls?", "1 call", "calls-question", "Call history, one call ticked: Delete asks with the count")
        if phone.call_log() != before or mine in phone.call_log():
            raise j.JourneyError("after Delete the call log is not what it was before the test call")
        phone.steps.append("the call log is what it was before the test call")

        # ---- a text from the far end, then Messages: Select, Delete ----
        phone.home()
        others = [row[0] for row in phone.conversations()]
        text, thread = phone.far_end_text("journey")
        others = [other for other in others if other != thread]
        phone.steps.append("the far end's text is the newest conversation")
        phone.messages_select(text)
        phone.delete_ticked(1, "Delete conversations?", "1 conversation", "conversations-question",
                            "Messages, one conversation ticked: Delete asks with the count")
        left = [row[0] for row in phone.conversations()]
        if thread in left or left != others:
            raise j.JourneyError("after Delete the conversations are not the others, unchanged")
        phone.steps.append("only the far-end line's conversation is gone")
        phone.home()
