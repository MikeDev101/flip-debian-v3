"""Settings task journeys on the host (sandboxed /etc/flip persistence, mocked commands).

NOTES:
- not possible on the host: toggling Wi-Fi or Bluetooth switches and seeing the new radio state stick
  (flip-wifi and flip-bt are mocked, and radio_done reloads static mock/flip-settings-info where wifi_enabled=1
  and bluetooth_enabled=0).
- not possible on the host: connecting to a new Wi-Fi network and seeing 'Connected' move to that row
  (flip-wifi connect is mocked and mock/flip-wifi.scan is static).
- not possible on the host: verifying hardware backlight intensity or real screen blanking across wall-clock minutes
  (fb0 is a fake framebuffer; slider value and /etc/flip persistence are checked via the state dump).
"""
import os
import sys

sys.dont_write_bytecode = True
import common

APP = "settings"
OPEN_SETTINGS = common.taps("ok", "6", "ok", wait=350)
OPEN_DISPLAY = OPEN_SETTINGS + common.taps("down", "down", "down", "down", "ok", wait=300)
# Network (first row of Settings), then its fifth row: Airplane mode, Wi-Fi, Available networks, Mobile network, Hotspot
OPEN_HOTSPOT = OPEN_SETTINGS + common.taps("ok", "down", "down", "down", "down", "ok", wait=350)

NOTES = [
    "not possible on the host: toggling Wi-Fi or Bluetooth radio switches (mock/flip-settings-info is static and overwrites radio state on refresh).",
    "not possible on the host: associating with a new Wi-Fi network and seeing scan state update (mock/flip-wifi.scan is static).",
    "not possible on the host: observing physical LCD backlight changes (checked via slider state dump on fake framebuffer).",
]


def _verify_timeout_and_appearance(states, jobs):
    initial = states[8]
    common.check(common.title(initial) == "Display", "expected Display page, got %r" % common.title(initial))
    common.check(common.choices(initial) == [
        {"selected": 2, "options": 6, "open": False, "text": "1 minute"},
        {"selected": 0, "options": 2, "open": False, "text": "Light"},
    ], "unexpected initial Display choices %r" % (common.choices(initial),))
    timeout_open = states[10]
    common.check(common.choices(timeout_open)[0].get("open") is True, "Screen timeout drop-down did not open")
    timeout_picked = states[12]
    common.check(common.choices(timeout_picked)[0] == {"selected": 3, "options": 6, "open": False, "text": "2 minutes"},
                 "Screen timeout did not change to 2 minutes: %r" % (common.choices(timeout_picked),))
    appearance_picked = states[16]
    common.check(common.choices(appearance_picked) == [
        {"selected": 3, "options": 6, "open": False, "text": "2 minutes"},
        {"selected": 1, "options": 2, "open": False, "text": "Dark"},
    ], "Appearance did not change to Dark: %r" % (common.choices(appearance_picked),))
    common.check(common.toast(appearance_picked) == "", "unexpected save error toast %r" % common.toast(appearance_picked))
    reopened = states[18]
    common.check(common.title(reopened) == "Display" and common.choices(reopened) == [
        {"selected": 3, "options": 6, "open": False, "text": "2 minutes"},
        {"selected": 1, "options": 2, "open": False, "text": "Dark"},
    ], "Display choices did not persist across Back and reopen: %r" % (common.choices(reopened),))
    return "changed Screen timeout to '2 minutes' (3) and Appearance to 'Dark' (1), persisted on reopen"


def _verify_toggle_switch(states, jobs):
    # Call vibration, Message vibration, Message previews (settings.c NOTIFY section)
    opened = states[6]
    common.check(common.title(opened) == "Notifications", "expected Notifications page, got %r" % common.title(opened))
    common.check(common.texts(opened, focused=True) == ["Call vibration"], "Call vibration not focused")
    common.check(common.softkeys(opened) == ("", "Change", "Back"),
                 "unexpected Notifications softkeys %r" % (common.softkeys(opened),))
    common.check(common.switches(opened) == [True, True, True],
                 "unexpected initial switches %r" % (common.switches(opened),))
    flipped_off = states[7]
    common.check(common.switches(flipped_off) == [False, True, True],
                 "Call vibration switch did not flip off: %r" % (common.switches(flipped_off),))
    flipped_on = states[8]
    common.check(common.switches(flipped_on) == [True, True, True],
                 "Call vibration switch did not flip back on: %r" % (common.switches(flipped_on),))
    flipped_off_again = states[9]
    reopened = states[11]
    common.check(common.switches(flipped_off_again)[0] is False and common.switches(reopened) == [False, True, True],
                 "toggled switch state did not persist across Back and reopen: %r" % (common.switches(reopened),))
    return "toggled Call vibration True -> False -> True -> False and verified persistence"


