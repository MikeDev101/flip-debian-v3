#!/usr/bin/env python3
"""The AT handover of scripts/vortex-ccci-at.py (named as the argument) against a made-up modem on a pseudo terminal."""
import contextlib
import importlib.util
import io
import os
import pty
import sys
import tempfile
import threading
import tty

spec = importlib.util.spec_from_file_location("at", sys.argv[1])
at = importlib.util.module_from_spec(spec)
spec.loader.exec_module(at)
at.SIM_S, at.POLL_S, at.ASK, at.ASK_S = 0.6, 0.1, 2, 0.6
BUSY, NONE = "+CME ERROR: 14", "+CME ERROR: 10"


def run(word, answers, pins=("",)):
    """Exit code and the commands sent. The modem answers AT+CPIN? with each of pins in turn, then the last one."""
    master, slave = pty.openpty()
    tty.setraw(slave)
    at.PORT, sent, pins = os.ttyname(slave), [], list(pins)

    def modem():
        text = b""
        os.write(master, b"\r\n+EIND: 128\r\n")         # unsolicited, before anything was asked
        while True:
            try:
                text += os.read(master, 100)
            except OSError:
                return
            while b"\r" in text:
                line, text = text.split(b"\r", 1)
                sent.append(line.decode())
                answer = answers.get(sent[-1]) or (pins.pop(0) if len(pins) > 1 else pins[0])
                os.write(master, ("\r\n%s\r\n" % answer).encode())

    threading.Thread(target=modem, daemon=True).start()
    sys.argv = ["at", word]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = at.main()
    run.printed = out.getvalue()
    return code, sent


switch = tempfile.NamedTemporaryFile("w", suffix="volte")
switch.write("0\n"); switch.flush()
at.VOLTE = switch.name                      # the cases below: VoLTE switched off; its own cases after them
READY = "+CPIN: READY\r\n\r\nOK"
CASES = [("ready at once", "OK", [READY], 0), ("busy, then ready", "OK", [BUSY, BUSY, READY], 0),
         ("busy for ever", "OK", [BUSY], 3), ("no SIM", "OK", [NONE], 4), ("no SIM is said three times", "OK", [NONE, NONE, READY], 0), ("not in a row", "OK", [NONE, NONE, BUSY, NONE, READY], 0), ("locked", "OK", ["+CPIN: SIM PIN\r\n\r\nOK"], 5), ("blocked", "OK", ["+CPIN: SIM PUK\r\n\r\nOK"], 5),
         ("a network's lock", "OK", ["+CPIN: PH-NET PIN\r\n\r\nOK"], 3), ("the second PIN", "OK", ["+CPIN: SIM PIN2\r\n\r\nOK"], 3),
         ("radio refused", "+CME ERROR: 100", [READY], 1), ("profile refused", "OK", [READY], 0, "ERROR")]
status = 0
for name, cfun, pins, want, *profile in CASES:
    code, sent = run("handover", {"AT": "OK", "AT+EDSBP=2": (profile or ["OK"])[0], "AT+CFUN=1": cfun}, pins)
    allowed = sent[:3] == ["AT", "AT+EDSBP=2", "AT+CFUN=1"] and set(sent[3:]) <= {"AT+CPIN?"} and (want != 1 or len(sent) == 3)
    if code != want or not allowed:
        print("%s: exit %s, wanted %s; sent %s" % (name, code, want, sent), file=sys.stderr)
        status = 1

# VoLTE: on by default (no file, or anything but 0), the IMS settings before the radio; off with 0
for name, path, text, ims in [("no file: on", switch.name + ".absent", None, True), ("1: on", switch.name, "1\n", True),
                              ("0: off", switch.name, "0\n", False)]:
    if text is not None:
        with open(path, "w") as f:
            f.write(text)
    at.VOLTE = path
    code, sent = run("handover", {"AT": "OK", "AT+EDSBP=2": "OK", "AT+CFUN=1": "OK"}, [READY])
    wanted = ["AT"] + (list(at.IMS) if ims else []) + ["AT+EDSBP=2", "AT+CFUN=1", "AT+CPIN?"]
    if code != 0 or sent != wanted:
        print("VoLTE %s: exit %s; sent %s" % (name, code, sent), file=sys.stderr)
        status = 1
