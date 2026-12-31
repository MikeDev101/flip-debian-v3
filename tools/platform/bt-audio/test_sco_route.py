#!/usr/bin/python3 -B
"""Bluetooth headset call audio in the audio owner (build/tools/flip-audiod.c, host build with the fake stock HAL):
the `sco` command an audio gateway sends when the headset's SCO link carries audio, and how a call follows it.
Stock references: docs/platform/bluetooth-audio.md. The harness (daemon, jack FIFO, HAL log) is the wired-headset
suite's; HEADSET_SANITIZE=1 builds the daemon with ASan/UBSan.

    python3 -B tools/platform/bt-audio/test_sco_route.py [-k NAME]"""
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
Jack = runpy.run_path(str(ROOT / "tools/acceptance/headset-routing/test_headset_routing.py"),
                      run_name="headset_harness")["Jack"]
PARAMETERS = ("parameters ",)
ROUTES = ("speech open", "speech route", "bt route", "route ")
INVALID = "ERROR invalid audio command\n"
FAILED = "ERROR bluetooth audio failed\n"


class Sco(Jack):
    def setUp(self):
        faults = tempfile.TemporaryDirectory(prefix="sco-faults-")
        self.addCleanup(faults.cleanup)
        self.faults = Path(faults.name) / "faults"
        self.faults.write_text("")
        previous = os.environ.get("FLIP_AUDIO_TEST_FAIL")
        os.environ["FLIP_AUDIO_TEST_FAIL"] = str(self.faults)
        try:
            super().setUp()
        finally:
            if previous is None:
                del os.environ["FLIP_AUDIO_TEST_FAIL"]
            else:
                os.environ["FLIP_AUDIO_TEST_FAIL"] = previous

    def lines(self, prefixes):
        return [line for line in self.log() if line.startswith(prefixes)]

    def levels(self):
        return [line for line in self.log() if line.startswith(("modem_level", "analog_level"))]

    def ok(self, command):
        self.assertEqual(self.request(command), "OK\n", command)

    def assert_clean(self):
        for line in self.log():
            for mark in ("WITHOUT BT_SCO", "LEFT OVER", "WRONG STREAM", "OUTSIDE THE TABLE", "NO CALL", "MUTED"):
                self.assertNotIn(mark, line)


class Link(Sco):
    def test_the_link_is_announced_in_the_stock_order_and_a_call_then_starts_on_it(self):
        self.ok("sco headset nb nrec")
        self.assertEqual(self.lines(PARAMETERS),
                         ["parameters bt_wbs=off", "parameters bt_headset_nrec=on", "parameters BT_SCO=on"])
        self.assertIn(" sco=32 ", self.status())
        self.assertEqual(self.lines(ROUTES), [])                 # no call: nothing opens
        self.ok("call receiver")                                 # the call's baseline is the Bluetooth headset
        self.assertEqual(self.lines(ROUTES), ["bt route 32 8000 nrec 1", "speech open 32"])
        self.assertIn("call=32 ", self.status())
        self.assertEqual(self.earpiece(), "0")                   # SAR head profile: not at the ear
        self.assert_clean()

    def test_the_headset_class_picks_the_stock_device_and_wide_band_and_nrec_reach_the_hal(self):
        for kind, device, band, nrec, rate, on in (("sco", 16, "wb", "no-nrec", 16000, 0),
                                                   ("carkit", 64, "nb", "nrec", 8000, 1),
                                                   ("headset", 32, "wb", "nrec", 16000, 1)):
            self.hal.write_text("")
            self.ok(f"sco {kind} {band} {nrec}")
            self.assertIn(f" sco={device} ", self.status())
            self.assertIn(f"parameters bt_wbs={'on' if band == 'wb' else 'off'}", self.log())
            self.assertIn(f"parameters bt_headset_nrec={'on' if on else 'off'}", self.log())
            self.ok("call receiver")
            self.assertIn(f"bt route {device} {rate} nrec {on}", self.log())
            self.assertIn(f"call={device} ", self.status())
            self.ok("call-idle")
        self.assert_clean()

    def test_the_headset_name_goes_with_nrec_as_stock_sends_it(self):
        self.ok("sco headset nb no-nrec Car Kit 2")
        self.assertEqual(self.lines(PARAMETERS), ["parameters bt_wbs=off",
                                                  "parameters bt_headset_name=Car Kit 2;bt_headset_nrec=off",
                                                  "parameters BT_SCO=on"])
        self.assert_clean()

    def test_malformed_commands_and_names_change_nothing(self):
        for command in ("sco", "sco ", "sco on", "sco headset", "sco headset nb", "sco headset xb nrec",
                        "sco speaker nb nrec", "sco headset nb nrec ", "sco headset  nb nrec", "sco  headset nb nrec",
                        "sco headset nb nrecx", "sco headsetx nb nrec", "sco off now", "sco OFF",
                        "sco headset nb nrec a;BT_SCO=off", "sco headset nb nrec a=b", "sco headset nb nrec a\tb",
                        "sco headset nb nrec " + "n" * 65):
            self.assertEqual(self.request(command), INVALID, command)
        self.assertEqual(self.lines(PARAMETERS), [])
        self.assertIn(" sco=0 ", self.status())
        self.ok("sco headset nb nrec " + "n" * 64)               # the longest name taken