def _verify_raise_brightness(states, jobs):
    first = len(OPEN_DISPLAY)
    initial = states[first]
    common.check(common.title(initial) == "Display", "expected Display page, got %r" % common.title(initial))
    before = common.sliders(initial)
    # Stock: ten steps (10%..100%) over fixed backlight levels; the stored 120 is shown as its nearest step, 112 = 50%.
    common.check(before == [{"value": 4, "range": [0, 9]}], "unexpected initial slider %r" % (before,))
    common.check("50%" in common.texts(initial), "expected initial 50%% label, got %r" % (common.texts(initial),))
    after_one = common.sliders(states[first + 1])[0]["value"]
    common.check(after_one == 5 and "60%" in common.texts(states[first + 1]), "one Right: expected 60%%, got %r" % (after_one,))
    top = states[first + 5]
    common.check(common.sliders(top)[0]["value"] == 9 and "100%" in common.texts(top),
                 "five Rights from 50%% must reach 100%%: %r" % (common.sliders(top),))
    past = states[first + 6]
    common.check(common.sliders(past)[0]["value"] == 9 and "100%" in common.texts(past), "Right at 100%% must stay at 100%%")
    return "Brightness 50% -> 60% -> 100% in five presses, stops at 100%"


def _verify_brightness_limits(states, jobs):
    first = len(OPEN_DISPLAY)
    bottom = states[first + 1]
    common.check(common.sliders(bottom)[0]["value"] == 0 and "10%" in common.texts(bottom), "held Left must reach 10%%: %r" % (common.sliders(bottom),))
    still = states[first + 2]
    common.check(common.sliders(still)[0]["value"] == 0, "Left at 10%% must stay at 10%%")
    reopened = states[-1]
    common.check(common.title(reopened) == "Display" and common.sliders(reopened)[0]["value"] == 0 and "10%" in common.texts(reopened),
                 "10%% did not persist across Back and reopen: %r" % (common.sliders(reopened),))
    return "held Left reaches 10% and stops; the step persists across Back and reopen"


def _verify_brightness_own_levels(states, jobs):
    first = len(OPEN_DISPLAY)
    start = states[first]
    common.check(common.sliders(start) == [{"value": 3, "range": [0, 7]}] and "50%" in common.texts(start),
                 "eight levels: the stored 120 must show as the fourth, 50%%: %r" % (common.sliders(start),))
    bottom = states[first + 1]
    common.check(common.sliders(bottom)[0]["value"] == 0 and "12%" in common.texts(bottom), "held Left must reach 12%%: %r" % (common.texts(bottom),))
    up = states[first + 3]
    common.check(common.sliders(up)[0]["value"] == 2 and "37%" in common.texts(up), "two Rights from the lowest: %r" % (common.texts(up),))
    common.check(jobs[-1] == "backlight 3", "the backlight must be at its third level: %r" % (jobs[-1:],))
    return "a backlight of eight levels: eight steps, each writes its own level, the lowest still lit"


def _verify_open_about(states, jobs):
    at_bottom = states[4]
    common.check(common.title(at_bottom) == "Settings" and common.texts(at_bottom, focused=True) == ["About phone"],
                 "held Down in Settings did not stop on About phone: %r" % (common.texts(at_bottom, focused=True),))
    about = states[5]
    common.check(common.title(about) == "About phone", "expected About phone title, got %r" % common.title(about))
    common.check(common.softkeys(about) == ("", "", "Back"), "unexpected About softkeys %r" % (common.softkeys(about),))
    rows = common.info_rows(about)
    by_label = dict(rows)
    common.check([label for label, _ in rows] == ["Model", "Software", "Kernel"],
                 "expected Model, Software, Kernel rows, got %r" % (rows,))
    common.check(by_label["Model"] == "TCL Flip 2", "unexpected Model %r" % by_label.get("Model"))
    common.check(by_label["Software"].startswith("Debian"), "unexpected Software %r" % by_label.get("Software"))
    common.check(by_label["Kernel"] == os.uname().release,
                 "expected Kernel %r, got %r" % (os.uname().release, by_label.get("Kernel")))
    return "About phone shows Model='TCL Flip 2', Software=%r, Kernel=%r" % (by_label["Software"].strip(), by_label["Kernel"])