# the HD Calling options use Wi-Fi now (vortex-ims calling-mode not 0): its bearer in AT+EIMSCFG; else as above
programs = tempfile.TemporaryDirectory()
command = os.path.join(programs.name, "vortex-ims")
path_before = os.environ["PATH"]
os.environ["PATH"] = programs.name + ":" + path_before
at.VOLTE = switch.name + ".absent"
for text, on in (("1", True), ("2", True), ("3", True), ("0", False), ("yes", False), (None, False)):
    if text is None:
        os.unlink(command)
    else:
        with open(command, "w") as f:
            f.write("#!/bin/sh\n[ \"$1\" = calling-mode ] && echo %s\n" % text)
        os.chmod(command, 0o755)
    code, sent = run("handover", {"AT": "OK", "AT+EDSBP=2": "OK", "AT+CFUN=1": "OK"}, [READY])
    cfg = ["AT+EIMSCFG=1,0,1,0,1,1"] if on else ["AT+EIMSCFG=1,0,0,0,1,1"]
    at_cfg = at.IMS.index("AT+EIMSCFG=1,0,0,0,1,1")
    wanted = ["AT"] + at.IMS[:at_cfg] + cfg + at.IMS[at_cfg + 1:] + ["AT+EDSBP=2", "AT+CFUN=1", "AT+CPIN?"]
    if code != 0 or sent != wanted:
        print("calling mode %r: exit %s; sent %s" % (text, code, sent), file=sys.stderr)
        status = 1
os.environ["PATH"] = path_before
at.VOLTE = switch.name
with open(switch.name, "w") as f:
    f.write("0\n")

# airplane mode: the same, with the radio left off (AT+CFUN=4), never AT+CFUN=1
code, sent = run("standby", {"AT": "OK", "AT+EDSBP=2": "OK", "AT+CFUN=4": "OK"}, [READY])
if code != 0 or sent != ["AT", "AT+EDSBP=2", "AT+CFUN=4", "AT+CPIN?"]:
    print("standby: exit %s; sent %s" % (code, sent), file=sys.stderr)
    status = 1

ASK, OFF = "AT+CFUN?", "AT+EFUN=0"


def level(*levels):
    """Answers to AT+CFUN? that move on after AT+EFUN=0."""
    left = list(levels)

    class Modem(dict):
        def get(self, line):
            if line == OFF:
                left[:] = left[1:] or left
                return "OK"
            return "+CFUN: %s\r\n\r\nOK" % left[0] if left[0] is not None else "+CME ERROR: 100"
    return Modem()


# The IMS APN entry: stock's bearer_bitmask, every network with Wi-Fi (IWLAN, Android's network type 18: bit 17)
# included; with 0 the modem has no Wi-Fi entry for IMS and never tries Wi-Fi calling
entry = [c for c in at.IMS if c.startswith('AT+EAPNSET="ims",2,')]
masks = [int(c.split("bearer_bitmask=")[1].split(";")[0]) for c in entry]
if masks != [0x7FFFFFFF] or not masks[0] & (1 << 17):
    print("IMS APN entry: bearer_bitmask %s, wanted stock's 2147483647" % masks, file=sys.stderr)
    status = 1

for name, word, levels, want, wanted in [
        ("off since the start", "off", [0], 0, [ASK]), ("off after a radio-off", "off", [4], 0, [ASK]),
        ("on, turned off", "off", [1, 4], 0, [ASK, OFF, ASK]), ("on, stays on", "off", [1], 5, [ASK, OFF, ASK]),
        ("no answer", "off", [None], 1, [ASK, ASK]), ("only asked", "power", [1], 5, [ASK]), ("asked, off", "power", [0], 0, [ASK])]:
    code, sent = run(word, level(*levels))
    if code != want or sent != wanted:
        print("%s: exit %s, wanted %s; sent %s" % (name, code, want, sent), file=sys.stderr)
        status = 1
sys.exit(status)
