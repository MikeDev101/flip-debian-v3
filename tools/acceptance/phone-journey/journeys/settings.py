"""Settings on the phone: every section of the root list opens and shows its own rows, and a setting changed on the
keypad reaches the phone's store and is put back (Use 24-hour format). Changes nothing that stays."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

MENU_SETTINGS = j.digit("6")
# the root list in order (build/gui/settings.c open_section ROOT), with words only that section shows
SECTIONS = (("Network", ("Airplane mode", "Wi-Fi", "Mobile network")),
            ("Connected devices", ("Bluetooth", "Pair new device", "USB")),
            ("Notifications", ("Emergency alerts", "Message previews", "lock screen")),
            ("Sound & vibration", ("Volume", "Ringtone", "Message tone", "Call vibration")),
            ("Display", ("Brightness", "Screen timeout", "Appearance")),
            ("Battery", ("Battery level", "Status")),
            ("Shortcuts", ("Shortcuts",)),              # empty or not: the person's own
            ("Language & input", ("Language", "English", "Predictive text")),
            ("Security", ("Screen lock",)),
            ("Storage", ("Available", "Used", "Total")),
            ("System", ("Date & time", "Power")),
            ("Call settings", ("Answer options", "Speed dial", "Call forwarding")),   # since 2026-11-23 (settings.c)
            ("About phone", ("My phone number", "Status", "Hardware information", "Software information")))
# sections kept in the gallery: not the root or Network (the Wi-Fi name, the carrier), not Call settings (Speed dial holds contacts)
PUBLIC = ("Notifications", "Sound & vibration", "Display", "Battery", "Language & input", "Security", "Storage", "System")
TIME_FORMAT = "/etc/flip/time_format"


def open_settings(phone, downs):
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000")
    phone.expect("Settings", "Open", "Back")
    phone.keys(",".join([f"{j.DOWN}:250"] * downs) + f",{j.OK}:2000" if downs else f"{j.OK}:2000")


def run(phone):
    for index, (title, rows) in enumerate(SECTIONS):
        open_settings(phone, index)
        # "&" is not read reliably: the title's words are checked one by one
        phone.expect(*[word for word in title.replace("&", " ").split()], *rows, "Back")
        phone.steps[-1] = f"Settings > {title}: " + phone.steps[-1]
        if title in PUBLIC:
            phone.publish("-".join(title.replace("&", " ").lower().split()), f"Settings > {title}")

    # Sound & vibration: each row does its thing from here (they were under Notifications until 2026-11-20)
    open_settings(phone, 3)
    phone.expect("Sound", "vibration", "Volume", "Ringtone", "Open")
    phone.keys(f"{j.OK}:2000")                                     # Volume: the volume control
    phone.expect("Volume", "Test", "Back", absent=("Ringtone",))
    phone.keys(f"{j.BACK}:1500,{j.DOWN}:400")
    phone.expect_focus("Ringtone")
    phone.keys(f"{j.OK}:2000")                                     # Ringtone: the picker; left without choosing
    phone.expect("Ringtone", "Off", "Select", "Back")
    phone.keys(f"{j.BACK}:1500,{j.DOWN}:300,{j.DOWN}:400")
    phone.expect_focus("Call vibration")
    switch = phone.setting("call_vibration")
    was = (switch[1].strip() if switch else b"1")
    phone.keys(f"{j.OK}:1500")
    if phone.setting("call_vibration")[1].strip() != (b"0" if was == b"1" else b"1"):
        raise j.JourneyError("Call vibration was pressed and the store did not change")
    phone.keys(f"{j.OK}:1500")
    if phone.setting("call_vibration")[1].strip() != was:
        raise j.JourneyError("Call vibration was not put back")
    phone.steps.append("Sound & vibration: Volume and Ringtone open, Call vibration changed the store and is put back")

    # Network > Mobile network: the facts under the two switches are reached with Down (the last ones lie below the
    # page), and a switch scrolled out of view is not acted on. Not published (the carrier's names).
    roaming = phone.setting("data_roaming")
    open_settings(phone, 0)
    phone.expect("Network", "Airplane mode", "Mobile network")
    phone.focus_option("Mobile network")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Mobile network", "Mobile data", "Roaming", "Carrier", absent=("MMS APN",))
    phone.keys(f"{j.DOWN}:500")
    phone.expect_focus("Roaming")
    phone.keys(f"{j.DOWN}:500,{j.DOWN}:500,{j.DOWN}:900")
    phone.expect("Mobile network", "IMS APN", "MMS APN", "Back")
    # The switch leaves the screen only when the facts under it are longer than the rest of the page (long APN
    # names); with short ones the page ends with a sliver of the Roaming row still in view, and Change stays on it
    # (build/gui/shell.c focus_out_of_view: only a row wholly out of view loses its key).
    if j.shows(j.read(phone.screen()), "Change"):
        phone.steps.append("Mobile network: Down reaches the facts; the page is too short to scroll the switch away")
    else:
        phone.keys(f"{j.OK}:1500")                                 # nothing is on the screen to act on
        try:
            phone.expect("Mobile network", "MMS APN", absent=("Allow",))
        except j.JourneyError:
            phone.keys(f"{j.RIGHT_SOFT}:1200")                     # a question came up after all: Cancel it
            raise
        if phone.setting("data_roaming") != roaming:
            raise j.JourneyError("OK with the Roaming switch out of view changed the roaming setting")
        phone.steps.append("Mobile network: Down reaches the facts below the page; OK does nothing while the switch is out of view")
    phone.keys(f"{j.UP}:900")
    phone.expect_focus("Roaming")
    phone.keys(f"{j.BACK}:1200")

    # System > Power: read only (no row is pressed)
    open_settings(phone, 10)
    phone.expect("System", "Date & time", "Power")
    phone.focus_option("Power")
    phone.keys(f"{j.OK}:1800")
    phone.expect("Power", "Screen off", "Restart", "Power off", "Select", absent=("Restart interface", "Reboot"))
    phone.publish("power", "Settings > System > Power")
    phone.keys(f"{j.BACK}:1200")

    before = phone.ssh(f"[ -e {TIME_FORMAT} ] && cat {TIME_FORMAT} || echo 12").strip()   # none yet: 12 (shell.c)
    if before not in ("12", "24"):
        raise j.JourneyError("the time format setting holds neither 12 nor 24")
    open_settings(phone, 10)                                       # System
    phone.expect("System", "Date & time", "Power")
    phone.keys(f"{j.OK}:2000")
    phone.expect("Date", "time", "Automatic date", "Set date", "Change")
    phone.publish("date-time", "Settings > System > Date & time")
    phone.keys(",".join([f"{j.DOWN}:250"] * 8))                    # the last row, whatever is disabled above it
    phone.expect_focus("Use 24-hour format")                       # OK changes only this
    phone.keys(f"{j.OK}:1500")
    changed = phone.ssh(f"cat {TIME_FORMAT}").strip()
    if changed != ("24" if before == "12" else "12"):
        raise j.JourneyError("Use 24-hour format was pressed and the store did not change")
    phone.steps.append("Use 24-hour format changed the store")
    phone.expect_focus("Use 24-hour format")
    phone.keys(f"{j.OK}:1500")
    if phone.ssh(f"cat {TIME_FORMAT}").strip() != before:
        raise j.JourneyError("the time format was not put back")
    phone.steps.append("and it is put back")
    phone.expect("Use 24-hour format", "Back")
