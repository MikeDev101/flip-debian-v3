"""Settings on the phone: every section of the root list opens and shows its own rows, and a setting changed on the
keypad reaches the phone's store and is put back (Use 24-hour format). Changes nothing that stays."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

MENU_SETTINGS = j.digit("6")
# the root list in order (build/gui/settings.c open_section ROOT), with words only that section shows
SECTIONS = (("Network", ("Airplane mode", "Wi-Fi", "Mobile network")),
            ("Bluetooth & USB", ("Bluetooth", "Pair new device", "Saved devices")),
            ("Calls", ("Answer options", "Speed dial", "Blocked calls", "Call forwarding")),
            ("Sound & vibration", ("Volume", "Ringtone", "Call vibration", "Message tone")),
            ("Notifications", ("lock screen", "Sensitive notifications", "Message previews", "Emergency alerts")),
            ("Display & Home", ("Brightness", "Screen timeout", "Appearance")),
            ("Security", ("Screen lock", "SIM lock")),
            ("System", ("Date & time", "Predictive text", "Battery", "Storage")),
            ("About phone", ("My phone number", "Status", "Hardware information", "Software information")))
SOUND, SYSTEM = 3, 7
# sections kept in the gallery: not Network (the Wi-Fi name, the carrier)
PUBLIC = ("Calls", "Notifications", "Sound & vibration", "Display & Home", "Security", "System")
TIME_FORMAT = "/etc/flip/time_format"


def open_settings(phone, downs):
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000")
    phone.expect("Settings", "Open", "Back")
    phone.keys(",".join([f"{j.DOWN}:250"] * downs) + f",{j.OK}:2000" if downs else f"{j.OK}:2000")


def open_system_page(phone, name):
    """A page of Settings > System, by its row."""
    open_settings(phone, SYSTEM)
    phone.focus_option(name)
    phone.keys(f"{j.OK}:1800")


def run(phone):
    for index, (title, rows) in enumerate(SECTIONS):
        open_settings(phone, index)
        # "&" is not read reliably: the title's words are checked one by one
        phone.expect(*[word for word in title.replace("&", " ").split()], *rows, "Back")
        phone.steps[-1] = f"Settings > {title}: " + phone.steps[-1]
        if title in PUBLIC:
            phone.publish("-".join(title.replace("&", " ").lower().split()), f"Settings > {title}")

    # Sound & vibration: each row does its thing from here (they were under Notifications until 2026-11-20)
    open_settings(phone, SOUND)
    phone.expect("Sound", "vibration", "Volume", "Ringtone", "Open")
    phone.keys(f"{j.OK}:2000")                                     # Volume: the volume control
    phone.expect("Volume", "Test", "Back", absent=("Ringtone",))
    phone.keys(f"{j.BACK}:1500,{j.DOWN}:400")
    phone.expect_focus("Ringtone")
    phone.keys(f"{j.OK}:2000")                                     # Ringtone: the picker; left without choosing
    phone.expect("Ringtone", "Off", "Select", "Back")
    phone.keys(f"{j.BACK}:1500,{j.DOWN}:400")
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

    # The main list's search reaches the rows of every page: "vib" lists Call vibration with its page; OK shows the
    # switch there, focused, and does not change it. Back is the search again.
    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000," + f"{j.digit('8')}:300,{j.digit('4')}:300,{j.digit('2')}:1200")
    phone.expect("Search", "Sound", "Call vibration", "Emergency alerts", "Erase", absent=("Network",))
    phone.publish("search-pages", "Settings: a search finds the rows of every page")
    phone.focus_option("Call vibration", limit=4)
    phone.keys(f"{j.OK}:1800")
    phone.expect("Volume", "Call vibration", "Change", "Back")
    phone.expect_focus("Call vibration")
    if phone.setting("call_vibration")[1].strip() != was:
        raise j.JourneyError("opening Call vibration from the search changed it")
    phone.keys(f"{j.BACK}:1200")
    phone.expect("Search", "Call vibration")

    # System > Battery and Storage: facts only; System > Power: read only (no row is pressed)
    for name, rows in (("Battery", ("Battery level", "Status")), ("Storage", ("Available", "Used", "Total"))):
        open_system_page(phone, name)
        phone.expect(name, *rows, "Back")
        phone.publish(name.lower(), f"Settings > System > {name}")
    open_settings(phone, SYSTEM)
    phone.expect("System", "Date & time")
    phone.focus_option("Power")
    phone.keys(f"{j.OK}:1800")
    phone.expect("Power", "Screen off", "Restart", "Power off", "Select", absent=("Restart interface", "Reboot"))
    phone.publish("power", "Settings > System > Power")
    phone.keys(f"{j.BACK}:1200")

    before = phone.ssh(f"[ -e {TIME_FORMAT} ] && cat {TIME_FORMAT} || echo 12").strip()   # none yet: 12 (shell.c)
    if before not in ("12", "24"):
        raise j.JourneyError("the time format setting holds neither 12 nor 24")
    open_settings(phone, SYSTEM)
    phone.expect("System", "Date & time")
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
