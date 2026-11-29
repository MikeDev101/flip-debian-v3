#!/usr/bin/python3 -B
"""Host tests of voicemail_number.py against the stock decisions in TRACE.md. Synthetic numbers only."""
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import voicemail_number as vm


def adn(number, ton=0x81, alpha=b"\xff" * 4, ext=0xFF):
    """An ADN-format record holding number (digits and *#,N;)."""
    table = {c: i for i, c in enumerate("0123456789*#,N;")}
    nibbles = [table[c] for c in number.lstrip("+")]
    if number.startswith("+"):
        ton = 0x91
    if len(nibbles) % 2:
        nibbles.append(0xF)
    body = bytes(nibbles[i] | nibbles[i + 1] << 4 for i in range(0, len(nibbles), 2))
    body = body + b"\xff" * (10 - len(body))
    return alpha + bytes([1 + (len(nibbles) + 1) // 2 if number else 0xFF, ton]) + body + bytes([0xFF, ext])


EMPTY = b"\xff" * 18
CPHS_ON = bytes([0x00, 0x30])
NONE = {}


class DecodeAdn(unittest.TestCase):
    def test_plain_international_and_extended_digits(self):
        self.assertEqual(vm.decode_adn(adn("5550123")), "5550123")
        self.assertEqual(vm.decode_adn(adn("+15550100")), "+15550100")
        self.assertEqual(vm.decode_adn(adn("555,12#*")), "555,12#*")
        self.assertEqual(vm.decode_adn(adn("55501N;2")), "55501N;2")

    def test_twenty_digits_fit_and_odd_length(self):
        self.assertEqual(vm.decode_adn(adn("5" * 20)), "5" * 20)
        self.assertEqual(vm.decode_adn(adn("12345")), "12345")

    def test_empty_short_and_malformed(self):
        self.assertEqual(vm.decode_adn(EMPTY), "")
        self.assertEqual(vm.decode_adn(b"\x02\x81"), "")
        too_long = bytearray(adn("5550123")); too_long[4] = 12
        self.assertEqual(vm.decode_adn(bytes(too_long)), "")

    def test_extension_record_is_never_truncated(self):
        self.assertEqual(vm.decode_adn(adn("5550123", ext=0x01)), "")

    def test_alpha_tag_length_does_not_matter(self):
        self.assertEqual(vm.decode_adn(adn("5550123", alpha=b"VMail\xff\xff\xff")), "5550123")


class SimMailbox(unittest.TestCase):
    def mbdn(self, records):
        return lambda index: records.get(index)

    def test_mbi_points_into_mbdn(self):
        self.assertEqual(vm.sim_mailbox(True, True, b"\x02", self.mbdn({1: adn("5550101"), 2: adn("5550102")}), None, None),
                         ("5550102", "mbdn"))

    def test_mbi_zero_or_ff_uses_cphs_only_when_enabled(self):
        for index in (b"\x00", b"\xff"):
            self.assertEqual(vm.sim_mailbox(True, True, index, self.mbdn({}), CPHS_ON, adn("5550103")), ("5550103", "cphs"))
            self.assertEqual(vm.sim_mailbox(True, True, index, self.mbdn({}), bytes([0, 0x10]), adn("5550103")), ("", "none"))
            self.assertEqual(vm.sim_mailbox(True, True, index, self.mbdn({}), None, adn("5550103")), ("", "none"))

    def test_empty_or_unreadable_mbdn_falls_back_to_cphs(self):
        self.assertEqual(vm.sim_mailbox(True, True, b"\x01", self.mbdn({1: EMPTY}), None, adn("5550104")), ("5550104", "cphs"))
        self.assertEqual(vm.sim_mailbox(True, True, b"\x01", self.mbdn({}), None, adn("5550104")), ("5550104", "cphs"))

    def test_no_mbi_read_on_2g_sim_or_without_service(self):
        self.assertEqual(vm.sim_mailbox(False, True, b"\x01", self.mbdn({1: adn("5550105")}), CPHS_ON, adn("5550106")), ("5550106", "cphs"))
        self.assertEqual(vm.sim_mailbox(True, False, b"\x01", self.mbdn({1: adn("5550105")}), CPHS_ON, adn("5550106")), ("5550106", "cphs"))

    def test_nothing_anywhere(self):
        self.assertEqual(vm.sim_mailbox(True, True, None, self.mbdn({}), None, None), ("", "none"))
        self.assertEqual(vm.sim_mailbox(True, True, b"\x01", self.mbdn({1: EMPTY}), CPHS_ON, EMPTY), ("", "none"))


class Resolve(unittest.TestCase):
    IMSI = "001010123456789"

    def test_sim_number_first(self):
        self.assertEqual(vm.resolve("5550110", None, self.IMSI, {"default_vm_number_string": "123"}, False, True, "5550199"),
                         ("5550110", "sim"))

    def test_user_number_for_this_sim_replaces_the_sim_number(self):
        self.assertEqual(vm.resolve("5550110", ("5550111", self.IMSI), self.IMSI, NONE, False, True, ""), ("5550111", "user"))

    def test_user_number_for_another_sim_is_ignored(self):
        self.assertEqual(vm.resolve("5550110", ("5550111", "001010999999999"), self.IMSI, NONE, False, True, ""), ("5550110", "sim"))
        self.assertEqual(vm.resolve("5550110", ("5550111", "001010999999999"), None, NONE, False, True, ""), ("5550110", "sim"))

    def test_user_cleared_number_for_this_sim_falls_to_carrier(self):
        self.assertEqual(vm.resolve("5550110", ("", self.IMSI), self.IMSI, {"default_vm_number_string": "123"}, False, True, ""),
                         ("123", "carrier"))

    def test_carrier_default_only_when_nothing_earlier(self):
        self.assertEqual(vm.resolve("", None, self.IMSI, {"default_vm_number_string": "*86"}, False, True, ""), ("*86", "carrier"))

    def test_roaming_variants(self):
        config = {"default_vm_number_string": "121", "default_vm_number_roaming_string": "+15550120",
                  "default_vm_number_roaming_and_ims_unregistered_string": "+15550121"}
        self.assertEqual(vm.resolve("", None, None, config, False, False, ""), ("121", "carrier"))
        self.assertEqual(vm.resolve("", None, None, config, True, True, ""), ("+15550120", "carrier-roaming"))
        self.assertEqual(vm.resolve("", None, None, config, True, False, ""), ("+15550121", "carrier-roaming-ims-unregistered"))
        only_roaming = {"default_vm_number_roaming_string": "+15550120"}
        self.assertEqual(vm.resolve("", None, None, only_roaming, True, False, ""), ("+15550120", "carrier-roaming"))
        self.assertEqual(vm.resolve("", None, None, only_roaming, False, False, ""), ("", "none"))
        ims_only = {"default_vm_number_string": "121", "default_vm_number_roaming_and_ims_unregistered_string": "+15550121"}
        self.assertEqual(vm.resolve("", None, None, ims_only, True, True, ""), ("121", "carrier"))

    def test_roaming_never_overrides_a_sim_number(self):
        config = {"default_vm_number_roaming_string": "+15550120"}
        self.assertEqual(vm.resolve("5550110", None, None, config, True, False, ""), ("5550110", "sim"))

    def test_own_number(self):
        own = {"config_telephony_use_own_number_for_voicemail_bool": True}
        self.assertEqual(vm.resolve("", None, None, own, False, True, "+15550130"), ("+15550130", "own-number"))
        self.assertEqual(vm.resolve("", None, None, own, False, True, ""), ("", "none"))
        self.assertEqual(vm.resolve("5550110", None, None, own, False, True, "+15550130"), ("5550110", "sim"))

    def test_national_own_number(self):
        nocountry = {"config_telephony_nocountry_number_for_voicemail_bool": True}
        self.assertEqual(vm.resolve("", None, None, nocountry, False, True, "+15550131", national=lambda n: n[2:]),
                         ("5550131", "own-number-national"))
        self.assertEqual(vm.resolve("", None, None, nocountry, False, True, "+15550131"), ("", "unsupported-national-own-number"))
        self.assertEqual(vm.resolve("", None, None, nocountry, False, True, "x", national=lambda n: None), ("", "none"))

    def test_nothing(self):
        self.assertEqual(vm.resolve(None, None, None, NONE, True, False, None), ("", "none"))


class DialString(unittest.TestCase):
    VERIZON = ["*611:+15550140", "*86:+1MDN"]

    def test_exact_match_only(self):
        self.assertEqual(vm.dial_string("*611", self.VERIZON, "5550150"), "+15550140")
        self.assertEqual(vm.dial_string("*6111", self.VERIZON, "5550150"), "*6111")
        self.assertEqual(vm.dial_string("5550123", self.VERIZON, "5550150"), "5550123")

    def test_mdn(self):
        self.assertEqual(vm.dial_string("*86", self.VERIZON, "5550150"), "+15550150")
        self.assertEqual(vm.dial_string("*86", self.VERIZON, "+15550150"), "+15550150")
        self.assertEqual(vm.dial_string("*86", self.VERIZON, ""), "*86")
        self.assertEqual(vm.dial_string("*86", self.VERIZON, None), "*86")

    def test_short_dialled_strings_are_never_replaced(self):
        self.assertEqual(vm.dial_string("86", ["86:+15550140"], ""), "86")

    def test_first_match_wins_and_malformed_entries(self):
        self.assertEqual(vm.dial_string("*86", ["*86:111", "*86:222"], ""), "111")
        self.assertEqual(vm.dial_string("*86", ["*86:", "*86:222"], ""), "222")      # Java drops the trailing empty part
        self.assertEqual(vm.dial_string("*86", ["*86::9", "*86:222"], ""), "*86")    # an empty target stops the search
        self.assertEqual(vm.dial_string("*86", [":111", "nonsense", None, "*86:333"], ""), "333")
        self.assertEqual(vm.dial_string("*86", [], ""), "*86")
        self.assertEqual(vm.dial_string("*86", None, ""), "*86")


class NoMwiInput(unittest.TestCase):
    def test_no_function_takes_voicemail_waiting_state(self):
        import inspect
        for function in (vm.resolve, vm.sim_mailbox, vm.dial_string):
            names = " ".join(inspect.signature(function).parameters)
            self.assertNotRegex(names, r"mwi|wait|count|unread")


if __name__ == "__main__":
    unittest.main(verbosity=1)
