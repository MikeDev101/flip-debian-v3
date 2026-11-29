"""The voicemail number goes by "Voicemail" (stock CallerInfo markAsVoiceMail): "1" and Call on the phone
call its voicemail; the call screen names it "Voicemail" (the name alone, no number), and so does its row in Call
history, where Options offers no "Add to contacts" (stock's call log). The call is ended after a few seconds (no key
reaches the mailbox) and its row deleted through Call history: the log is as it was. Silent (phone.silent())."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import journey as j


def run(phone):
    if phone.ssh("flip-voicemail-number >/dev/null 2>&1; echo $?").strip() != "0":
        raise j.JourneyError("the phone has no voicemail number it can dial")
    before = phone.call_log()
    with phone.silent():
        try:
            phone.home()
            phone.keys(f"{j.digit('1')}:400,{phone.CALL_KEY}:5000")
            phone.expect("Call", "Voicemail", "End", timeout=15)
            phone.publish("voicemail-call", "A call to voicemail, by name")
            phone.keys(f"{j.END}:3000")
            for _ in range(20):                                   # the call gone, then Home (End during a call
                if "idle" in phone.ssh("tail -n 1 /run/flip-modem.sock.calls"):   # only ends it, as stock)
                    break
                j.time.sleep(0.5)
            phone.home()
            phone.keys(f"{phone.CALL_KEY}:1500,{j.LEFT_SOFT}:2000")          # the dialler, then its History
            phone.expect("Call history", "Voicemail", timeout=10)
            phone.expect_focus("Voicemail")
            phone.keys(f"{j.LEFT_SOFT}:1200")
            phone.expect("Options", "Details", absent=("Add to contacts",))
            phone.steps.append("its Options offer no Add to contacts")
            phone.keys(f"{j.BACK}:800")
        finally:
            phone.home()
            made = [row for row in phone.call_log() if row not in before]
            if made:
                phone.call_history_select()
                phone.delete_ticked(1, "Delete calls?", f"{len(made)} calls" if len(made) > 1 else "1 call")
    if phone.call_log() != before:
        raise j.JourneyError("after Delete the call log is not what it was before the test call")
    phone.steps.append("the test call's row is deleted; the call log is as it was")
