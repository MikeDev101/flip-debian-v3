"""About phone on the phone (docs/ui/about-phone.md, part 1): Settings > About phone is a list; Hardware information
and Software information show what the phone itself answers over the cable: the model, the up time (within a
minute), the Wi-Fi address, the kernel, the system and the stock firmware. Changes nothing. The Hardware page is
not published (it shows the phone's addresses); the Software page is."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import difflib
import re

import journey as j

MENU_SETTINGS = j.digit("6")
PROPS = "/run/android-props"


def prop(phone, name):
    return phone.ssh(f"sed -n 's/^{name}=//p' {PROPS} | head -1").strip()


def about(phone):
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000")
    phone.expect("Settings", "Open", "Back")
    phone.focus_option("About phone", limit=16)
    phone.keys(f"{j.OK}:2000")
    phone.expect("About phone", "My phone number", "Status", "Hardware information", "Software information")


def run(phone):
    model, firmware = prop(phone, "ro.product.model"), prop(phone, "ro.build.version.incremental")
    kernel, debian = phone.ssh("uname -r").strip(), phone.ssh("cat /etc/debian_version").strip()
    address = phone.ssh("cat /sys/class/net/wlan0/address 2>/dev/null; true").strip()
    if not (model and firmware and kernel and debian):
        raise j.JourneyError("the phone does not answer one of: model, stock firmware, kernel, system version")

    about(phone)
    # My phone number: what the page shows is what the phone's own tool answers (neither is printed or published)
    # (the tool is run on its own: a missing tool must stop the journey, not read as "no number")
    told = dict(line.split("\t", 1) for line in phone.ssh("flip-device-identity").splitlines() if "\t" in line)
    if "number" not in told:
        raise j.JourneyError("the phone's identity tool did not answer for the number")
    own = "".join(c for c in told["number"] if c.isdigit())
    phone.expect("My phone number")
    shown = re.sub(r"\D", "", str(j.read(j.Image.open(phone.last))))        # every digit the page shows, in order
    if own and own[-10:] not in shown:
        raise j.JourneyError("My phone number on the page is not the number the phone's own tool answers")
    if not own and not j.shows(j.read(j.Image.open(phone.last)), "Unknown"):
        raise j.JourneyError("the SIM holds no number and the page does not say Unknown")
    phone.steps.append("My phone number is the SIM's own" if own else "the SIM holds no number: Unknown")
    # Status: IMEI, ICCID and the IMS state are what the phone's own tool answers (compared, never printed or published)
    answers = dict(line.split("\t", 1) for line in phone.ssh("flip-device-identity status").splitlines() if "\t" in line)
    phone.focus_option("Status")
    phone.keys(f"{j.OK}:3500")
    phone.expect("Status", "IMEI", "ICCID", "IMS registration state", "Back")
    read = j.read(j.Image.open(phone.last))
    digits = re.sub(r"\D", "", str(read))
    for name in ("imei", "iccid"):
        wanted = re.sub(r"\D", "", answers.get(name, ""))
        if wanted and wanted[-12:] not in digits:
            raise j.JourneyError(f"the {name.upper()} on the Status page is not what the phone's own tool answers")
        if not wanted and not j.shows(read, "Unavailable"):
            raise j.JourneyError(f"the tool has no {name.upper()} and the page does not say Unavailable")
    if answers.get("ims") and not all(j.shows(read, word) for word in answers["ims"].split()):
        raise j.JourneyError("the IMS registration state on the page is not the tool's")
    phone.steps.append("Status: IMEI and ICCID are the modem's own answers; the IMS state is the tool's")
    phone.keys(f"{j.BACK}:1500")
    phone.expect("About phone", "Status", "Hardware information")
    phone.focus_option("Hardware information")
    phone.keys(f"{j.OK}:2500")
    phone.expect("Hardware information", "Model number", model, "Up time", "Wi-Fi MAC address", "Bluetooth address", "Back")
    seen = str(j.read(j.Image.open(phone.last)))
    up = float(phone.ssh("cut -d' ' -f1 /proc/uptime"))
    # the reader gives "3:50:45" as "3 50 45": hours, minutes, seconds after the words "up time"
    times = [int(h) * 3600 + int(m) * 60 + int(s) for h, m, s in re.findall(r"up time (\d{1,4})[ :.]+(\d{2})[ :.]+(\d{2})\b", seen.lower())]
    if not any(abs(shown - up) <= 90 for shown in times):
        raise j.JourneyError("the Up time on the page is not the phone's up time (within 90 seconds)")
    phone.steps.append("Up time is the phone's own, within 90 seconds")
    if address:                                                    # twelve hex digits, read by a screen reader: nearly all must agree
        wanted = address.replace(":", "").lower()
        best = max((difflib.SequenceMatcher(None, wanted, re.sub(r"[^0-9a-z]", "", line.lower())[-12:]).ratio()
                    for line in seen.splitlines()), default=0)
        if best < 0.75:
            raise j.JourneyError("the Wi-Fi MAC address on the page does not read like the interface's own")
        phone.steps.append("the Wi-Fi MAC address reads as the interface's own")
    elif not j.shows(seen, "Unavailable"):
        raise j.JourneyError("the interface has no address and the page does not say Unavailable")

    phone.keys(f"{j.BACK}:1500")
    phone.expect("About phone", "Hardware information", "Software information")
    phone.focus_option("Software information")
    phone.keys(f"{j.OK}:2500")
    phone.expect("Software information", "Kernel version", kernel.split("-")[0], "Software version", "Debian", debian,
                 "Release", "Stock firmware", firmware, "Back")
    phone.publish("software", "Settings > About phone > Software information")
    phone.home()
