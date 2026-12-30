#!/usr/bin/env python3
"""Host test of voicemail on "1" on the Vortex: flip-voicemail-number's lookup against the answers ModemManager's plugin
gives (AT+FLIPSIMREAD as vortex-service.c builds it, its 2G headers as test-vortex-parse.c's /vortex/simread checks them
from a USIM's FCP templates) and the policy vortex-mobile-data publishes. Made-up SIM and numbers. Not covered: the
modem's own AT+CRSM answers (the phone), flip-hookd, the dial itself."""
import hashlib
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import sys
import unittest

REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPO / "build/rootfs-overlay/usr/local/lib/flip"), str(REPO / "tools/telephony/voicemail-dial")]
loader = importlib.machinery.SourceFileLoader("vm", str(REPO / "build/rootfs-overlay/usr/local/sbin/flip-voicemail-number"))
vm = importlib.util.module_from_spec(importlib.util.spec_from_loader("vm", loader))
loader.exec_module(vm)

IMSI, ICCID = "001010000000001", "8900000000000000001"
PID = 4321
# the plugin's 2G headers (test-vortex-parse.c): EF UST transparent 10 bytes; EF MBI and EF MBDN linear fixed
HEADERS = {"6F38": "0000000A6F38040000000000020000", "6FC9": "000000046FC9040000000000020104",
           "6FC7": "0000003C6FC704000000000002011E"}


def adn(number, size=30):
    digits = number + "F" * (len(number) % 2)
    bcd = "".join(digits[i + 1] + digits[i] for i in range(0, len(digits), 2))
    tail = f"{len(bcd) // 2 + 1:02X}81{bcd}".ljust(26, "F") + "FF"
    return "FF" * (size - 14) + tail


class Plugin:
    """The command socket as the plugin answers it: one run, one USIM."""
    def __init__(self, mailbox="5550100", run=1):
        self.files = {"6F38": "00000000004000000000", "6FC9": "01000000", "6FC7": adn(mailbox) if mailbox else "FF" * 30}
        self.run, self.asked = run, []

    def __call__(self, command):
        self.asked.append(command)
        if command == "AT+CPIN?":
            return "+CPIN: READY\nOK\n"
        if command == "AT+CIMI":
            return IMSI + "\nOK\n"
        if command == "AT+CRSM=176,12258,0,0,10":
            bcd = "".join(ICCID.ljust(20, "F")[i + 1] + ICCID.ljust(20, "F")[i] for i in range(0, 20, 2))
            return f'+CRSM: 144,0,"{bcd}"\nOK\n'
        if command.startswith("AT+FLIPECC="):
            return '{"candidate":false,"category":0}\nOK\n'
        if command.startswith("AT+FLIPSIMREAD="):
            file, request = command[15:].split(",", 1)
            if file not in self.files:                       # no such file on this card (CPHS)
                return json.dumps({"sw1": 106, "sw2": 130, "data": "", "application": 2,
                                   "session": f"{PID}-{self.run}"}) + "\nOK\n"
            data = HEADERS[file] if request == "meta" else self.files[file]
            if request != "meta":
                assert int(request.rsplit(",", 1)[1]) * 2 == len(data), command
            self.run += file == "6FC7" and self.swap        # a modem reset between two reads
            return json.dumps({"sw1": 144, "sw2": 0, "data": data, "application": 2, "session": f"{PID}-{self.run}"}) + "\nOK\n"
        raise AssertionError(command)

    swap = False


def config(policy=None, imsi=IMSI):
    return {"identity": hashlib.sha256((imsi + ICCID).encode()).hexdigest(), "policy": policy or {}}


def status():
    return PID, 1


class Voicemail(unittest.TestCase):
    def test_the_sims_mailbox_number(self):
        plugin = Plugin()
        self.assertEqual(vm.lookup(plugin, status, config()), "5550100")
        self.assertIn("AT+FLIPSIMREAD=6FC7,record,1,30", plugin.asked)

    def test_no_mailbox_number_and_no_carrier_default_is_not_set(self):
        self.assertEqual(vm.lookup(Plugin(mailbox=""), status, config()), "")

    def test_the_carriers_default_when_the_sim_has_none(self):
        self.assertEqual(vm.lookup(Plugin(mailbox=""), status, config({"default_vm_number_string": "*86"})), "*86")

    def test_another_sims_policy_is_refused(self):
        with self.assertRaises(RuntimeError):
            vm.lookup(Plugin(), status, config(imsi="001010000000002"))

    def test_a_modem_reset_between_reads_is_refused(self):
        plugin = Plugin()
        plugin.swap = True
        with self.assertRaises(RuntimeError):
            vm.lookup(plugin, status, config())


if __name__ == "__main__":
    unittest.main()
