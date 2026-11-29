"""Contacts task journeys on the host (synthetic fixtures, native contact store, mocked commands).

NOTES:
- not possible on the host: reaching 'flip-call dial' and the active 'Call' screen when calling a contact
  (dial_call() first runs 'flip-modemd -c-' with 'AT+FLIPECC=<number>' on unlogged stdin and requires a JSON
  candidate reply, which build/gui/mock and tools/ui-preview-fixtures.py do not provide, so dial_checked() stops
  at 'Could not call'; call_contact checks the Contact -> Phone handoff and the 'flip-modemd -c-' preflight job).
- not possible on the host: exporting contacts to a .vcf and re-importing that exported file
  (flip-contacts export is mocked and writes no file).
- not possible on the host: incoming call caller-ID matching on the inner or outer display
  (Bench runs without a live modem event writer).
"""
import sys

sys.dont_write_bytecode = True
import common

APP = "contacts"

NOTES = [
    "not possible on the host: completing a contact call past 'flip-modemd -c-' to 'flip-call dial' (no flip-modemd mock in shared fixtures).",
    "not possible on the host: round-tripping exported contacts via vCard (flip-contacts export is mocked and writes no file).",
    "not possible on the host: incoming call caller-ID display (no live modem event producer in Bench).",
]


def _verify_open_list(states, jobs):
    common.check(common.title(states[0]) == "Home", "did not start at Home")
    page = states[-1]
    common.check(common.title(page) == "Contacts", "expected Contacts title, got %r" % common.title(page))
    common.check(common.softkeys(page) == ("Options", "Open", "Back"),
                 "unexpected Contacts softkeys %r" % (common.softkeys(page),))
    expected = ["Alex Rivera", "Casey Patel", "Drew Parker", "Jamie Taylor", "Jordan Lee"]
    common.check(common.texts(page) == expected, "expected alphabetical rows %r, got %r" % (expected, common.texts(page)))
    common.check(common.texts(page, focused=True) == ["Alex Rivera"], "first contact not focused")
    return "Contacts opened in alphabetical order with Alex Rivera focused"


def _verify_search_contacts(states, jobs):
    after_2 = states[2]
    common.check(common.texts(after_2) == ["Search  2", "Alex Rivera", "Casey Patel", "Morgan Chen", "Sam Brooks"],
                 "unexpected matches for digit 2: %r" % (common.texts(after_2),))
    common.check(common.softkeys(after_2) == ("Options", "Open", "Erase"), "expected Erase on right softkey")
    after_2436 = states[5]
    common.check(common.texts(after_2436) == ["Search  2436", "Morgan Chen"],
                 "expected single match Morgan Chen for 2436, got %r" % (common.texts(after_2436),))
    common.check(common.texts(after_2436, focused=True) == ["Morgan Chen"], "Morgan Chen not focused")
    no_match = states[6]
    common.check(common.texts(no_match) == ["Search  24369", "No matches"],
                 "expected No matches for 24369, got %r" % (common.texts(no_match),))
    common.check(common.softkeys(no_match) == ("Options", "", "Erase"),
                 "middle softkey must be empty on No matches, got %r" % (common.softkeys(no_match),))
    restored = states[7]
    common.check(common.texts(restored) == ["Search  2436", "Morgan Chen"],
                 "Erase did not restore Morgan Chen match: %r" % (common.texts(restored),))
    return "keypad search narrowed to Morgan Chen, showed No matches, and restored on Erase"


def _verify_open_contact(states, jobs):
    detail = states[-1]
    common.check(common.title(detail) == "Contact", "expected Contact title, got %r" % common.title(detail))
    common.check(common.texts(detail) == ["Casey Patel", "+15550100102"],
                 "unexpected Contact detail texts %r" % (common.texts(detail),))
    common.check(common.texts(detail, focused=True) == ["+15550100102"], "number row not focused")
    common.check(common.softkeys(detail) == ("Options", "Call", "Back"),
                 "unexpected detail softkeys %r" % (common.softkeys(detail),))
    return "opened Casey Patel detail with +15550100102 focused"


def _verify_call_contact(states, jobs):
    detail = states[2]
    common.check(common.title(detail) == "Contact", "expected Contact page before Call")
    common.check(common.texts(detail) == ["Alex Rivera", "+15550100100"],
                 "unexpected contact before Call: %r" % (common.texts(detail),))
    common.check(common.softkeys(detail)[1] == "Call", "middle softkey did not say Call")
    dialed = states[3]
    common.check(jobs.count("flip-modemd -c-") == 1,
                 "expected single dial preflight 'flip-modemd -c-' in job log, got %r" % (jobs,))
    if common.title(dialed) == "Call":
        common.check("Alex Rivera" in common.texts(dialed), "Call screen missing contact name")
        common.check("flip-call dial +15550100100" in jobs, "expected flip-call dial in job log")
    else:
        common.check(common.title(dialed) == "Phone" and common.fields(dialed) == ["+15550100100"],
                     "expected Phone screen with +15550100100, got title=%r fields=%r" % (common.title(dialed), common.fields(dialed)))
    return "handed +15550100100 from Contact to dialer and logged flip-modemd -c-"