def _verify_hotspot_switch(states, jobs):
    network = states[4]
    common.check(common.title(network) == "Network" and "Airplane mode" in common.texts(network, focused=True),
                 "Network did not open on Airplane mode: %r" % (common.texts(network, focused=True),))
    row = states[8]
    common.check("Hotspot" in common.texts(row, focused=True) and common.softkeys(row) == ("", "Open", "Back"),
                 "Hotspot row not reached: %r %r" % (common.texts(row, focused=True), common.softkeys(row)))
    page = states[9]
    common.check(common.title(page) == "Hotspot", "expected Hotspot page, got %r" % common.title(page))
    common.check(common.softkeys(page) == ("", "Change", "Back"), "unexpected softkeys %r" % (common.softkeys(page),))
    common.check(common.switches(page)[:1] == [False], "hotspot switch not off: %r" % (common.switches(page),))
    common.check("flip-hotspot status" in jobs and "flip-hotspot start" in jobs,
                 "status/start missing from the job log: %r" % (jobs,))
    return "Network > Hotspot (fifth row) > switch: flip-hotspot start asked"


def _verify_airplane_blocks_hotspot(states, jobs):
    page = states[10]
    common.check(common.title(page) == "Hotspot", "expected Hotspot page, got %r" % common.title(page))
    common.check("Airplane mode" in common.texts(page), "the switch row does not say Airplane mode: %r" % (common.texts(page),))
    common.check(common.softkeys(page) == ("", "", "Back"), "a disabled switch must have no centre key: %r" % (common.softkeys(page),))
    common.check("flip-flight apply" in jobs and "flip-hotspot start" not in jobs,
                 "airplane mode must block the start: %r" % (jobs,))
    return "Airplane mode on, then Hotspot: switch disabled, 'Airplane mode', OK does not start it"


JOURNEYS = [
    common.Journey(
        APP, "change_timeout_and_appearance",
        OPEN_DISPLAY + common.taps("down", "ok", "down", "ok", "down", "ok", "down", "ok", "back", "ok", wait=350),
        _verify_timeout_and_appearance,
    ),
    common.Journey(
        APP, "toggle_switch",
        OPEN_SETTINGS + common.taps("down", "down", "ok", "ok", "ok", "ok", "back", "ok", wait=300),
        _verify_toggle_switch,
    ),
    common.Journey(
        APP, "raise_brightness",
        OPEN_DISPLAY + common.taps("right", "right", "right", "right", "right", "right", wait=250),
        _verify_raise_brightness,
    ),
    common.Journey(
        APP, "brightness_limits",
        OPEN_DISPLAY + [common.hold("left", 2500, wait=350), common.tap("left", wait=300), common.tap("back", wait=350),
                        common.tap("ok", wait=400)],
        _verify_brightness_limits,
    ),
    common.Journey(
        APP, "brightness_own_levels",
        OPEN_DISPLAY + [common.hold("left", 2500, wait=350)] + common.taps("right", "right", wait=250),
        _verify_brightness_own_levels, backlight=8,
    ),
    common.Journey(
        APP, "open_about",
        OPEN_SETTINGS + [common.hold("down", 2400, wait=350), common.tap("ok", wait=400)],
        _verify_open_about,
    ),
    common.Journey(
        APP, "hotspot_switch",
        OPEN_HOTSPOT + common.taps("ok", wait=900),
        _verify_hotspot_switch,
    ),
    common.Journey(
        APP, "airplane_mode_blocks_hotspot",
        OPEN_SETTINGS + common.taps("ok", "ok", wait=600) + common.taps("down", "down", "down", "down", "ok", wait=350)
        + common.taps("ok", wait=900),
        _verify_airplane_blocks_hotspot,
    ),
]
