#!/usr/bin/env python3
"""Minimal mode on the phone, by its own keys (docs/ui/minimal-mode.md):  test-minimal-mode.py SNAPSHOT [PICTURES] [--hotspot]

SNAPSHOT: tests/drm-snapshot.c built for arm64, -static. Silent: nothing is played. The setup pages are shown again and Minimal
mode taken there; what it leaves out is asked of flip-hookd and flip-bt-receive and must be refused; then the switch in
Settings > System is turned off and on again while USB networking (ADB drops for a moment), a terminal and, with
--hotspot, the hotspot run, which must end. The settings found are put back. The lid must be open.
PICTURES: a directory for the setup page, the Menu, the question and the System page (nothing private on them).
"""
import importlib.util
import subprocess
import sys
import time
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("brightness", Path(__file__).with_name("test-brightness.py"))
phone = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(phone)
shell, press, expect, picture = phone.shell, phone.press, phone.expect, phone.picture
SOFT_LEFT, BACK, OK, DOWN, END, FIVE, SIX = 184, 158, 28, 108, 194, 6, 7
KEPT = "/run/minimal-mode-kept"
FILES = "minimal_mode setup_pending menu"
# one request on the interface's socket, as root (flip-hookd serves root as it serves the interface): its wait status
ASK = r'''
import os, socket, struct, sys
args = sys.argv[1:]
with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as s:
    s.connect("/run/flip-ui-hook.sock")
    null = os.open("/dev/null", os.O_RDWR)
    socket.send_fds(s, [b"".join(a.encode() + b"\0" for a in [str(len(args)), *args])], [null] * 3)
    print(struct.unpack("i", s.recv(4))[0])
'''


def restart():
    shell("systemctl reset-failed flip-ui; systemctl restart flip-ui")
    time.sleep(5)


def setting(name):
    return shell("cat /etc/flip/%s 2>/dev/null || echo none" % name)


def ask(*args):
    return int(shell("python3 -I /run/minimal-ask.py " + " ".join(args)))


def reconnect():
    subprocess.run(phone.ADB + ["wait-for-device"], timeout=60, check=True)
    time.sleep(3)


def terminals():
    """The interface's own logins; the console's getty on tty1 gets the keys too and starts others."""
    return shell("pgrep -c -x -P $(pidof flip-hookd) login || true")


def networking():
    return shell("flip-usb status | grep networking").split()[1]


def system_page(minimal):
    press(END)
    time.sleep(1)
    press(OK, FIVE if minimal else SIX, OK, *[DOWN] * 10, OK, DOWN, DOWN)
    time.sleep(0.5)


def main(snapshot, pictures=None, hotspot=False):
    if hotspot and setting("mobile_data") != "1":
        sys.exit("--hotspot needs Mobile data on")
    network_was = networking()
    subprocess.run(phone.ADB + ["push", snapshot, phone.SHOT], check=True, capture_output=True)
    subprocess.run(phone.ADB + ["shell", "cat > /run/minimal-ask.py"], input=ASK, text=True, check=True)
    shell("chmod 0700 %s; rm -rf %s; mkdir -m 0700 %s; cd /etc/flip; for f in %s; do [ ! -e $f ] || cp -p $f %s/; done; rm -f menu"
          % (phone.SHOT, KEPT, KEPT, FILES, KEPT))
    try:
        shell("rm -f /etc/flip/minimal_mode; echo 1 > /etc/flip/setup_pending; chown flip-ui:flip-ui /etc/flip/setup_pending")
        restart()
        if shell("cat /run/flip-device/sim 2>/dev/null || echo 1") == "0":
            press(OK)                                                   # the SIM page of a phone without one
        picture(pictures, "setup")
        press(OK)
        expect("setup: Turn on asks first", setting("minimal_mode"), "none")
        press(OK)
        expect("setup: Turn on takes it", setting("minimal_mode"), "1")
        press(SOFT_LEFT, SOFT_LEFT, SOFT_LEFT, OK)
        time.sleep(1)
        expect("setup: Got it! ends it", setting("setup_pending"), "0")
        press(OK)
        picture(pictures, "menu")
        for left_out in (("flip-hotspot", "start"), ("flip-usb", "set", "tethering", "on"), ("flip-usb", "set", "networking", "on"),
                         ("flip-ffmpeg-live", "-version"), ("/bin/login", "-p", "-f", "root")):
            expect("refused: " + " ".join(left_out), ask(*left_out), -1)
        expect("still answered: flip-hotspot status", ask("flip-hotspot", "status"), 0)
        shell("printf 'x' > /var/lib/flip/media/minimal-test.jpg; chown flip-ui:flip-ui /var/lib/flip/media/minimal-test.jpg")
        expect("a photo is not sent over Bluetooth", shell("runuser -u flip-ui -- /usr/local/sbin/flip-bt-receive send 02:00:00:00:00:01 "
               "/var/lib/flip/media/minimal-test.jpg; echo $?"), "1")
        system_page(True)
        picture(pictures, "system")
        press(OK)
        expect("Settings: off at once", setting("minimal_mode"), "0")
        expect("answered again: flip-ffmpeg-live -version", ask("flip-ffmpeg-live", "-version"), 0)
        press(END)
        time.sleep(1)
        press(OK, 5, OK)                                                # the Menu's fourth app: a terminal
        time.sleep(3)
        expect("a terminal is open", terminals() != "0", True)
        subprocess.run(phone.ADB + ["shell", "systemd-run -q --collect flip-usb set networking on"], timeout=30)
        time.sleep(8)
        reconnect()
        expect("USB networking is on", networking(), "on")
        if hotspot:
            shell("systemd-run -q --collect flip-hotspot start")
            time.sleep(25)
            expect("the hotspot is on", shell("flip-hotspot status | head -1").split()[1], "on")
        system_page(False)
        press(OK)
        picture(pictures, "question")
        expect("it asks first", setting("minimal_mode"), "0")
        press(OK)
        time.sleep(15)
        reconnect()
        expect("on after the question", setting("minimal_mode"), "1")
        expect("the terminal ended", terminals(), "0")
        expect("USB networking ended", networking(), "off")
        expect("the hotspot is off", shell("flip-hotspot status | head -1").split()[1], "off")
    finally:
        shell("cd /etc/flip; rm -f %s; cp -p %s/* . 2>/dev/null; rm -rf %s %s /run/minimal-ask.py /var/lib/flip/media/minimal-test.jpg; true"
              % (FILES, KEPT, KEPT, phone.SHOT))
        restart()
        if networking() != network_was:
            shell("systemd-run -q --collect flip-usb set networking " + network_was)
            time.sleep(8)
            reconnect()
        print("put back: minimal_mode %s, setup_pending %s, USB networking %s"
              % (setting("minimal_mode"), setting("setup_pending"), networking()))


if __name__ == "__main__":
    words = [a for a in sys.argv[1:] if a != "--hotspot"]
    if len(words) not in (1, 2):
        sys.exit(__doc__)
    main(*words, hotspot="--hotspot" in sys.argv)