class CallFollows(Sco):
    def test_a_link_during_an_earpiece_call_takes_it_and_its_end_brings_it_back(self):
        self.ok("call receiver")
        self.ok("sco carkit wb no-nrec")
        self.assertIn("call=64 ", self.status())
        self.ok("sco off")
        self.assertEqual(self.lines(PARAMETERS)[-1], "parameters BT_SCO=off")
        self.assertIn("call=1 ", self.status())
        self.assertIn(" sco=0 ", self.status())
        self.assertEqual(self.lines(("speech open", "speech route")),
                         ["speech open 1", "speech route 64", "speech route 1"])
        self.assertEqual(self.earpiece(), "1")
        self.assert_clean()

    def test_a_link_takes_a_loudspeaker_call_and_its_end_goes_to_the_baseline_not_the_loudspeaker(self):
        self.ok("call receiver")
        self.ok("call speaker")
        self.ok("sco headset nb nrec")                           # stock BT_AUDIO_CONNECTED from any route
        self.assertIn("call=32 ", self.status())
        self.ok("sco off")                                       # BT_AUDIO_DISCONNECTED: baseline without Bluetooth
        self.assertIn("call=1 ", self.status())
        self.assert_clean()

    def test_the_link_ending_without_a_call_on_it_leaves_the_call_alone(self):
        self.ok("sco headset nb nrec")
        self.ok("call receiver")
        self.ok("call speaker")                                  # the user's loudspeaker, link still up
        before = self.lines(ROUTES)
        self.ok("sco off")
        self.assertEqual(self.lines(ROUTES), before)
        self.assertIn("call=2 ", self.status())

    def test_the_user_choice_of_the_phone_goes_back_to_the_headset_while_the_link_lasts(self):
        self.ok("sco headset nb nrec")
        self.ok("call speaker")
        self.ok("call receiver")                                 # baseline: the headset, its link still up
        self.assertIn("call=32 ", self.status())

    def test_idle_keeps_the_link_for_the_next_call(self):
        self.ok("sco headset nb nrec")
        self.ok("call receiver")
        self.ok("call-idle")
        self.assertIn("call=0 ", self.status())
        self.assertIn(" sco=32 ", self.status())
        self.ok("call receiver")
        self.assertIn("call=32 ", self.status())


