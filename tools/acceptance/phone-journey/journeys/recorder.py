"""The Recorder (stock TctSoundRecorder) on the phone, with the real microphone and keys: a recording
of a few seconds is kept in Recordings when it stops ("File has been saved": one new .m4a, not empty); the left key
lists Recordings in Files, where the new one is deleted through the shared Options > Delete (Cancel first). Back
while recording asks "Discard recording?": Cancel keeps recording, Discard leaves no file. Nothing is played (the
phone stays silent); the Recordings list is not published (it may hold the person's voice notes)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

RECORDINGS = "/var/lib/flip/media/Recordings"


def recordings(phone):
    return sorted(name for name in phone.files(RECORDINGS) if name.endswith(".m4a"))


def settle(phone, want, what, seconds=8):
    deadline = time.monotonic() + seconds
    while recordings(phone) != want:
        if time.monotonic() > deadline:
            raise j.JourneyError(what)
        time.sleep(0.5)


def record(phone, before, seconds=4.5, publish=False):
    """Recorder: Record for about SECONDS, Stop: "saved", exactly one new non-empty .m4a. Returns (the folder's names
    after, the new one's name). PUBLISH: the idle and recording screens too."""
    phone.open_app("Recorder")
    phone.expect("Recorder", "Record", "Recordings")
    if publish:
        phone.publish("idle", "Recorder, as opened")
    phone.keys(f"{j.OK}:{int(seconds * 1000)}")
    phone.expect("Stop", absent=("Record",), timeout=6)
    if publish:
        phone.publish("recording", "Recording")
    phone.keys(f"{j.OK}:200")                                        # Stop: kept
    phone.expect_brief("saved", 6)
    after = recordings(phone)
    made = sorted(set(after) - set(before))
    if len(made) != 1 or set(before) - set(after):
        raise j.JourneyError(f"Stop did not keep exactly one new recording ({len(made)} new)")
    size = int(phone.ssh(f"stat -c %s '{RECORDINGS}/{made[0]}'").strip() or 0)
    if size < 2000:
        raise j.JourneyError(f"the kept recording is {size} bytes")
    phone.expect("Recorder", "Record", "Recordings", timeout=6)
    phone.steps.append(f"recorded about {seconds:g} s: kept in Recordings ({size} bytes), the recorder ready for the next")
    return after, made[0]


def in_recordings(phone, after, name):
    """Recorder's Recordings (the folder in Files) with the focus on NAME (Files lists by name: dated, oldest first)."""
    phone.open_app("Recorder")
    phone.keys(f"{j.LEFT_SOFT}:2500")
    phone.expect("Recordings", "Options")
    phone.keys(",".join([f"{j.DOWN}:350"] * after.index(name)) or "0:100")


def option(phone, word):
    """The focused file's Options, the focus moved to WORD."""
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", word)
    for _ in range(8):
        if word in j.read_focused(phone.screen()):
            break
        phone.keys(f"{j.DOWN}:350")
    phone.expect_focus(word)


def delete(phone, before, after, name):
    """NAME deleted through Recordings' Options > Delete; the folder is as BEFORE."""
    in_recordings(phone, after, name)
    option(phone, "Delete")
    phone.keys(f"{j.OK}:1500")
    phone.expect("Delete", "Cancel")
    phone.keys(f"{j.LEFT_SOFT}:1500")
    settle(phone, before, "Delete did not remove exactly the new recording")


def run(phone):
    before = recordings(phone)
    made = []
    try:
        after, name = record(phone, before, publish=True)
        made = [name]

        phone.keys(f"{j.OK}:2500,{j.BACK}:1200")                     # Record, then Back while recording
        phone.expect("Discard recording?", "Discard", "Cancel")
        phone.keys(f"{j.RIGHT_SOFT}:1500")                           # Cancel: still recording
        phone.expect("Stop", timeout=6)
        phone.keys(f"{j.BACK}:1200")
        phone.expect("Discard recording?")
        phone.keys(f"{j.LEFT_SOFT}:2000")                            # Discard
        phone.expect("Menu", absent=("Discard",), timeout=8)
        settle(phone, after, "Discard left a file behind")
        phone.steps.append("Back while recording asked; Cancel kept recording; Discard left no file")

        in_recordings(phone, after, made[0])
        option(phone, "Delete")
        phone.keys(f"{j.OK}:1500")
        phone.expect("Delete", "Cancel")
        phone.keys(f"{j.RIGHT_SOFT}:1200")                           # Cancel first
        settle(phone, after, "Cancel changed Recordings", 2)
        delete(phone, before, after, made[0])
        made = []
        phone.steps.append("Recordings opened the folder in Files; Cancel kept it; Delete removed exactly the new one")
    finally:
        for name in made:                                            # only what this journey recorded
            phone.ssh(f"rm -f '{RECORDINGS}/{name}'")
        phone.home()
