"""Two calls on the phone, with the two lines a test has: the phone's own voicemail ("1", Call) and the far
end (Google Voice: one Voice account cannot hold two calls). Silent throughout (phone.silent(); the waiting tone plays
in the earpiece, on the call's own stream). A key tone never reaches the voicemail call (a key there could act on the
owner's mailbox): digits are pressed only while the radio's list says the far end's call is the active one, and the
far end decoding exactly those digits proves which call has the speech path.

1. Add call. The far end calls and the phone answers; 2 is pressed (one call, before any hold). Options, Add call, "1",
   Call: the far end's call is held and voicemail dialled beside it. Swap call: the far end active, voicemail held
   (the list); 3. Swap call back. End: voicemail ends and the far end's call is taken back off hold; 6.
2. A waiting call. The far end calls; 18 s later the phone calls voicemail, so the far end's call waits beside it
   (Incoming call, Answer; the voicemail line under it), with the waiting tone. Answer: voicemail held, the far end
   answered ("On hold" under it); 5. End: the far end's call ends and voicemail is taken back; End. (Swap call is
   part 1's: voicemail's 43 s leave no time for it here.)
The far end must decode 236 in the first part and 5 in the second, nothing else. Voicemail hangs up 43 s after it
answers and the far end reaches the phone 27 to 45 s after it dials (once never): a part that fails for those says
so. Both parts run; the calls' rows are removed through Call history at the end (the log is as it was). Nothing is
published: the far end's calls show its real number (screenshots/ keeps no real numbers). Needs
tools/telephony/far-end; no number is printed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import subprocess
import time

import journey as j

END = j.END                                 # the End (power) key: stock TelecomManager.endCall


def listed(phone):
    """(state, direction) of every call the radio adapter lists now, in index order; numbers never leave the phone."""
    out = phone.ssh("tail -n +2 /run/flip-modem.sock.calls 2>/dev/null | "
                    "sed -nE 's/^\\+FLIPCALL: ([0-5]),([01]),([0-9]+),.*/\\3 \\1 \\2/p'; true")
    rows = sorted(tuple(map(int, line.split())) for line in out.splitlines() if line.strip())
    return [(state, direction) for _, state, direction in rows]


def wait_for(phone, what, test, seconds=20):
    deadline = time.monotonic() + seconds
    while True:
        calls = listed(phone)
        if test(calls):
            phone.steps.append(f"the radio lists {what}")
            return calls
        if time.monotonic() > deadline:
            raise j.JourneyError(f"the radio never listed {what} (it lists states {[s for s, _ in calls]})")
        time.sleep(0.5)


def states(*wanted):
    return lambda calls: sorted(s for s, _ in calls) == sorted(wanted)


def press(phone, digit, first_call_incoming):
    calls = listed(phone)
    far_direction = 1 if first_call_incoming else 0
    active = [d for s, d in calls if s == 0]
    if active != [far_direction] or any(s not in (0, 1) for s, _ in calls):
        raise j.JourneyError(f"no key pressed: the active call is not the far end's (calls {calls})")
    phone.keys(f"{j.digit(digit)}:900")
    phone.steps.append(f"{digit} pressed on the far end's call (the list: it is the only active call)")


def report(out, want, phone, what):
    try:
        result = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise j.JourneyError(f"the far end gave no report ({what})")
    if result.get("result") != "connected":
        raise j.JourneyError(f"the far end's call was not connected ({what})")
    report_ = result.get("heard") or {}
    heard = report_.get("digits", "")
    levels = [level for level in report_.get("level_dbfs_per_second", []) if level is not None]
    phone.steps.append(f"the far end decoded {heard!r} ({what}) from {report_.get('streams', 0)} audio streams; "
                       f"{sum(level > -50 for level in levels)} of {len(levels)} seconds above -50 dBFS")
    if heard != want:
        raise j.JourneyError(f"the far end decoded {heard!r}, not {want!r}: the speech path was not where the list said")


def options(phone, item):
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", item)
    phone.focus_option(item)
    phone.keys(f"{j.OK}:700")
    said = j.read(phone.screen())                                      # a refusal is a toast, gone in 2-3 s
    for word in ("busy", "can t", "failed", "unavailable"):        # the screen may name a number: only the word
        if word in said:
            raise j.JourneyError(f"{item}: the phone refused it ({word!r} on the screen)")
    time.sleep(1.8)


class Timing(j.JourneyError):
    """The far end and voicemail missed each other (not the phone): EARLY says which way."""
    def __init__(self, text, early):
        super().__init__(text)
        self.early = early


def waiting(phone):
    """Up to three tries: the far end reaches the phone 7 to 45 s after it dials and voicemail hangs up 43 s after it
    answers, so the phone dials voicemail LEAD s after the far end starts, sooner after an early far end (its call is
    declined) and later after a late one."""
    lead, problems = 18, []
    for _ in range(3):
        try:
            return waiting_once(phone, lead)
        except Timing as missed:
            problems.append(str(missed))
            phone.steps.append(f"timing: {missed}")
            lead = max(0, lead - 10) if missed.early else lead + 10
            time.sleep(8)
    raise j.JourneyError("; ".join(problems))


def waiting_once(phone, lead):
    phone.home()
    far = subprocess.Popen([sys.executable, str(j.VOICE), "call", "--ring", "60", "--hold", "90"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        deadline = time.monotonic() + lead
        while time.monotonic() < deadline:
            if listed(phone):                                          # the far end came first: refuse it, again
                phone.keys(f"{j.BACK}:2500")                           # Decline
                wait_for(phone, "no call", lambda c: not c, 15)
                raise Timing(f"the far end's call came within {lead} s, before the first call", True)
            time.sleep(1)
        phone.keys(f"{j.digit('1')}:400,{phone.CALL_KEY}:3000")      # voicemail
        try:
            wait_for(phone, "the voicemail call connected", lambda c: [s for s, d in c if d == 0] == [0], 20)
        except j.JourneyError:
            if any(d == 1 for _, d in listed(phone)):                  # it rang as Call was pressed: Call answered it
                phone.keys(f"{END}:2500")
                wait_for(phone, "no call", lambda c: not c, 15)
                raise Timing(f"the far end's call came as voicemail was dialled ({lead} s)", True)
            raise
        try:
            wait_for(phone, "a waiting call beside the connected one",
                     lambda c: sorted(s for s, _ in c) in ([0, 4], [0, 5]), 40)
        except j.JourneyError:
            if [s for s, _ in listed(phone)] in ([4], [5]):
                raise Timing("voicemail hung up before the far end's call came", False)
            raise Timing("the far end's call did not reach the phone within 40 s of the first call", False)
        phone.expect("Incoming call", "Answer", "Voicemail", "Connected", timeout=10)
        if "ringback=1" not in phone.ssh("flip-audio-native status").split():
            raise j.JourneyError("no waiting tone on the call's stream while a call waits")
        phone.steps.append("the waiting tone plays on the call's stream (the earpiece)")
        phone.keys(f"{j.OK}:4000")                                     # Answer
        wait_for(phone, "the far end's call answered, voicemail held", lambda c: sorted(c) == [(0, 1), (1, 0)])
        phone.expect("On hold", "Options", "End", timeout=10)
        if "ringback=1" in phone.ssh("flip-audio-native status").split():
            raise j.JourneyError("the waiting tone still plays after the answer")
        press(phone, "5", True)                                        # (Swap call is part 1's: voicemail's 43 s)
        phone.keys(f"{END}:3000")                                      # ends the active call: the far end's
        wait_for(phone, "voicemail alone, taken back off hold", lambda c: c == [(0, 0)], 15)
        phone.expect("Call", "End", absent=("On hold",), timeout=10)
        phone.keys(f"{END}:2500")
        wait_for(phone, "no call", lambda c: not c, 15)
        out, _ = far.communicate(timeout=150)
    finally:
        if far.poll() is None:
            far.kill()
        phone.home()
    report(out, "5", phone, "waiting call")


def adding(phone):
    """The far end calls (the phone answers), then Add call: voicemail beside it."""
    far = subprocess.Popen([sys.executable, str(j.VOICE), "call", "--ring", "60", "--hold", "150"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        phone.home()
        wait_for(phone, "the far end's call ringing", lambda c: [s for s, _ in c] in ([4], [5]), 70)
        phone.expect("Incoming call", "Answer", timeout=10)
        phone.keys(f"{j.OK}:4000")                                     # Answer
        wait_for(phone, "the far end's call answered", states(0), 15)
        time.sleep(2)
        phone.keys(f"{j.digit('2')}:900")                              # a control: one call, before any hold
        phone.steps.append("2 pressed on the far end's call, before any hold")
        options(phone, "Add call")
        phone.expect("Phone", "Call")
        phone.keys(f"{j.digit('1')}:400,{phone.CALL_KEY}:4000")       # voicemail, beside the far end's call
        wait_for(phone, "the far end held and voicemail connected", lambda c: [s for s, _ in c] == [1, 0], 30)
        phone.expect("Voicemail", "On hold", "End", timeout=10)
        options(phone, "Swap call")                                    # the far end active, voicemail held
        wait_for(phone, "the swap: the far end active, voicemail held",
                 lambda c: [s for s, _ in c] == [0, 1], 15)            # index order: the far end's call is first
        phone.keys(f"{j.digit('3')}:900")
        phone.steps.append("3 pressed on the far end's call (the list: it is the active one)")
        options(phone, "Swap call")                                    # back: voicemail active, the far end held
        wait_for(phone, "the swap back", lambda c: [s for s, _ in c] == [1, 0], 15)
        phone.keys(f"{END}:3000")                                      # ends voicemail, the active call
        wait_for(phone, "the far end's call alone, taken back off hold", lambda c: [s for s, _ in c] == [0], 15)
        phone.keys(f"{j.digit('6')}:900")                              # the only call: the far end's
        phone.steps.append("6 pressed on the far end's call (the only call)")
        phone.keys(f"{END}:2500")
        wait_for(phone, "no call", lambda c: not c, 15)
        out, _ = far.communicate(timeout=200)
    finally:
        if far.poll() is None:
            far.kill()
        phone.home()
    report(out, "236", phone, "added call")


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    if phone.ssh("flip-voicemail-number >/dev/null 2>&1; echo $?").strip() != "0":
        raise j.JourneyError("the phone has no voicemail number it can dial")
    if listed(phone):
        raise j.JourneyError("a call is up already")
    before = phone.call_log()
    with phone.silent():
        try:
            failed = []                       # both parts run: a far-end failure in one does not hide the other
            for part in (adding, waiting):    # adding first: the phone calls the far end, which answers at once;
                try:                          # the far end's own call reaches the phone after a varying 27-45 s
                    part(phone)
                except j.JourneyError as error:
                    failed.append(f"{part.__name__}: {error}")
                    phone.steps.append(f"FAILED {part.__name__}: {error}")
            if failed:
                raise j.JourneyError("; ".join(failed))
        finally:
            phone.home()
            remove(phone, before)


def rows(phone, made):
    """How many Call history rows the newest MADE calls fill (stock groups consecutive calls of one number), counted on
    the phone: no number leaves it."""
    out = phone.ssh(f"flip-call-log list-ui 0 2>/dev/null | head -n {made} | cut -f5 | uniq | wc -l")
    return int(out.strip() or 0)


def remove(phone, before):
    made = [row for row in phone.call_log() if row not in before]
    if made:
        phone.call_history_select()
        phone.delete_ticked(rows(phone, len(made)), "Delete calls?", f"{len(made)} calls" if len(made) > 1 else "1 call")
    if phone.call_log() != before:
        raise j.JourneyError("after Delete the call log is not what it was before the test calls")
    phone.steps.append("the test calls' rows are deleted; the call log is as it was")
