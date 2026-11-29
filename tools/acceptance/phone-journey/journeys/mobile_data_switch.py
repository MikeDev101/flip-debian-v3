"""Settings > Network > Mobile network > Mobile data, off and back on (docs/platform/privileges.md "Our own daemons"):
the switch's store is written 0640 group radio, so flip-mobiled (stock's radio user) reads it, and its report follows
the switch ("off", then what it said before). The switch is put back byte for byte whatever happens. Not published
(the page names the carrier)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import time

import journey as j

MENU_SETTINGS = j.digit("6")


def report(phone):
    return phone.ssh("cat /run/flip-mobile-data 2>/dev/null; true").strip()


def stored(phone):
    """(mode, group, value) of the switch's store."""
    out = phone.ssh("stat -c '%a %g' /etc/flip/mobile_data; cat /etc/flip/mobile_data").split()
    return out[0], out[1], out[2] if len(out) > 2 else ""


def follows(phone, word, timeout=20):
    deadline = time.monotonic() + timeout
    while report(phone) != word:
        if time.monotonic() > deadline:
            raise j.JourneyError(f"flip-mobiled did not report {word!r} (it says {report(phone)!r})")
        time.sleep(1)


def run(phone):
    held = phone.setting("mobile_data")
    if not held or held[1].strip() != b"1":
        raise j.JourneyError("Mobile data is not on; this journey turns it off and back on")
    before = report(phone)
    try:
        phone.home()
        phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000,{j.OK}:2000")        # Settings, Network
        phone.expect("Network", "Airplane mode", "Mobile network")
        phone.focus_option("Mobile network", unless=("Airplane",))
        phone.keys(f"{j.OK}:2000")
        phone.expect("Mobile network", "Mobile data", "Roaming")
        phone.expect_focus("Mobile data")
        phone.keys(f"{j.OK}:1500")
        mode, group, value = stored(phone)
        if (mode, group, value) != ("640", "1001", "0"):
            raise j.JourneyError(f"Mobile data off: the store is mode {mode} group {group} value {value!r}, "
                                 "not 640, radio, 0")
        follows(phone, "off")
        phone.steps.append("off: the store is 0640 group radio and holds 0; flip-mobiled (radio) reports off")
        phone.keys(f"{j.OK}:1500")
        if stored(phone) != ("640", "1001", "1"):
            raise j.JourneyError("Mobile data on again: the store is not 0640, radio, 1")
        follows(phone, before)
        phone.steps.append(f"on again: the store holds 1; flip-mobiled reports {before!r} as before")
    finally:
        if phone.setting("mobile_data") != held:
            phone.setting_put("mobile_data", held)
            phone.steps.append("the switch's store put back as it was")
    phone.home()
