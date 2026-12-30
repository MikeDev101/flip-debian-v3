#!/usr/bin/env python3
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[3] / "build/rootfs-overlay/usr/local/sbin/flip-bt-peers"
loader = importlib.machinery.SourceFileLoader("flip_bt_peers", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
bt = importlib.util.module_from_spec(spec)
sys.modules[loader.name] = bt
loader.exec_module(bt)

FIRST = "02:00:00:00:00:01"
SECOND = "02:00:00:00:00:02"
THIRD = "02:00:00:00:00:03"


def path(address):
    return bt.ADAPTER + "/dev_" + address.replace(":", "_")


def typed(signature, data):
    return {"type": signature, "data": data}


def device(address, alias="Test device", paired=False, connected=False, trusted=False, bonded=None, uuids=()):
    return path(address), {bt.DEVICE: {
        "Adapter": typed("o", bt.ADAPTER), "Address": typed("s", address),
        "Alias": typed("s", alias), "Paired": typed("b", paired),
        "Bonded": typed("b", paired if bonded is None else bonded),
        "Connected": typed("b", connected), "Trusted": typed("b", trusted),
        "UUIDs": typed("as", list(uuids)),
    }}


def snapshot(*devices, powered=True, pairable=True):
    objects = {bt.ADAPTER: {bt.ADAPTER_INTERFACE: {
        "Powered": typed("b", powered), "Pairable": typed("b", pairable), "PairableTimeout": typed("u", 9),
    }}}
    objects.update(devices)
    return reply(0, json.dumps(typed("a{oa{sa{sv}}}", [objects])).encode())


def reply(code, output=b""):
    return subprocess.CompletedProcess([], code, output)


def helper(available=True, paired=None, bonded=False, connected=False, trusted=False):
    """flip-bt-pair --print-props output (write_typed_props_fd in flip_bt_pair.c)."""
    flag = lambda b: "true" if b else "false"
    paired = bonded if paired is None else paired
    return reply(0, (f"op_id:t=1\naddress:s={FIRST}\navailable:b={flag(available)}\npaired:b={flag(paired)}\n"
                     f"bonded:b={flag(bonded)}\nconnected:b={flag(connected)}\ntrusted:b={flag(trusted)}\n"
                     "outcome:s=paired\ncancel_reason:s=none\nbluez_error:s=\n").encode())


class PeerTests(unittest.TestCase):
    def setUp(self):
        etc = tempfile.TemporaryDirectory()
        self.addCleanup(etc.cleanup)
        self.choices = Path(etc.name) / "bt-autoconnect"
        env = patch.dict(bt.os.environ, {"FLIP_ETC": etc.name})
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, args, replies):
        output = io.StringIO()
        with patch.object(bt.subprocess, "run", side_effect=replies) as run, contextlib.redirect_stdout(output):
            status = bt.main(args)
        return status, output.getvalue(), [call.args[0] for call in run.call_args_list]

    def test_lists_typed_states_and_bounds_alias_bytes(self):
        foreign = device(THIRD, "Foreign")
        status, output, commands = self.run_cli(["list"], [snapshot(
            device(FIRST, " New\tPeer\n\u202e"), device(SECOND, "É" * 100, paired=True),
            device(THIRD, "Headset", paired=True, connected=True),
            (foreign[0].replace("hci0/", "hci1/"), foreign[1]),
        )])
        self.assertEqual(status, 0)
        self.assertEqual(output, f"{THIRD}\tconnected\tHeadset\n{SECOND}\tpaired\t{'É' * 48}\n{FIRST}\tavailable\tNew Peer\n")
        self.assertEqual(commands[0][-1], "GetManagedObjects")

    def test_empty_is_distinct_from_unreadable_adapter(self):
        self.assertEqual(self.run_cli(["list"], [snapshot()])[:2], (0, ""))
        for invalid in ([snapshot(powered=False)], [reply(1), reply(1)], [reply(0, b"{")], [reply(0, b'{"data":[]}')]):
            self.assertEqual(self.run_cli(["list"], invalid)[:2], (3, ""))

    def test_objects_busctl_cannot_write_as_json_are_read_one_by_one(self):
        def fields(*values):
            return reply(0, "".join(json.dumps(v) + "\n" for v in values).encode())
        _, first = device(FIRST, "Phone", paired=True)
        tree = reply(0, f"/\n/org\n/org/bluez\n{bt.ADAPTER}\n{path(FIRST)}\n{path(SECOND)}\n".encode())
        status, output, commands = self.run_cli(["list"], [
            reply(1), tree, fields(typed("b", True)),
            fields(*(first[bt.DEVICE][name] for name in bt.DEVICE_FIELDS)),
            reply(1),                                              # the second left between the two reads
        ])
        _, headset = device(THIRD, "Headset", paired=True, connected=True, uuids=[bt.AUDIO_SINK])
        for transport, state in (("", "paired manual"), (f"{path(THIRD)}/sep1\n{path(THIRD)}/sep1/fd0\n", "connected auto")):
            self.assertEqual(self.run_cli(["list"], [
                reply(1), reply(0, f"/\n{bt.ADAPTER}\n{path(THIRD)}\n{transport}".encode()), fields(typed("b", True)),
                fields(*(headset[bt.DEVICE][name] for name in bt.DEVICE_FIELDS))])[1], f"{THIRD}\t{state}\tHeadset\n")
        self.assertEqual((status, output), (0, f"{FIRST}\tpaired\tPhone\n"))
        self.assertEqual(commands[3][-len(bt.DEVICE_FIELDS) - 2:], (path(FIRST), bt.DEVICE, *bt.DEVICE_FIELDS))
        # a powered-off adapter, or a reply short of a field, is unreadable, not an empty list
        self.assertEqual(self.run_cli(["list"], [reply(1), tree, fields(typed("b", False))])[:2], (3, ""))
        self.assertEqual(self.run_cli(["list"], [reply(1), tree, fields(typed("b", True)), fields(typed("s", FIRST))])[:2],
                         (3, ""))

    # Pairing is done by the flip-bt-pair helper since be90100 (agent, temporary Pairable window, Trusted set on a
    # bond and reverted on a transient link: covered by tools/platform/bt-pairing-agent). flip-bt-peers runs it and
    # turns its typed result into the UI's outcome; nothing it cannot read is taken as a result.
    def test_pair_runs_the_helper_for_the_selected_peer_only(self):
        with patch.dict(bt.os.environ, {"FLIP_BT_PAIR_BIN": "/opt/pair"}, clear=False):
            bt.os.environ.pop("FLIP_BT_UI_SOCK", None)
            output = io.StringIO()
            with patch.object(bt.subprocess, "run", side_effect=[helper(bonded=True, trusted=True)]) as run, \
                    contextlib.redirect_stdout(output):
                self.assertEqual(bt.main(["pair", FIRST]), 0)
        self.assertEqual(run.call_args.args[0], ["/opt/pair", "--op-id", "1", "--address", FIRST, "--print-props"])
        self.assertEqual(run.call_args.kwargs["timeout"], 80)
        with patch.dict(bt.os.environ, {"FLIP_BT_UI_SOCK": "/run/ui.sock"}):
            calls = self.run_cli(["pair", FIRST], [helper(bonded=True, trusted=True)])[2]
        self.assertEqual(calls[0][-2:], ["--ui-sock", "/run/ui.sock"])

    def test_pair_outcome_comes_from_the_typed_bond_and_trust(self):
        for props, expected in (
            (dict(bonded=True, trusted=True), (0, "paired\n")),
            (dict(bonded=True, trusted=True, connected=True), (0, "connected\n")),
            (dict(bonded=True), (0, "paired-untrusted\n")),             # bond kept, trust could not be set
            (dict(paired=True), (0, "not-saved\n")),                     # temporary encryption is not a bond
            (dict(connected=True), (0, "not-saved\n")),
            (dict(), (1, "")),                                            # a success exit without a bond
        ):
            with self.subTest(props=props):
                self.assertEqual(self.run_cli(["pair", FIRST], [helper(**props)])[:2], expected)

    def test_pair_result_that_cannot_be_read_is_unconfirmed(self):
        good = helper(bonded=True, trusted=True).stdout
        for result in (
            reply(0, b""), helper(available=False, bonded=True, trusted=True),
            reply(0, good.replace(b"bonded:b=true", b"bonded:b=yes")),
            reply(0, good.replace(b"trusted:b=true\n", b"")),
            reply(0, good + b"garbage\n"), reply(0, good + b"extra:x=1\n"),
            reply(0, good.replace(b"op_id:t=1", b"op_id:t=-1")), reply(0, b"\xff" + good),
            subprocess.TimeoutExpired("flip-bt-pair", 80), FileNotFoundError("flip-bt-pair"),
        ):
            with self.subTest(result=result):
                self.assertEqual(self.run_cli(["pair", FIRST], [result])[:2], (3, ""))

    def test_verified_connection_and_disconnection(self):
        paired = snapshot(device(FIRST, paired=True))
        connected = snapshot(device(FIRST, paired=True, connected=True))
        for action, before, after, method, state in (
            ("connect", paired, connected, "Connect", "connected"),
            ("disconnect", connected, paired, "Disconnect", "disconnected"),
        ):
            with self.subTest(action=action):
                status, output, calls = self.run_cli([action, FIRST], [before, reply(1), after])
                self.assertEqual((status, output), (0, state + "\n"))
                self.assertEqual(calls[1][-3:], (path(FIRST), bt.DEVICE, method))
                self.assertEqual(self.run_cli([action, FIRST], [before, reply(0), before])[:2], (1, ""))

    def test_a_headset_link_without_audio_is_paired_and_connect_mends_it(self):
        def headset(connected=True, paired=True):
            return device(FIRST, "Headset", paired=paired, connected=connected, uuids=[bt.AUDIO_SINK])
        bare = snapshot(headset())
        for transport in ("/sep2/fd0", "/fd13"):                # opened by this phone; by the headset
            playing = snapshot(headset(), (path(FIRST) + transport, {"org.bluez.MediaTransport1": {}}))
            self.assertEqual(self.run_cli(["list"], [playing])[1], f"{FIRST}\tconnected auto\tHeadset\n")
            status, output, calls = self.run_cli(["connect", FIRST], [bare, reply(0), playing])
            self.assertEqual((status, output), (0, "connected\n"))
            self.assertEqual(calls[1][-5:], (path(FIRST), bt.DEVICE, "ConnectProfile", "s", bt.AUDIO_SINK))
            self.assertEqual(self.run_cli(["connect", FIRST], [playing])[:2], (0, "connected\n"))
        other = (path(SECOND) + "/sep1/fd0", {})                # another device's audio is not this one's
        for state in (bare, snapshot(headset(), other)):
            self.assertEqual(self.run_cli(["list"], [state])[1], f"{FIRST}\tpaired auto\tHeadset\n")
        self.assertEqual(self.run_cli(["connect", FIRST], [bare, reply(1), bare])[:2], (1, ""))
        away = snapshot(headset(connected=False))
        self.assertEqual(self.run_cli(["connect", FIRST], [away, reply(0), bare])[:2], (1, ""))
        status, output, calls = self.run_cli(["disconnect", FIRST], [bare, reply(0), away])
        self.assertEqual((status, output, calls[1][-1]), (0, "disconnected\n", "Disconnect"))
        self.assertEqual(self.run_cli(["disconnect", FIRST], [bare, reply(0), bare])[:2], (1, ""))
        self.assertEqual(self.run_cli(["list"], [snapshot(headset(paired=False))])[1],
                         f"{FIRST}\tconnected-unpaired\tHeadset\n")

    @staticmethod
    def headset(address=FIRST, connected=False, **state):
        return device(address, paired=True, connected=connected, uuids=[bt.AUDIO_SINK], **{"trusted": True, **state})

    def audio(self, address=FIRST):
        return self.headset(address, connected=True), (path(address) + "/fd1", {})

    def test_headsets_that_played_are_remembered_the_last_used_first(self):
        away = snapshot(self.headset(), self.headset(SECOND))
        self.assertEqual(self.run_cli(["reconnect"], []), (1, "", []))              # none used yet: BlueZ is not asked
        self.run_cli(["list"], [snapshot(self.headset(connected=True), device(THIRD, paired=True, connected=True))])
        self.assertFalse(self.choices.exists())                                     # a bare link, a phone: not used
        self.run_cli(["list"], [snapshot(*self.audio())])
        self.assertEqual(self.choices.read_text(), FIRST + " on\n")
        self.run_cli(["connect", SECOND], [away, reply(0), snapshot(*self.audio(SECOND))])
        self.assertEqual(self.choices.read_text(), f"{SECOND} on\n{FIRST} on\n")
        self.run_cli(["disconnect", SECOND], [snapshot(*self.audio(SECOND)), reply(0), away])
        self.assertEqual(self.choices.read_text(), f"{SECOND} on\n{FIRST} on\n")    # the choice is its own
        self.run_cli(["forget", SECOND], [away, reply(1), away])
        self.assertIn(SECOND, self.choices.read_text())                             # still paired
        self.run_cli(["forget", SECOND], [away, reply(0), snapshot(self.headset())])
        self.assertEqual(self.choices.read_text(), FIRST + " on\n")
        self.assertEqual(list(self.choices.parent.iterdir()), [self.choices])       # no staged file left
        with patch.dict(bt.os.environ, {"FLIP_ETC": "/nonexistent"}):               # cannot be saved: the list still works
            self.assertEqual(self.run_cli(["list"], [snapshot(*self.audio())])[0], 0)
            self.assertEqual(self.run_cli(["autoconnect", FIRST, "on"], [])[:2], (1, ""))

    def test_reconnects_the_first_headset_in_reach_that_is_to_connect(self):
        away = snapshot(self.headset(), self.headset(SECOND), self.headset(THIRD))
        self.choices.write_text(f"{THIRD} off\n{FIRST} on\n{SECOND} on\n")
        status, _, calls = self.run_cli(["reconnect"], [away, reply(1), away, away, reply(0), snapshot(*self.audio(SECOND))])
        self.assertEqual((status, calls[1][-3:], calls[4][-3:]), (0, (path(FIRST), bt.DEVICE, "Connect"), (path(SECOND), bt.DEVICE, "Connect")))
        self.assertEqual(self.choices.read_text(), f"{SECOND} on\n{THIRD} off\n{FIRST} on\n")
        self.choices.write_text(FIRST + " on\n")
        for state in (snapshot(*self.audio()), snapshot(self.headset(), *self.audio(SECOND)), snapshot(self.headset(SECOND)),
                      snapshot(self.headset(trusted=False))):                       # already on, another on, gone, untrusted
            self.assertEqual(len(self.run_cli(["reconnect"], [state])[2]), 1)
        many = [f"02:00:00:00:00:1{n}" for n in range(6)]                           # bounded: each try takes the radio
        self.choices.write_text("".join(f"{a} on\n" for a in many))
        gone = snapshot(*(self.headset(a) for a in many))
        calls = self.run_cli(["reconnect"], [gone, reply(1), gone] * bt.RECONNECT_TRIES)[2]
        self.assertEqual(sum(call[-1] == "Connect" for call in calls), bt.RECONNECT_TRIES)
        for damaged in ("", "x" * 100, "../../etc/passwd on\n", "\u00e9", FIRST + "\n", FIRST + " maybe\n"):
            self.choices.write_text(damaged)
            self.assertEqual(self.run_cli(["reconnect"], []), (1, "", []))

    def test_the_choice_to_connect_by_itself(self):
        self.assertEqual(self.run_cli(["autoconnect", FIRST, "on"], [])[:2], (0, "auto-connect-on\n"))
        self.assertEqual(self.run_cli(["autoconnect", FIRST, "off"], [])[:2], (0, "auto-connect-off\n"))
        self.assertEqual(self.run_cli(["reconnect"], []), (1, "", []))
        playing = snapshot(*self.audio(), self.headset(SECOND), device(THIRD, "Phone", paired=True))
        rows = f"{FIRST}\tconnected manual\tTest device\n{THIRD}\tpaired\tPhone\n{SECOND}\tpaired manual\tTest device\n"
        self.assertEqual(self.run_cli(["list"], [playing])[1], rows)                # playing again leaves it off
        self.assertEqual(self.choices.read_text(), FIRST + " off\n")
        self.run_cli(["autoconnect", SECOND, "on"], [])
        self.assertIn(f"{SECOND}\tpaired auto\t", self.run_cli(["list"], [playing])[1])

    def test_saved_lists_the_paired_devices_alone(self):
        state = [snapshot(device(FIRST, "Seen"), device(SECOND, "Link", connected=True), device(THIRD, "Phone", paired=True))]
        self.assertEqual(self.run_cli(["saved"], state)[:2], (0, f"{THIRD}\tpaired\tPhone\n"))

    def test_targets_are_the_paired_devices_that_take_files(self):
        state = [snapshot(device(FIRST, "Seen", uuids=[bt.OBJECT_PUSH]), device(SECOND, "Headset", paired=True, uuids=[bt.AUDIO_SINK]),
                          device(THIRD, "Phone", paired=True, uuids=[bt.OBJECT_PUSH]))]
        self.assertEqual(self.run_cli(["targets"], state)[:2], (0, f"{THIRD}\tpaired\tPhone\n"))

    def test_visible_always_has_its_end(self):
        status, _, calls = self.run_cli(["visible", "on"], [reply(0), reply(0)])
        self.assertEqual((status, [c[-3:] for c in calls]), (0, [("DiscoverableTimeout", "u", "120"), ("Discoverable", "b", "true")]))
        self.assertEqual([len(self.run_cli(["visible", "on"], [reply(1)])[2])], [1])    # no end: never made visible
        self.assertEqual(self.run_cli(["visible", "on"], [reply(0), reply(1)])[0], 1)
        status, _, calls = self.run_cli(["visible", "off"], [reply(0)])
        self.assertEqual((status, calls[0][-3:]), (0, ("Discoverable", "b", "false")))

    def test_the_phone_can_be_found_only_while_it_scans(self):
        hidden, shown = (reply(0, json.dumps(typed("b", state)).encode()) for state in (False, True))
        status, _, calls = self.run_cli(["scan"], [hidden, *[reply(0)] * 4])
        self.assertEqual((status, calls[1][-3:], calls[2][-3:], calls[3][0], calls[4][-3:]),
                         (0, ("DiscoverableTimeout", "u", "15"), ("Discoverable", "b", "true"), "bluetoothctl", ("Discoverable", "b", "false")))
        self.assertEqual(self.run_cli(["scan"], [reply(1), reply(1), reply(0), reply(0)])[0], 0)    # hidden: still scans
        self.assertEqual([c[0] for c in self.run_cli(["scan"], [shown, reply(0)])[2]], ["busctl", "bluetoothctl"])   # Settings' choice stays

    def test_leaving_the_page_hides_the_phone(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, body in (("busctl", f'[ "$4" = get-property ] && exit 1; echo "$8 ${{10}}" >> {tmp}/calls'), ("bluetoothctl", f"echo scan >> {tmp}/calls; exec sleep 9")):
                (Path(tmp) / name).write_text(f"#!/bin/sh\n{body}\n")
                (Path(tmp) / name).chmod(0o755)
            helper = subprocess.Popen([sys.executable, "-B", bt.__file__, "scan"], start_new_session=True,
                                      env={**os.environ, "PATH": f"{tmp}:/usr/bin:/bin"})
            for _ in range(200):
                if "scan" in (Path(tmp) / "calls").read_text() if (Path(tmp) / "calls").exists() else False:
                    break
                time.sleep(0.02)
            os.killpg(helper.pid, signal.SIGTERM)                                   # as flip-hookd ends a request
            self.assertEqual(helper.wait(2), 143)                                   # its SIGKILL comes after 2 s
            self.assertEqual((Path(tmp) / "calls").read_text().split(), ["DiscoverableTimeout", "15", "Discoverable", "true", "scan", "Discoverable", "false"])

    def test_forget_requires_observed_removal_of_bond(self):
        paired = snapshot(device(FIRST, paired=True))
        status, output, calls = self.run_cli(["forget", FIRST], [paired, reply(0), snapshot(device(SECOND))])
        self.assertEqual((status, output), (0, "forgotten\n"))
        self.assertEqual(calls[1][-5:], (bt.ADAPTER, "org.bluez.Adapter1", "RemoveDevice", "o", path(FIRST)))
        self.assertEqual(self.run_cli(["forget", FIRST], [paired, reply(0), paired])[:2], (1, ""))
        malformed = device(FIRST, paired="yes")
        self.assertEqual(self.run_cli(["forget", FIRST], [paired, reply(0), snapshot(malformed)])[:2], (3, ""))

    def test_unpaired_or_missing_peer_cannot_be_removed(self):
        for before in (snapshot(), snapshot(device(FIRST))):
            status, output, calls = self.run_cli(["forget", FIRST], [before])
            self.assertEqual((status, output, len(calls)), (1, "", 1))

    def test_timeout_and_unreadable_state_are_unconfirmed(self):
        paired = snapshot(device(FIRST, paired=True))
        for result in ([subprocess.TimeoutExpired("busctl", 4)], [reply(0), reply(1), reply(1)]):
            self.assertEqual(self.run_cli(["connect", FIRST], [paired, *result])[:2], (3, ""))

    def test_invalid_arguments_run_no_commands(self):
        for args in (["visible"], ["visible", "always"], ["autoconnect", FIRST], ["autoconnect", FIRST, "maybe"], ["autoconnect", "x", "on"], ["saved", FIRST], ["pair", "--help"], ["connect"], ["list", FIRST], ["trust", FIRST]):
            self.assertEqual(self.run_cli(args, []), (2, "", []))


if __name__ == "__main__":
    unittest.main()
