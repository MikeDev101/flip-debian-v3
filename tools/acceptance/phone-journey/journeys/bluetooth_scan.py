"""Bluetooth's device search on the phone, with BlueZ as Android's bluetooth user (docs/platform/privileges.md "Our own
daemons"): Settings > Connected devices > Pair new device searches (10 s, stock's scan) and lists what the phone's
own peer tool lists: "No devices" when it lists none, a row per device otherwise. bluetoothd stays the same process,
with its identity from usr/share/flip/our-identities, the whole time. Never presses the "Bluetooth" row (the switch)
or Turn off; needs Bluetooth on. The list is published only when it shows no device (names are private)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import journey as j

MENU_SETTINGS = j.digit("6")


def daemon(phone):
    """(pid, uid, groups) of bluetoothd, as the phone's kernel reports them."""
    out = phone.ssh("p=$(pgrep -x bluetoothd) && echo $p && sed -n 's/^Uid:\\t\\([0-9]*\\).*/\\1/p; s/^Groups:\\t//p' "
                    "/proc/$p/status; true").split("\n")
    if len(out) < 3 or not out[0].strip():
        raise j.JourneyError("bluetoothd is not running")
    return out[0].strip(), out[1].strip(), sorted(out[2].split())


def run(phone):
    if phone.ssh("test -e /etc/flip/autostart-bt && echo on; true").strip() != "on":
        raise j.JourneyError("Bluetooth is off; this journey does not turn it on")
    want = phone.ssh("awk -F '\\t' '$1 == \"bluetoothd\" {print $2; print $4}' /usr/share/flip/our-identities").split()
    if len(want) != 2:
        raise j.JourneyError("usr/share/flip/our-identities has no bluetoothd row")
    before = daemon(phone)
    if (before[1], before[2]) != (want[0], sorted(want[1].split(","))):
        raise j.JourneyError(f"bluetoothd runs as uid {before[1]} groups {before[2]}, not its row's {want}")
    phone.steps.append(f"bluetoothd runs as its row says: uid {want[0]}, groups {want[1]}")

    phone.home()
    phone.keys(f"{j.OK}:1500,{MENU_SETTINGS}:600,{j.OK}:2000")
    phone.expect("Settings", "Open", "Back")
    phone.focus_option("Connected devices", limit=6)
    phone.keys(f"{j.OK}:2000")
    phone.expect("Connected devices", "Bluetooth", "Pair new device", "USB")
    phone.focus_option("Pair new device")                          # never OK on "Bluetooth": that row is the switch
    phone.keys(f"{j.OK}:1500")
    phone.expect("Scanning", timeout=20.0)                         # flip-bt up, then stock's 10 s scan
    phone.expect("Options", "Back", timeout=40.0, absent=("Scanning", "Turning"))   # then the list
    peers = [line for line in phone.ssh("flip-bt-peers list 2>/dev/null; true").splitlines() if line.strip()]
    seen = j.read(j.Image.open(phone.last))
    if not peers:
        if not j.shows(seen, "No devices"):
            raise j.JourneyError("the peer tool lists no device and the page does not say No devices")
        phone.steps.append("the search found nothing in reach: \"No devices\", as the peer tool lists")
        phone.publish("bluetooth-no-devices", "Settings > Connected devices > Pair new device: nothing in reach")
    else:
        if j.shows(seen, "No devices"):
            raise j.JourneyError(f"the peer tool lists {len(peers)} devices and the page says No devices")
        phone.steps.append(f"the page lists devices; the peer tool lists {len(peers)} (names not recorded)")
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Rescan", "Turn off")                            # Options: read, not pressed
    phone.keys(f"{j.BACK}:800,{j.BACK}:1200")

    after = daemon(phone)
    if after != before:
        raise j.JourneyError(f"bluetoothd changed during the search: {before} -> {after}")
    phone.steps.append("bluetoothd is the same process with the same identity after the search")
    phone.home()
