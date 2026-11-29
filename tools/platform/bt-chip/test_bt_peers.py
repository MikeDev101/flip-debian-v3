#!/usr/bin/env python3
import contextlib
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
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


def device(address, alias="Test device", paired=False, connected=False, trusted=False, bonded=None):
    return path(address), {bt.DEVICE: {
        "Adapter": typed("o", bt.ADAPTER), "Address": typed("s", address),
        "Alias": typed("s", alias), "Paired": typed("b", paired),
        "Bonded": typed("b", paired if bonded is None else bonded),
        "Connected": typed("b", connected), "Trusted": typed("b", trusted),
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
        for invalid in (snapshot(powered=False), reply(1), reply(0, b"{"), reply(0, b'{"data":[]}')):
            self.assertEqual(self.run_cli(["list"], [invalid])[:2], (3, ""))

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
        for result in ([subprocess.TimeoutExpired("busctl", 4)], [reply(0), reply(1)]):
            self.assertEqual(self.run_cli(["connect", FIRST], [paired, *result])[:2], (3, ""))

    def test_invalid_arguments_run_no_commands(self):
        for args in (["pair", "--help"], ["connect"], ["list", FIRST], ["trust", FIRST]):
            self.assertEqual(self.run_cli(args, []), (2, "", []))


if __name__ == "__main__":
    unittest.main()
