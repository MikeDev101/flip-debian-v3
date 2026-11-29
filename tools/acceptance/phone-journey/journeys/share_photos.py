"""Two photos sent in one message, for real: taken with the phone's camera, ticked in Gallery's select mode,
Share, the far-end test line typed as the recipient, Send; the far end is then asked whether a picture message
arrived. The photos are deleted afterwards and the folder compared. Needs the far end (tools/telephony/far-end):
its number is read from its private file and typed on the keypad, never printed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import re
import subprocess
import time

import journey as j

CAMERA = "/var/lib/flip/media/DCIM/Camera"
# a hash of the saved drafts (not the editing sessions, keys with "~"): a saved draft met on the way is kept as it is
SAVED_DRAFTS = ("python3 -c \"import hashlib,sqlite3; c=sqlite3.connect('file:/var/lib/flip/messages.sqlite?mode=ro',"
                " uri=True); print(hashlib.sha256(repr(list(c.execute(\\\"select key,recipient,body,paths,updated from"
                " message_drafts where key not like '%~%' and (recipient<>'' or body<>'' or paths not in ('','[]'))"
                " order by key\\\"))).encode()).hexdigest())\"")   # drafts with content: the store drops empty ones by design
MENU_GALLERY = j.digit("8")
NUMBER = pathlib.Path.home() / ".local/share/flip-far-end/voice-number"
VOICE = j.TOOLS / "telephony/far-end/voice.py"


def far_end_pictures():
    """How many picture messages from the phone the far end's thread shows among its last 40 items."""
    result = subprocess.run([sys.executable, str(VOICE), "last-texts", "--count", "40"], capture_output=True, text=True, timeout=240)
    rows = [line.split("\t", 1) for line in result.stdout.splitlines() if "\t" in line]
    return sum(1 for side, text in rows if side == "in" and re.fullmatch(r"\[(Image|[0-9]+ attachments)\]", text))


def share_newest(phone, count, before):
    """Gallery's select mode: the newest COUNT photos ticked (1 or 2), Options > Share: a new message holding them."""
    phone.keys(f"{j.OK}:1500,{MENU_GALLERY}:600,{j.OK}:3500")
    phone.expect("Gallery", f"1/{len(before) + count}", "Options", "Open")
    phone.keys(f"{j.LEFT_SOFT}:1200," + ",".join([f"{j.DOWN}:300"] * 6))
    phone.expect_focus("Select")
    phone.keys(f"{j.OK}:1500,{j.OK}:800" + (f",{j.RIGHT}:500,{j.OK}:800" if count > 1 else "") + f",{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Select all", "Share", "Delete")
    phone.keys(f"{j.DOWN}:500")
    phone.expect_focus("Share")
    phone.keys(f"{j.OK}:2500")
    phone.keep_saved_draft()
    if count > 1:
        phone.expect("New message", f"{count} attachments", "Send")
    else:
        phone.expect("New message", "Send")                         # OCR reads "1 attachment" as one word


def type_far_end(phone, digits):
    phone.keys(",".join(f"{j.digit(c)}:300" for c in digits))          # the recipient: never printed


def far_end_digits():
    if not NUMBER.is_file():
        raise j.JourneyError("no far end is set up on this host (tools/telephony/far-end)")
    digits = re.sub(r"\D", "", NUMBER.read_text())
    if not 10 <= len(digits) <= 15:
        raise j.JourneyError("the far end's number file does not hold a full number")
    return digits


DRAFT_KEYS = ("python3 -c \"import sqlite3; c=sqlite3.connect('file:/var/lib/flip/messages.sqlite?mode=ro', uri=True);"
              " print(' '.join(k for (k,) in c.execute('select key from message_drafts')))\"")


def draft_keys(phone):
    return set(phone.ssh(DRAFT_KEYS).split())


def clear_new_drafts(phone, before):
    """Drafts this run left (a failure with the composer open saves one on the way Home): cleared with the command
    the composer uses (flip-message draft-clear, as the interface's user); the others are never touched."""
    for key in sorted(draft_keys(phone) - before):
        if not re.fullmatch(r"[A-Za-z0-9~_.+-]{1,96}", key):
            raise j.JourneyError("a draft key this run left is not one the journey can name")
        phone.ssh(f"su -s /bin/sh flip-ui -c 'flip-message draft-clear {key}'")
        phone.steps.append("a draft this run left on its way out cleared")


def delete_photos(phone, made):
    """The journey's photos still in the camera folder (any number), found by being the newest, ticked in Gallery's
    select mode and deleted with its Options > Delete."""
    left = [name for name in phone.files(CAMERA) if name in made]
    phone.home()
    if left:
        phone.keys(f"{j.OK}:1500,{MENU_GALLERY}:600,{j.OK}:3500,{j.LEFT_SOFT}:1200," + ",".join([f"{j.DOWN}:300"] * 6))
        phone.expect_focus("Select")
        phone.keys(f"{j.OK}:1500,{j.OK}:800" + f",{j.RIGHT}:500,{j.OK}:800" * (len(left) - 1) + f",{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Select all", "Share", "Delete")
        phone.keys(f"{j.DOWN}:300,{j.DOWN}:500")
        phone.expect_focus("Delete")
        phone.keys(f"{j.OK}:1500")
        phone.expect("Delete photos?", f"{len(left)} photo{'s' if len(left) > 1 else ''}", "Cancel")   # select mode: plural always
        phone.keys(f"{j.LEFT_SOFT}:300")
        phone.expect("deleted", timeout=6)


def run(phone):
    digits = far_end_digits()
    pictures = far_end_pictures()                                   # so an earlier run's message is not counted
    drafts, keys = phone.ssh(SAVED_DRAFTS).strip(), draft_keys(phone)
    before, made = phone.take_photos(2)
    try:
        share_newest(phone, 2, before)
        type_far_end(phone, digits)
        phone.expect("New message", "2 attachments", "Send", "Erase")
        phone.watch_start(150)                                              # the outcome is a toast: kept
        phone.keys(f"{j.OK}:1500")
        phone.expect("Gallery", "Deselect", "Back", timeout=120)          # the send ended: back in the selection
        if not phone.watch_find("Message sent"):
            raise j.JourneyError("not seen: 'Message sent' (every frame since Send read)")
        sent = time.strftime("%H:%M")
        phone.steps[-1] = f"saw 'Message sent' ({sent})"

        deadline = time.monotonic() + 150
        while far_end_pictures() <= pictures:
            if time.monotonic() > deadline:
                raise j.JourneyError("the far end shows no new picture message")
            time.sleep(10)
        phone.steps.append("the far end shows one more picture message than before")
    finally:
        delete_photos(phone, made)                                  # whatever happened above
        clear_new_drafts(phone, keys)
    if phone.ssh(SAVED_DRAFTS).strip() != drafts:
        raise j.JourneyError("the saved drafts changed")
    if sorted(phone.files(CAMERA)) != sorted(before):
        raise j.JourneyError("the folder is not exactly what it was before the journey")
    phone.steps.append("the folder is exactly what it was before the journey")
