"""Read-only handset acceptance of Settings > Calls; never changes a network setting.

Publishes the category/answer-option pages, and only publishes a service page
when it contains an error rather than a subscriber's forwarding number.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import journey as j


def run(phone):
    settings = j.load("call_settings")
    with phone.silent():
        phone.home()
        phone.keys(settings.CALL_SETTINGS)
        phone.expect("Calls", "Answer options", "Call forwarding")
        phone.publish("categories", "Settings > Calls")
        phone.focus_option("Answer options")                       # by name: HD Calling comes first where the phone has it
        phone.keys(f"{j.OK}:700")
        phone.expect("Answer options", "Flip open", "Any key", "Auto with handsfree")
        phone.publish("answer-options", "Call answer options")
        phone.keys(f"{j.BACK}:900")
        phone.focus_option("Call forwarding")
        phone.keys(f"{j.OK}:500")
        # Opening the page performs reads only. A separate read checks its answer.
        state = settings.forwarding(phone, 0)
        if state is None:
            phone.expect("Call forwarding", "Network or SIM card error", timeout=90)
            phone.publish("forwarding-refused", "Call forwarding: service unavailable")
            phone.steps.append("call forwarding refusal is visible; no network changes sent")
        else:
            phone.expect("Always forward", "When unreachable", timeout=90)
            phone.steps.append("call forwarding rows loaded; numbers kept private; no network changes sent")

        phone.home()
        phone.keys(settings.CALL_SETTINGS)
        phone.focus_option("Call waiting")
        phone.keys(f"{j.OK}:500")
        state = settings.waiting(phone)
        if state is None:
            phone.expect("Call waiting", "Network or SIM card error", timeout=90, absent=("Off", "Change"))
            phone.publish("waiting-refused", "Call waiting: service unavailable")
            phone.steps.append("call waiting refusal is visible; no network changes sent")
        else:
            phone.expect("Call waiting", "During a call", timeout=90)
            phone.steps.append("call waiting read completed; no network changes sent")
        phone.home()
