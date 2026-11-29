"""Read-only handset acceptance of Call settings; never changes a network setting.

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
        phone.expect("Call settings", "Answer options", "Call forwarding", "Additional settings")
        phone.publish("categories", "Call settings")
        phone.keys(f"{j.OK}:700")
        phone.expect("Answer options", "Flip open", "Any key", "Auto with handsfree")
        phone.publish("answer-options", "Call answer options")
        phone.keys(f"{j.BACK}:500,{j.DOWN}:150,{j.DOWN}:150,{j.OK}:500")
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
        phone.keys(settings.CALL_SETTINGS + "," + ",".join([f"{j.DOWN}:150"] * 3) + f",{j.OK}:500")
        state = settings.waiting(phone)
        if state is None:
            phone.expect("Additional settings", "Network or SIM card error", timeout=90,
                         absent=("Call waiting", "Off", "Change"))
            phone.publish("waiting-refused", "Call waiting: service unavailable")
            phone.steps.append("call waiting refusal is visible; no network changes sent")
        else:
            phone.expect("Additional settings", "Call waiting", timeout=90)
            phone.steps.append("call waiting read completed; no network changes sent")
        phone.home()
