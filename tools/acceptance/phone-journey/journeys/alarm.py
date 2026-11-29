"""Clock's alarms on the phone, without a sound: an alarm made at the current time (so it is a day away), seen in
the store, switched off and on, deleted with Cancel first. Runs only when the phone has no alarms, and leaves the
alarm store byte for byte as it found it."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

ALARMS = "/etc/flip/alarms"
MENU_CLOCK = j.digit("9")


def store(phone):
    return phone.ssh(f"sha256sum < {ALARMS}").split()[0]


def run(phone):
    before = store(phone)
    phone.keys(f"{j.OK}:1500,{MENU_CLOCK}:600,{j.OK}:2500")
    phone.expect("Alarm", "No alarms", "New")                      # otherwise it stops: every alarm is its own
    phone.keys(f"{j.OK}:2000")
    phone.expect("New alarm", "Time", "Repeat", "Never", "Sound", "Vibrate", "Save")
    phone.publish("new", "New alarm")
    phone.keys(f"{j.LEFT_SOFT}:400")
    phone.expect("Alarm set for", "Tomorrow", "Options", "Change", timeout=5, absent=("No alarms",))
    phone.publish("set", "Saved: when it will ring")
    on = store(phone)
    if on == before:
        raise j.JourneyError("the alarm is listed but the store did not change")
    phone.steps.append("the store holds the alarm")

    phone.keys(f"{j.OK}:1500")                                     # Change: off
    off = store(phone)
    if off in (before, on):
        raise j.JourneyError("switching the alarm off did not change the store")
    phone.keys(f"{j.OK}:1500")                                     # and on again
    if store(phone) in (before, off):
        raise j.JourneyError("switching the alarm on again did not change the store")
    phone.steps.append("off and on again reached the store")

    for confirm in (False, True):
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Edit", "Delete", "New", "Settings")
        phone.publish("options", "An alarm's Options")
        phone.keys(f"{j.DOWN}:400")
        phone.expect_focus("Delete")
        phone.keys(f"{j.OK}:1500")
        phone.expect("Delete this alarm?", "Cancel")
        phone.publish("delete-question", "Delete asks")
        if not confirm:
            phone.keys(f"{j.RIGHT_SOFT}:1200")
            if store(phone) == before:
                raise j.JourneyError("Cancel deleted the alarm")
            phone.steps.append("Cancel kept the alarm")
            phone.expect("Alarm", "Tomorrow", "Options")
    phone.keys(f"{j.LEFT_SOFT}:300")
    phone.expect("Alarm deleted", "No alarms", timeout=5)
    phone.publish("deleted", "Deleted")
    if store(phone) != before:
        raise j.JourneyError("the alarm store is not byte for byte what it was before the journey")
    phone.steps.append("the alarm store is byte for byte what it was")