class WiredAndBluetooth(Sco):
    def test_a_wired_plug_takes_a_bluetooth_call_and_its_unplug_brings_it_back(self):
        self.ok("sco headset nb nrec")
        self.ok("call receiver")
        self.plug4()
        self.wait(lambda: "call=4 " in self.status(), "the call on the wired headset")
        self.unplug()                                            # baseline with Bluetooth: the headset link
        self.wait(lambda: "call=32 " in self.status(), "the call back on the Bluetooth headset")
        self.assert_clean()

    def test_a_link_beats_a_plugged_wired_headset_at_the_baseline_and_an_unplug_leaves_it(self):
        self.plug3()
        self.wait(lambda: " jack=8\n" in self.status(), "headphones in")
        self.ok("sco headset nb nrec")
        self.ok("call receiver")
        self.assertIn("call=32 ", self.status())
        before = self.lines(ROUTES)
        self.unplug()
        self.wait(lambda: " jack=0\n" in self.status(), "headphones out")
        self.assertEqual(self.lines(ROUTES), before)             # the Bluetooth call does not move
        self.ok("sco off")                                       # baseline without Bluetooth: the earpiece now
        self.assertIn("call=1 ", self.status())

    def test_an_unplug_never_takes_a_bluetooth_call_to_the_remembered_loudspeaker(self):
        self.plug3()
        self.wait(lambda: " jack=8\n" in self.status(), "headphones in")
        self.ok("call receiver")
        self.ok("call speaker")                                  # the loudspeaker is remembered for an unplug...
        self.ok("sco headset nb nrec")                           # ...but the link takes the call
        self.assertIn("call=32 ", self.status())
        self.unplug()
        self.wait(lambda: " jack=0\n" in self.status(), "headphones out")
        self.assertIn("call=32 ", self.status())

    def test_the_link_ending_returns_the_call_to_a_plugged_wired_headset(self):
        self.ok("sco headset nb nrec")
        self.ok("call receiver")
        self.plug3()
        self.wait(lambda: "call=8 " in self.status(), "the call on the headphones")
        self.ok("call receiver")                                 # baseline with the link up: Bluetooth again
        self.assertIn("call=32 ", self.status())
        self.ok("sco off")
        self.assertIn("call=8 ", self.status())


class Volume(Sco):
    def test_the_bluetooth_call_level_is_the_stock_sco_stream_with_its_default(self):
        self.ok("sco headset nb nrec")
        self.ok("call receiver")
        self.assertIn("modem_level stream 6 device 32 index 7 speech off", self.levels())
        self.assertIn("analog_level stream 6 device 32 index 7 force 0", self.levels())
        self.assert_clean()

    def test_every_stored_value_maps_onto_1_to_15_on_the_headset_and_1_to_7_off_it(self):
        self.ok("sco headset nb nrec")
        self.ok("call receiver")
        seen = []
        for value in range(0, 101):
            self.hal.write_text("")
            self.ok(f"volume {value}")
            analog = [line for line in self.levels() if line.startswith("analog_level")]
            seen.append(int(analog[-1].split()[6]))
        self.assertEqual(seen[0], 1)
        self.assertEqual(seen[-1], 15)
        self.assertEqual(sorted(set(seen)), list(range(1, 16)))
        self.assertEqual(seen, sorted(seen))
        self.ok("sco off")                                       # on the earpiece: the 7-step voice table again
        self.assertIn("analog_level stream 0 device 1 index 7 force 0", self.levels())
        self.assert_clean()

    def test_the_modem_is_told_again_when_only_the_stream_changes(self):
        self.ok("volume 0")                                      # level 1 on both tables
        self.ok("sco headset nb nrec")
        self.ok("call receiver")
        self.assertIn("modem_level stream 6 device 32 index 1 speech off", self.levels())
        self.hal.write_text("")
        self.ok("sco off")
        self.assertIn("modem_level stream 0 device 1 index 1 speech on", self.levels())
        self.assert_clean()


class Refusals(Sco):
    def test_a_refused_parameter_leaves_the_link_unused_and_the_call_where_it_was(self):
        self.ok("call receiver")
        self.faults.write_text("parameters")
        self.assertEqual(self.request("sco headset nb nrec"), FAILED)
        self.assertIn(" sco=0 ", self.status())
        self.assertIn("call=1 ", self.status())
        self.assertEqual(self.lines(ROUTES), ["speech open 1"])         # the call did not move, not even for a moment

    def test_a_refused_reannouncement_takes_the_call_off_the_headset(self):
        self.ok("sco headset nb nrec")
        self.ok("call receiver")
        self.faults.write_text("parameters")
        self.assertEqual(self.request("sco headset wb nrec"), FAILED)
        self.assertIn(" sco=0 ", self.status())
        self.assertIn("call=1 ", self.status())
        self.faults.write_text("")
        self.ok("sco headset wb nrec")                           # announced again: the call goes back
        self.assertIn("call=32 ", self.status())

    def test_a_refused_close_still_takes_the_call_off_the_headset_and_says_so(self):
        self.ok("sco headset nb nrec")
        self.ok("call receiver")
        self.faults.write_text("parameters")
        self.assertEqual(self.request("sco off"), FAILED)
        self.assertIn(" sco=0 ", self.status())
        self.assertIn("call=1 ", self.status())


if __name__ == "__main__":
    unittest.main()
