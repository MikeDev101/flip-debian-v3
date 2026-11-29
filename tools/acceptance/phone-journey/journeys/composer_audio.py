"""The carrier's allowAttachAudio on the phone: the inserted SIM's stock CarrierConfig value (flip-carrier resolves it
into /run/flip/carrier-config.json, which the interface must be able to read) decides whether a new message's Options
offer "Voice note" (stock ComposeMessageActivity). Checked: the file is readable by the interface's user, and the
composer's Options are Image, Video, File with "Voice note" exactly when the carrier allows audio. When it does not,
a recording made for the test (Recorder, a few seconds) and shared from Recordings opens a new message that refuses
it ("Audio not supported", no attachment); the recording is then deleted through Recordings. Nothing is sent or
saved: each new message is left with Back while empty. Nothing is published (the carrier is the person's)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json

import journey as j
from journeys import recorder


def run(phone):
    if phone.ssh("su -s /bin/sh flip-ui -c 'test -r /run/flip/carrier-config.json' && echo yes; true").strip() != "yes":
        raise j.JourneyError("the interface cannot read the carrier's settings (/run/flip/carrier-config.json)")
    allowed = json.loads(phone.ssh("cat /run/flip/carrier-config.json")).get("allowAttachAudio", True) is not False
    phone.steps.append(f"the carrier's settings are readable by the interface; audio attachments {'allowed' if allowed else 'not allowed'}")
    phone.open_app("Messages")
    phone.expect("Messages", "Options")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "New")
    phone.focus_option("New")
    phone.keys(f"{j.OK}:2000")
    phone.expect("New message")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    if allowed:
        phone.expect("Options", "Image", "Video", "File", "Voice note")
    else:
        phone.expect("Options", "Image", "Video", "File", absent=("Voice note",))
    phone.steps.append("the new message's Options: Image, Video, File" + (", Voice note" if allowed else "; no Voice note"))
    phone.keys(f"{j.BACK}:1000,{j.BACK}:1500")
    phone.home()
    if not allowed:
        shared_recording_refused(phone)


def shared_recording_refused(phone):
    before = recorder.recordings(phone)
    made = None
    try:
        after, made = recorder.record(phone, before, seconds=3)
        recorder.in_recordings(phone, after, made)
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Share", "Rename", "Details")         # Share: the first row, focused (files.c's order;
                                                                     # OCR misreads it highlighted)
        phone.watch_start(10)
        phone.keys(f"{j.OK}:2500")
        if not phone.watch_find("Audio not supported"):
            raise j.JourneyError("sharing a recording into a message was not refused")
        phone.expect("New message", absent=("attachment",))
        phone.steps.append("a recording shared into a new message: \"Audio not supported\", nothing attached")
        phone.keys(f"{j.BACK}:1500")
        recorder.delete(phone, before, after, made)
        made = None
        phone.steps.append("the test recording deleted through Recordings; the folder as before")
    finally:
        if made:
            phone.ssh(f"rm -f '{recorder.RECORDINGS}/{made}'")      # only this journey's own recording
        phone.home()
