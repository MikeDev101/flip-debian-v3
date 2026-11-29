"""Messages task journeys on the host (synthetic fixtures, mocked commands).

NOTES:
- not possible on the host: receiving an incoming message, heads-up notice, or unread count increment during a run
  (Bench runs a static fixture directory with no external producer writing to FLIPUI_EVENTS or updating unread-count).
- not possible on the host: observing 'Message sent' and the new bubble in the conversation after sending a reply
  (mock/flip-message.send is absent so stdout lacks 'SENT', and mock/flip-message.thread-ui is static).
- not possible on the host: seeing newly typed draft edits come back from storage after leaving with End and reopening
  (flip-message draft-save is logged to FLIPUI_JOB_LOG and not executed, so mock/flip-message.draft-ui stays static and
  replays the fixture draft on reopen; the journey checks both the draft-save command on End and the draft-ui reload).
- not possible on the host: seeing a deleted message disappear from the reloaded conversation list
  (flip-sms delete is mocked and mock/flip-message.thread-ui is static).
"""
import sys

sys.dont_write_bytecode = True
import re
import common

APP = "messages"
THREAD_ID = "a" * 64
MESSAGE_ID = "1" * 32
PEER_NUMBER = "+15550100100"
PEER_NAME = "Alex Rivera"

NOTES = [
    "not possible on the host: receiving an incoming message or heads-up notice (no live event/store producer in Bench).",
    "not possible on the host: observing 'Message sent' and the sent bubble in thread-ui (mock/flip-message.send is absent and mock/flip-message.thread-ui is static).",
    "not possible on the host: round-tripping newly typed draft text across End and reopen (flip-message draft-save is mocked, so mock/flip-message.draft-ui replays the static fixture draft).",
    "not possible on the host: seeing a deleted message disappear from the reloaded thread (flip-sms delete is mocked and mock/flip-message.thread-ui is static).",
]


def _verify_open_threads(states, jobs):
    common.check(common.title(states[0]) == "Home", "did not start at Home")
    last = states[-1]
    common.check(common.title(last) == "Messages", "expected Messages title, got %r" % common.title(last))
    common.check(common.softkeys(last) == ("Options", "Open", "Back"), "unexpected softkeys %r" % (common.softkeys(last),))
    # The row is the shared list row: name, the time of the last message (stock ConversationListItem), preview.
    focused = common.texts(last, focused=True)
    common.check(len(focused) == 3 and focused[0] == PEER_NAME and focused[2] == "Photo from our walk"
                 and re.fullmatch(r"\d{1,2}:\d{2}( [AP]M)?|[A-Z][a-z]{2} \d{1,2}|\d{2}/\d{2}/\d{2}", focused[1]),
                 "unexpected focused thread %r" % (focused,))
    common.check("flip-message threads-ui" in jobs, "threads-ui missing from job log: %r" % (jobs,))
    return "Messages list shown with %s focused; threads-ui logged" % PEER_NAME


def _verify_open_first_thread(states, jobs):
    thread = states[-1]
    common.check(common.title(thread) == PEER_NAME, "expected thread title %r, got %r" % (PEER_NAME, common.title(thread)))
    shown = common.texts(thread)
    common.check("See you at the park." in shown and "Photo from our walk" in shown,
                 "expected both thread messages, got %r" % (shown,))
    common.check("Photo from our walk" in common.texts(thread, focused=True),
                 "newest message not focused: %r" % (common.texts(thread, focused=True),))
    common.check(len(common.content_items(thread, "picture")) == 1, "expected inline photo in newest bubble")
    common.check(common.softkeys(thread) == ("Options", "Open", "Back"),
                 "unexpected thread softkeys %r" % (common.softkeys(thread),))
    common.check("flip-message thread-ui %s --parts" % THREAD_ID in jobs, "thread-ui not logged")
    common.check("flip-message read %s" % THREAD_ID in jobs, "thread mark-read not logged")
    return "thread %s opened with inline photo and read job logged" % PEER_NAME


def _verify_reply_and_send(states, jobs):
    options_state = states[3]
    common.check(common.title(options_state) == "Options", "expected Options, got %r" % common.title(options_state))
    common.check(common.texts(options_state, focused=True) == ["Reply"], "Reply not focused in Options")
    compose_typed = states[7]
    common.check(common.title(compose_typed) == "New message", "expected New message composer")
    common.check(common.fields(compose_typed) == [PEER_NUMBER, "Yes"],
                 "expected recipient %s and typed word 'Yes', got %r" % (PEER_NUMBER, common.fields(compose_typed)))
    common.check(common.softkeys(compose_typed) == ("Options", "Send", "Erase"),
                 "unexpected composer softkeys %r" % (common.softkeys(compose_typed),))
    sends = [line.split() for line in jobs if line.startswith("flip-message send ")]
    common.check(len(sends) == 1, "expected one flip-message send job, got %r" % (sends,))
    tokens = sends[0]
    common.check(tokens[:3] == ["flip-message", "send", "--revision"] and len(tokens) >= 7
                 and tokens[4:7] == [THREAD_ID, PEER_NUMBER, "Yes"],
                 "unexpected send command tokens %r" % (tokens,))
    return "typed 'Yes' in reply to %s and logged flip-message send" % PEER_NUMBER


