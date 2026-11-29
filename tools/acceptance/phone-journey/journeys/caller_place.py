"""An incoming call from a number that is no contact shows where it is from, under the number (stock's dialer
shows the geocoder's description there). The far end calls the silenced phone and lets it ring; the ringing
screen is read. What it must say is taken from the same table by the same C code, compiled here on the host, for
the number the phone itself logged. The number and its place are never printed or published. The test call is
then deleted through Select. Needs tools/telephony/far-end and a far-end line that is not a contact."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import subprocess
import tempfile
import threading
import time

import journey as j

NANP = j.TOOLS / "ux/nanp"
LOOKUP = '#include "nanp.h"\n#include <stdio.h>\nint main(int c, char **v) { const char *p = c == 3 ? nanp_lookup(nanp_open(v[1]), v[2]) : 0; if (p) puts(p); return !p; }\n'


def host_place(number):
    """The table's place for NUMBER ("" when it has none), by tools/ux/nanp/nanp.c built for this host."""
    with tempfile.TemporaryDirectory(prefix="journey-place-") as tmp:
        tool = pathlib.Path(tmp) / "lookup"
        subprocess.run(["cc", "-O1", "-I", str(NANP), "-x", "c", "-", str(NANP / "nanp.c"), "-o", str(tool)], input=LOOKUP, text=True, check=True)
        return subprocess.run([str(tool), str(NANP / "nanp.bin"), number], capture_output=True, text=True).stdout.strip()


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    before = phone.call_log()
    with phone.silent():
        caller = threading.Thread(target=lambda: j.far_end("call", "--ring", "30", "--hold", "24", must=False))
        caller.start()
        ringing, deadline = "", time.monotonic() + 50
        while time.monotonic() < deadline:
            text = j.read(phone.screen())
            if j.shows(text, "Incoming call") and j.shows(text, "Answer"):
                ringing = text
                break
            time.sleep(0.5)
        caller.join()
        if not ringing:
            raise j.JourneyError("the far end's call did not ring on the phone's screen within 50 s")
        phone.steps.append("the far end's call rang: 'Incoming call', 'Answer'")
        deadline = time.monotonic() + 20                               # the missed call reaches the log
        while time.monotonic() < deadline and phone.call_log()[:1] == before[:1]:
            time.sleep(2)
        now = phone.call_log()
        if not now or now[0] in before or now[1:] != before[:len(now) - 1]:
            raise j.JourneyError("the call is not the one new row of the phone's call log")
        row = phone.ssh("flip-call-log list-ui 0 2>/dev/null | head -n 1").rstrip("\n").split("\t")
        number = next((field for field in row[1:] if field.lstrip("+").isdigit() and len(field) >= 10), "")
        if not number:
            raise j.JourneyError("the call's row has no number (a withheld caller cannot be placed)")
        contact = phone.ssh(f"grep -rlF -- '{number.lstrip('+')[-10:]}' /var/lib/flip/contacts 2>/dev/null | head -n 1; true").strip()
        if contact:
            raise j.JourneyError("the far end's line is a contact on this phone: this journey needs it not to be")
        place = host_place(number)
        if not place:
            raise j.JourneyError("the table has no place for the far end's number: nothing to check")
        if not j.shows(ringing, place):
            raise j.JourneyError("the ringing screen did not show the caller's place under the number")
        phone.steps.append("the ringing screen showed the place the table gives for the caller's number")
        # Call history > that call > Details: the same place in a Location row (read here, never written down)
        phone.home()
        phone.keys(f"{phone.CALL_KEY}:1500,{j.LEFT_SOFT}:2000")
        phone.expect("Call history", "Options", "Open")
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options")
        phone.focus_option("Details")
        phone.keys(f"{j.OK}:1500")
        phone.expect("Details", "Location", "Missed")
        if not j.shows(j.read(phone.screen()), place):
            raise j.JourneyError("the call's Details did not show the place in its Location row")
        phone.steps.append("the call's Details showed the same place in a Location row")
        phone.keys(f"{j.BACK}:1200")
        phone.call_history_select()
        phone.delete_ticked(1, "Delete calls?", "1 call")
        if phone.call_log() != before:
            raise j.JourneyError("after Delete the call log is not what it was before the test call")
        phone.steps.append("the test call is deleted, the log as before")
        phone.home()
