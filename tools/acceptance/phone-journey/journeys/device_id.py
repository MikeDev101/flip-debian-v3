"""*#06# shows the IMEI as soon as it is typed (stock TeleService SpecialCharSequenceMgr.handleIMEIDisplay): from
Home the code is typed (no Call key), the page "IMEI" opens with the phone's own IMEI (compared with what
flip-device-identity reads from the modem, on the host, never printed) and OK closes it, back to the cleared dialler;
nothing goes to the network. (*#07#, the E-Label, is the journey elabel.) Not published: an IMEI is a real number."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import re

import journey as j

STAR, POUND = 522, 523


def run(phone):
    out = phone.ssh("flip-device-identity status 2>/dev/null; true")
    match = re.search(r"(?m)^imei\t(\d{14,16})$", out)
    if not match:
        raise j.JourneyError("the modem gave no IMEI to compare with")
    imei = match[1]
    phone.home()
    phone.keys(f"{STAR}:300,{POUND}:300,{j.digit('0')}:300,{j.digit('6')}:300,{POUND}:2500")
    phone.expect("IMEI", "OK", timeout=10)
    shown = re.sub(r"\D", "", j.read(phone.screen()))
    if imei not in shown:
        raise j.JourneyError("the page does not show the modem's IMEI")
    phone.steps.append("the IMEI page shows the modem's own IMEI (compared, not printed)")
    phone.keys(f"{j.OK}:1200")
    phone.expect("Phone", "Call", absent=("IMEI",), timeout=8)
    phone.steps.append("OK closed it: back to the dialler, its digits cleared")
    phone.home()