def _verify_create_contact(states, jobs):
    editor = states[3]
    common.check(common.title(editor) == "New contact", "expected New contact editor, got %r" % common.title(editor))
    common.check(common.softkeys(editor) == ("", "Save", "Back"), "unexpected editor softkeys")
    filled = states[17]
    common.check(common.fields(filled) == ["Ben", "5550100199", ""],
                 "unexpected editor fields before Save: %r" % (common.fields(filled),))
    saved_list = states[18]
    common.check(common.title(saved_list) == "Contacts", "Save did not return to Contacts")
    common.check(common.toast(saved_list) == "Contact saved", "missing 'Contact saved' toast")
    common.check(common.texts(saved_list)[:3] == ["Alex Rivera", "Ben", "Casey Patel"],
                 "Ben did not appear in alphabetical place: %r" % (common.texts(saved_list),))
    detail = states[20]
    common.check(common.title(detail) == "Contact" and common.texts(detail) == ["Ben", "5550100199"],
                 "opened new contact did not match saved fields: %r" % (common.texts(detail),))
    return "created Ben (5550100199), saw it sorted in Contacts, and verified detail"


def _verify_edit_contact(states, jobs):
    editor = states[4]
    common.check(common.title(editor) == "Edit contact", "expected Edit contact, got %r" % common.title(editor))
    # Name, the numbers, an empty "Add number" row (up to six labelled numbers), Email.
    common.check(common.fields(editor) == ["Alex Rivera", "+15550100100", "", ""],
                 "unexpected prefilled fields %r" % (common.fields(editor),))
    cleared = states[5]
    common.check(common.fields(cleared)[0] == "" and common.softkeys(cleared)[2] == "Back",
                 "held Erase did not empty Name field cleanly: %r" % (common.fields(cleared),))
    before_save = states[13]
    common.check(common.fields(before_save) == ["Jim", "+15550100188", "", ""],
                 "unexpected edited fields before Save: %r" % (common.fields(before_save),))
    updated_detail = states[14]
    common.check(common.title(updated_detail) == "Contact" and common.texts(updated_detail) == ["Jim", "+15550100188"],
                 "detail page did not reflect edit: %r" % (common.texts(updated_detail),))
    common.check(common.toast(updated_detail) == "Contact saved", "missing 'Contact saved' toast on edit")
    updated_list = states[15]
    shown = common.texts(updated_list)
    common.check(common.title(updated_list) == "Contacts" and "Alex Rivera" not in shown,
                 "old name Alex Rivera still present after edit: %r" % (shown,))
    # The list keeps the edited contact in view (stock), so the window may start anywhere: what matters is the order.
    common.check("Jim" in shown and shown == sorted(shown, key=str.casefold),
                 "edited contact Jim not resorted into list: %r" % (shown,))
    return "edited Alex Rivera to Jim (+15550100188) and verified resorted list"


def _verify_delete_contact(states, jobs):
    confirm_first = states[5]
    common.check(common.title(confirm_first) == "Delete contact?",
                 "expected Delete contact? dialog, got %r" % common.title(confirm_first))
    common.check(common.texts(confirm_first) == ["Alex Rivera"],
                 "unexpected delete target %r" % (common.texts(confirm_first),))
    common.check(common.softkeys(confirm_first) == ("Delete", "", "Cancel"),
                 "unexpected delete softkeys %r" % (common.softkeys(confirm_first),))
    after_ok = states[6]
    common.check(common.title(after_ok) == "Delete contact?", "OK must not accept Delete contact?")
    after_cancel = states[7]
    common.check(common.title(after_cancel) == "Contact" and common.texts(after_cancel)[0] == "Alex Rivera",
                 "Cancel did not preserve Alex Rivera detail")
    after_delete = states[11]
    shown = common.texts(after_delete)
    common.check(common.title(after_delete) == "Contacts", "Delete did not return to Contacts")
    common.check(common.toast(after_delete) == "Contact deleted", "missing 'Contact deleted' toast")
    common.check("Alex Rivera" not in shown and shown[0] == "Casey Patel",
                 "Alex Rivera still shown after confirmed delete: %r" % (shown,))
    return "cancelled once, confirmed Delete, and verified Alex Rivera removed"


JOURNEYS = [
    common.Journey(
        APP, "open_list",
        common.taps("contacts"),
        _verify_open_list,
    ),
    common.Journey(
        APP, "search_contacts",
        common.taps("contacts", "2", "4", "3", "6", "9", "soft-right"),
        _verify_search_contacts,
    ),
    common.Journey(
        APP, "open_contact",
        common.taps("contacts", "down", "ok"),
        _verify_open_contact,
    ),
    common.Journey(
        APP, "call_contact",
        common.taps("contacts", "ok", "ok"),
        _verify_call_contact,
    ),
    common.Journey(
        APP, "create_contact",
        common.taps("contacts", "soft-left", "ok", "2", "3", "6", "down",
                    "5", "5", "5", "0", "1", "0", "0", "1", "9", "9", "ok", "down", "ok", wait=300),
        _verify_create_contact,
    ),
    common.Journey(
        APP, "edit_contact",
        common.taps("contacts", "ok", "soft-left", "ok", wait=300)
        + [common.hold("soft-right", 2200, wait=350)]
        + common.taps("5", "4", "6", "down", "soft-right", "soft-right", "8", "8", "ok", "back", wait=300),
        _verify_edit_contact,
    ),
    common.Journey(
        APP, "delete_contact",
        common.taps("contacts", "ok", "soft-left", "down", "ok", "ok", "soft-right", "soft-left", "down", "ok", "soft-left"),
        _verify_delete_contact,
    ),
]
