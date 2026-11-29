"""Power-off charging on the phone (docs/platform/power-off-charging.md): switched off with the cable in, the phone
comes back in the bootloader's charging mode, and runs flip-charger in runlevel 4 with none of the radio, Wi-Fi,
Bluetooth, hotspot, mobile data or GUI. Its screen is stock's own pictures (the digits compared pixel for pixel
with stock's digit pictures for the level the battery reports); it goes dark after 6 s, a key lights it, the lid
closed moves it to the outer display (a stock frame there too) and back; the power key held more than 0.5 s
starts the normal system again when the battery is above 3.45 V (stock kpoc_charger's rule). Needs the USB cable (the charger); unplugging it (the 3 s power-off) needs a person and is not
covered here."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import subprocess
import time

import journey as j

PICTURES = "/opt/android/media/charger"
NOT_IN_CHARGING = ("flip-ui", "flip-rild", "bluetoothd", "flip-hotspotd", "flip-mobiled", "wpa_supplicant")


def running(phone, name):
    return phone.ssh(f"pgrep -x {name} >/dev/null && echo yes || echo no").strip() == "yes"


def light(phone, name):
    return phone.ssh(f"cat /sys/class/leds/{name}/brightness").strip()


def wait_for(check, what, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.5)
    raise j.JourneyError(f"not seen within {seconds} s: {what}")


def picture(phone, index, width, height):
    from PIL import Image
    return Image.frombytes("RGBA", (width, height), phone.ssh(f"cat {PICTURES}/{index:02d}.bgra", binary=True),
                           "raw", "BGRA").convert("RGB")


def run(phone):
    if phone.ssh("cat /sys/class/power_supply/charger/online").strip() != "1":
        raise j.JourneyError("no charger online: this journey needs the USB cable in")
    if phone.ssh("cat /run/flip-root").strip() != "main":
        raise j.JourneyError("the phone is not on the main root")
    before = phone.boot_id()
    phone.ssh("nohup /sbin/poweroff >/dev/null 2>&1 </dev/null &")
    phone.steps.append("switched off with the cable in")
    try:
        phone.come_back(before, "in charging mode")
        check_charging(phone)
        before = phone.boot_id()
        # the power key pressed and held: flip-charger restarts the phone after 2 s, before any release could be sent
        subprocess.run([sys.executable, str(j.TOOLS / "key-send.py"), "116", "1"], check=True, capture_output=True)
        phone.steps.append("power key held")
        phone.come_back(before, "after the power key")
    except BaseException:
        # whatever happened: back to the normal system if the phone is still charging
        if (phone.boot_id() and phone.ssh("cat /run/flip-boot-mode 2>/dev/null; true").strip() in ("8", "9")):
            subprocess.run([str(j.FLIP), "reboot"], capture_output=True, timeout=60)
        raise
    mode = phone.ssh("cat /run/flip-boot-mode").strip()
    level = phone.ssh("runlevel").split()[-1]
    if mode != "0" or level != "2":
        raise j.JourneyError(f"after the power key: boot mode {mode}, runlevel {level}, not the normal system")
    wait_for(lambda: running(phone, "flip-ui"), "the GUI after the normal start", 90)
    phone.steps.append("the normal system started: boot mode 0, runlevel 2, the GUI running")


def check_charging(phone):
    mode = phone.ssh("cat /run/flip-boot-mode").strip()
    level = phone.ssh("runlevel").split()[-1]
    if mode not in ("8", "9") or level != "4":
        raise j.JourneyError(f"boot mode {mode}, runlevel {level}: not power-off charging")
    phone.steps.append(f"the bootloader started charging (boot mode {mode}); Debian in runlevel 4")
    wait_for(lambda: running(phone, "flip-charger"), "flip-charger", 60)
    present = [name for name in NOT_IN_CHARGING if running(phone, name)]
    if present:
        raise j.JourneyError("running in charging mode: " + " ".join(present))
    phone.steps.append("flip-charger runs; none of " + ", ".join(NOT_IN_CHARGING))
    for name in ("fuelgauged", "flip-batt-guard"):                 # the real level, and the battery's safety
        if not running(phone, name):
            raise j.JourneyError(f"{name} is not running in charging mode")
    phone.steps.append("the fuel gauge and the battery guard run")

    phone.keys(f"{j.digit('2')}:1")                               # light it (the start's 6 s may be over)
    wait_for(lambda: light(phone, "lcd-backlight") not in ("", "0"), "the main display lit by a key", 5)
    capacity = int(phone.ssh("cat /sys/class/power_supply/battery/capacity"))
    shot = phone.screen()
    if 10 <= capacity <= 99:
        for slot, value in enumerate((capacity // 10, capacity % 10)):
            region = shot.crop((92 + 16 * slot, 67, 108 + 16 * slot, 90))
            if region.tobytes() != picture(phone, 4 + value, 16, 23).tobytes():
                raise j.JourneyError(f"the screen's digit {slot + 1} is not stock's picture of {value} ({capacity} %)")
        if shot.crop((124, 67, 144, 90)).tobytes() != picture(phone, 14, 20, 23).tobytes():
            raise j.JourneyError("the screen's percent sign is not stock's")
        phone.steps.append(f"the screen shows {capacity} % in stock's digit pictures, pixel for pixel")
    elif capacity >= 100:
        if shot.convert("RGB").tobytes() != picture(phone, 37, 240, 320).tobytes():
            raise j.JourneyError("at 100 % the screen is not stock's full-battery picture")
        phone.steps.append("the screen is stock's full-battery picture (100 %), pixel for pixel")
    else:
        phone.steps.append(f"the battery is at {capacity} %: the low-battery frames, not compared")
    phone.publish("power-off-charging", "Charging while switched off")

    wait_for(lambda: light(phone, "lcd-backlight") == "0", "the main display dark after 6 s", 12)
    phone.steps.append("dark after 6 s")
    phone.keys(f"{j.digit('5')}:1")
    wait_for(lambda: light(phone, "lcd-backlight") not in ("", "0"), "lit again by a key", 5)
    phone.steps.append("a key lights it again")

    phone.lid(True, 0)
    wait_for(lambda: light(phone, "subbacklight") not in ("", "0") and light(phone, "lcd-backlight") == "0",
             "the outer display lit and the main one dark with the lid closed", 5)
    outer = phone.ssh("cat /dev/fb1", binary=True)[:128 * 128 * 2]
    frames = [phone.ssh(f"cat {PICTURES}/{i:02d}.bgra", binary=True) for i in range(44, 56)]
    def rgb565(bgra):
        return b"".join(((((bgra[k + 2] << 16 | bgra[k + 1] << 8 | bgra[k]) >> 8 & 0xf800) |
                          ((bgra[k + 1]) << 3 & 0x07e0) | (bgra[k] >> 3)).to_bytes(2, "little"))
                        for k in range(0, len(bgra), 4))
    if outer not in [rgb565(f) for f in frames]:
        raise j.JourneyError("the outer display does not show one of stock's outer charging pictures")
    phone.steps.append("lid closed: the outer display shows a stock charging frame, the main one is dark")
    phone.lid(False, 0)
    wait_for(lambda: light(phone, "lcd-backlight") not in ("", "0") and light(phone, "subbacklight") == "0",
             "the main display back with the lid open", 5)
    phone.steps.append("lid open: the main display again")
