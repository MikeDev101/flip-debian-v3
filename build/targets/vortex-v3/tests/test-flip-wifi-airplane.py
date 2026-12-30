#!/usr/bin/env python3
"""Host test of the Vortex flip-wifi's airplane mode memory, with NetworkManager replaced by a stand-in and the real
radio-preference library in a temporary /etc/flip: Wi-Fi on stays on through airplane mode, Wi-Fi turned off while
airplane mode is on is turned off by the next one (and stays off when it ends), turned on again there it stays on
again, and Wi-Fi that was off stays off. Not covered: NetworkManager itself and flip-flight's order (the phone)."""
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "../rootfs/overlay/usr/local/sbin/flip-wifi"
PREFERENCE = HERE / "../../../rootfs-overlay/usr/local/lib/flip/radio-preference"
fails = 0


def check(name, got, want):
    global fails
    if got == want:
        print("ok    " + name)
    else:
        print("FAIL  %s: got %r, expected %r" % (name, got, want))
        fails += 1


with tempfile.TemporaryDirectory() as etc:
    os.environ["FLIP_ETC"] = etc
    state = {"on": False}
    nm = types.ModuleType("vortex_nm")
    nm.Busy = type("Busy", (Exception,), {})
    nm.Failed = type("Failed", (Exception,), {})
    nm.RUNTIME, nm.WIFI = "/nonexistent", "wlan0"
    nm.keyfile_value = nm.load_profile = nm.nmcli = nm.ssid_value = nm.terse = nm.wifi_change = None
    nm.radio = lambda on: state.__setitem__("on", on)
    nm.radio_on = lambda: state["on"]
    sys.modules["vortex_nm"] = nm
    loader = importlib.machinery.SourceFileLoader("flip_wifi", str(SCRIPT))
    wifi = importlib.util.module_from_spec(importlib.util.spec_from_loader("flip_wifi", loader))
    loader.exec_module(wifi)
    wifi.PREFERENCE = str(PREFERENCE)
    wifi.log = lambda text: None

    def airplane(on):
        Path(etc, "flight_mode").write_text("1\n" if on else "0\n")
        return wifi.run(["pause" if on else "resume"])

    check("Wi-Fi on", wifi.run(["up"]), 0)
    check("airplane on: done", airplane(True), 0)
    check("airplane on: Wi-Fi kept on", state["on"], True)
    check("airplane on: on at the next start too", Path(etc, "autostart-wifi").exists(), True)
    check("airplane off: done", airplane(False), 0)
    check("airplane off: Wi-Fi on", state["on"], True)

    airplane(True)
    check("turned off in airplane mode", wifi.run(["down"]), 0)
    check("remembered", Path(etc, "airplane-off-wifi").exists(), True)
    airplane(False)
    check("airplane off: stays off (it was turned off)", state["on"], False)
    wifi.run(["up"])
    airplane(True)
    check("next airplane mode: Wi-Fi turned off", state["on"], False)
    airplane(False)
    check("airplane off: back on", state["on"], True)

    airplane(True)
    wifi.run(["up"])
    check("turned on in airplane mode: forgotten", Path(etc, "airplane-off-wifi").exists(), False)
    airplane(False)
    airplane(True)
    check("next airplane mode: kept on again", state["on"], True)
    airplane(False)

    wifi.run(["down"])
    check("off outside airplane mode: nothing remembered", Path(etc, "airplane-off-wifi").exists(), False)
    airplane(True)
    check("Wi-Fi off stays off in airplane mode", state["on"], False)
    airplane(False)
    check("and after it", state["on"], False)

print("all passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