def _verify_new_message_draft_end(states, jobs):
    opened = states[3]
    common.check(common.title(states[2]) == "Options", "Messages left key did not open Options")
    common.check(common.title(opened) == "New message", "expected New message on initial open")
    common.check(common.fields(opened) == [PEER_NUMBER, "See you soon."],
                 "unexpected initial fixture draft %r" % (common.fields(opened),))
    edited = states[8]
    common.check(common.fields(edited) == [PEER_NUMBER, "See you soon. Yes"],
                 "expected edited draft body before End, got %r" % (common.fields(edited),))
    home = states[9]
    common.check(common.title(home) == "Home", "End from composer did not return Home: %r" % common.title(home))
    reopened = states[12]
    common.check(common.title(reopened) == "New message", "expected New message on reopen")
    common.check(common.fields(reopened) == [PEER_NUMBER, "See you soon."],
                 "unexpected reloaded draft %r" % (common.fields(reopened),))
    common.check("1 attachment" in common.texts(reopened), "expected draft attachment badge on reopen")
    saved = [line for line in jobs if line.startswith("flip-message draft-save ") and "See you soon. Yes" in line]
    common.check(len(saved) == 1 and (" new %s See you soon. Yes" % PEER_NUMBER) in saved[0],
                 "expected draft-save on End with edited body, got %r" % (jobs,))
    loads = [index for index, line in enumerate(jobs) if line == "flip-message draft-ui new"]
    save_index = jobs.index(saved[0])
    common.check(len(loads) == 2 and loads[0] < save_index < loads[1],
                 "expected draft-ui before End save and again on reopen, got %r" % (jobs,))
    return "End returned Home, saved edited draft, and reloaded draft-ui new on return"


def _verify_delete_message(states, jobs):
    confirm_first = states[8]
    common.check(common.title(confirm_first) == "Delete message?",
                 "expected Delete message? dialog, got %r" % common.title(confirm_first))
    common.check(common.texts(confirm_first) == ["Photo from our walk"],
                 "unexpected confirmation target %r" % (common.texts(confirm_first),))
    common.check(common.softkeys(confirm_first) == ("Delete", "", "Cancel"),
                 "unexpected confirmation softkeys %r" % (common.softkeys(confirm_first),))
    after_ok = states[9]
    common.check(common.title(after_ok) == "Delete message?", "OK must not accept destructive confirmation")
    after_cancel = states[10]
    common.check(common.title(after_cancel) == "Options" and common.texts(after_cancel, focused=True) == ["Delete"],
                 "Cancel did not return to Options on Delete: %r" % common.title(after_cancel))
    confirm_second = states[11]
    common.check(common.title(confirm_second) == "Delete message?", "second Delete did not open confirmation")
    after_delete = states[12]
    common.check(common.title(after_delete) == PEER_NAME, "expected return to thread after delete")
    common.check(common.toast(after_delete) == "Message deleted",
                 "expected 'Message deleted' toast, got %r" % common.toast(after_delete))
    deletes = [line for line in jobs if line.startswith("flip-sms delete")]
    common.check(deletes == ["flip-sms delete %s" % MESSAGE_ID],
                 "expected single delete job for %s, got %r" % (MESSAGE_ID, deletes))
    return "cancelled once, confirmed Delete, logged flip-sms delete once"


JOURNEYS = [
    common.Journey(
        APP, "open_threads",
        common.taps("messages"),
        _verify_open_threads,
    ),
    common.Journey(
        APP, "open_first_thread",
        common.taps("messages", "ok"),
        _verify_open_first_thread,
    ),
    common.Journey(
        APP, "reply_and_send",
        common.taps("messages", "ok", "soft-left", "ok", "9", "3", "7", "ok"),
        _verify_reply_and_send,
    ),
    common.Journey(
        APP, "new_message_draft_end",
        common.taps("messages", "soft-left", "ok", "down", "0", "9", "3", "7", "end", "messages", "soft-left", "ok"),
        _verify_new_message_draft_end,
    ),
    common.Journey(
        APP, "delete_message",
        common.taps("messages", "ok", "soft-left", "down", "down", "down", "down", "ok", "ok", "soft-right", "ok", "soft-left"),
        _verify_delete_message,
    ),
]
