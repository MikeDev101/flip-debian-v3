#!/usr/bin/env python3
"""Host proof suite for flip-bt-pair over a real private dbus-daemon."""

import atexit
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import dbus
import dbus.lowlevel
import dbus.service

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from mock_bluez import (  # noqa: E402
    AGENT_IF,
    AGENT_MGR_IF,
    BT_ACK_APPLIED,
    BT_ACK_STALE,
    BT_ACTION_ACCEPT,
    BT_ACTION_CANCEL_OP,
    BT_ACTION_REJECT,
    BT_ACTION_SUBMIT_PASSKEY,
    BT_ACTION_SUBMIT_PIN,
    BT_CANCEL_BACK,
    BT_CANCEL_DAEMON_RESTART,
    BT_CANCEL_END,
    BT_CANCEL_INCOMING_CALL,
    BT_CANCEL_LID_CLOSED,
    BT_CANCEL_REMOTE,
    BT_CANCEL_TIMEOUT,
    BT_MSG_ACK,
    BT_MSG_ACTION,
    BT_MSG_PROMPT,
    BT_MSG_PROMPT_CANCEL,
    BT_MSG_RESULT,
    BT_MSG_START,
    BT_OUTCOME_BUSY,
    BT_OUTCOME_CANCELLED,
    BT_OUTCOME_CONNECTED,
    BT_OUTCOME_FAILED,
    BT_OUTCOME_NOT_SAVED,
    BT_OUTCOME_PAIRED,
    BT_OUTCOME_PAIRED_UNTRUSTED,
    BT_OUTCOME_REJECTED,
    BT_OUTCOME_TIMED_OUT,
    BT_OUTCOME_UNAVAILABLE,
    BT_OUTCOME_UNREACHABLE,
    BT_PROMPT_AUTHORIZE_PAIRING,
    BT_PROMPT_CONFIRM_PASSKEY,
    BT_PROMPT_DISPLAY_PASSKEY,
    BT_PROMPT_DISPLAY_PIN,
    BT_PROMPT_ENTER_PASSKEY,
    BT_PROMPT_ENTER_PIN,
    DEVICE_IF,
    OBJ_MGR_IF,
    PrivateBluezBus,
    pack_pair_msg,
    unpack_pair_msg,
)

_AUTO_BIN_TMP: tempfile.TemporaryDirectory[str] | None = None
if os.environ.get("FLIP_BT_BIN_DIR"):
    BUILD_DIR = Path(os.environ["FLIP_BT_BIN_DIR"])
else:
    _AUTO_BIN_TMP = tempfile.TemporaryDirectory(prefix="flip-bt-agent-bin-")
    atexit.register(_AUTO_BIN_TMP.cleanup)
    BUILD_DIR = Path(_AUTO_BIN_TMP.name)

HOST_BIN = BUILD_DIR / "flip-bt-pair-host"
ARM_BIN = BUILD_DIR / "flip-bt-pair-arm"
REPO_ROOT = Path(os.environ.get("FLIP_BT_REPO_ROOT", str(HERE.parents[2])))
sys.path.insert(0, str(HERE.parents[2] / "tools/acceptance"))
from repo_history import needs_commit  # noqa: E402


def ensure_binaries():
    subprocess.run(
        ["make", "-s", "-C", str(HERE), f"BUILD_DIR={BUILD_DIR}", "all"],
        check=True,
    )


def live_agent_pids() -> list[int]:
    """flip-bt-pair processes: the binary itself, or qemu-arm running it. A shell or compiler whose
    command line merely mentions the name is not one (it used to be counted, and then killed)."""
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            argv = Path("/proc", entry, "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        names = [os.path.basename(a) for a in argv[:2]]
        if names and (names[0].startswith(b"flip-bt-pair") or
                      (names[0] == b"qemu-arm" and len(names) > 1 and names[1].startswith(b"flip-bt-pair"))):
            found.append(int(entry))
    return found


def recv_msg(sock: socket.socket, timeout: float = 3.0) -> dict:
    sock.settimeout(timeout)
    raw = sock.recv(512)
    return unpack_pair_msg(raw)


class SentinelDefaultAgent(dbus.service.Object):
    """Pre-existing global default agent on a separate bus connection."""

    def __init__(self, conn: dbus.bus.BusConnection, path: str = "/test/default_agent"):
        super().__init__(conn, path)
        self.path = path
        self.calls = []

    @dbus.service.method(AGENT_IF, in_signature="ou", out_signature="")
    def RequestConfirmation(self, dev, passkey):
        self.calls.append(("RequestConfirmation", str(dev), int(passkey)))


class PairSession:
    """Helper driving flip-bt-pair over a private AF_UNIX SOCK_SEQPACKET socketpair."""

    def __init__(
        self,
        bus: PrivateBluezBus,
        op_id: int,
        address: str,
        *,
        use_arm: bool = False,
        prompt_timeout_ms: int = 4000,
        pair_timeout_ms: int = 8000,
        discovery_timeout_ms: int = 3000,
        print_props: bool = True,
    ):
        self.ui_sock, child_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        os.set_inheritable(child_sock.fileno(), True)
        env = {
            "PATH": "/usr/bin:/bin",
            "FLIP_BT_BUS_ADDRESS": bus.bus_address,
            "FLIP_BT_LOCK_PATH": bus.lock_path,
            "FLIP_BT_PAIR_FD": str(child_sock.fileno()),
            "FLIP_BT_PROMPT_TIMEOUT_MS": str(prompt_timeout_ms),
            "FLIP_BT_PAIR_TIMEOUT_MS": str(pair_timeout_ms),
            "FLIP_BT_DISCOVERY_TIMEOUT_MS": str(discovery_timeout_ms),
        }
        cmd = ["qemu-arm", str(ARM_BIN)] if use_arm else [str(HOST_BIN)]
        if print_props:
            cmd.append("--print-props")
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            pass_fds=(child_sock.fileno(),),
            env=env,
            text=True,
        )
        child_sock.close()
        self.op_id = op_id
        self.address = address
        self.ui_sock.sendall(pack_pair_msg(BT_MSG_START, op_id, address))

    def send_action(
        self,
        action: int,
        *,
        req_id: int = 0,
        action_seq: int = 1,
        secret: str = "",
        cancel_reason: int = 0,
        op_id: int | None = None,
        address: str | None = None,
    ):
        self.ui_sock.sendall(
            pack_pair_msg(
                BT_MSG_ACTION,
                self.op_id if op_id is None else op_id,
                self.address if address is None else address,
                req_id=req_id,
                action_seq=action_seq,
                action=action,
                cancel_reason=cancel_reason,
                secret=secret,
            )
        )

    def inspect_proc_no_secret(self, secret: str):
        for name in ("cmdline", "environ"):
            p = Path(f"/proc/{self.proc.pid}/{name}")
            if p.exists():
                raw = p.read_bytes().decode("utf-8", errors="replace")
                assert secret not in raw, f"secret leaked in /proc/pid/{name}"

    def wait_done(self, timeout: float = 5.0) -> tuple[int, str, str]:
        out, err = self.proc.communicate(timeout=timeout)
        self.ui_sock.close()
        return self.proc.returncode, out, err


def parse_typed_props(text: str) -> dict:
    props = {}
    for line in text.strip().splitlines():
        key_type, val = line.split("=", 1)
        key, sig = key_type.split(":", 1)
        if sig == "b":
            assert val in ("true", "false")
            props[key] = val == "true"
        elif sig == "t":
            props[key] = int(val)
        elif sig == "s":
            props[key] = val
        else:
            raise AssertionError(f"unexpected type tag {sig}")
    return props


class TestBtPairingAgent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_binaries()

    def tearDown(self):
        # Verify zero background flip-bt-pair process remains after every single test!
        deadline = time.monotonic() + 1.0
        while live_agent_pids() and time.monotonic() < deadline:
            time.sleep(0.02)
        leaked = live_agent_pids()
        for pid in leaked:  # never leave one behind for the next test (or mutant run)
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        self.assertEqual(leaked, [], "background flip-bt-pair process leaked!")

    def test_idle_no_background_process_and_same_caller_no_default_agent(self):
        self.assertEqual(live_agent_pids(), [])
        with PrivateBluezBus(powered=True, pairable=False, pairable_timeout=180) as bus:
            # Register a separate sentinel global default agent to prove we never touch it.
            other_conn = dbus.bus.BusConnection(bus.bus_address)
            sentinel = SentinelDefaultAgent(other_conn)
            mgr = dbus.Interface(other_conn.get_object("org.bluez", "/org/bluez"), AGENT_MGR_IF)
            mgr.RegisterAgent(dbus.ObjectPath(sentinel.path), "DisplayYesNo")
            mgr.RequestDefaultAgent(dbus.ObjectPath(sentinel.path))
            self.assertEqual(len(bus.default_agent_requests), 1)

            dev = bus.add_device(
                "02:00:00:00:00:01",
                "Car\u202estereo\n\t1",  # contains bidi override + control chars!
                mode="confirm",
                passkey=42819,  # leading zero -> "042819"
                include_mfg_data=True,
            )

            sess = PairSession(bus, 101, "02:00:00:00:00:01")
            prompt = recv_msg(sess.ui_sock)
            self.assertEqual(prompt["type"], BT_MSG_PROMPT)
            self.assertEqual(prompt["op_id"], 101)
            self.assertEqual(prompt["prompt_kind"], BT_PROMPT_CONFIRM_PASSKEY)
            self.assertEqual(prompt["secret"], "042819")
            # Control chars replaced by space, bidi U+202E stripped!
            self.assertEqual(prompt["peer_name"], "Carstereo  1")
            sess.inspect_proc_no_secret("042819")

            sess.send_action(BT_ACTION_ACCEPT, req_id=prompt["req_id"], action_seq=7)
            ack = recv_msg(sess.ui_sock)
            self.assertEqual(ack["type"], BT_MSG_ACK)
            self.assertEqual(ack["op_id"], 101)
            self.assertEqual(ack["req_id"], prompt["req_id"])
            self.assertEqual(ack["action_seq"], 7)
            self.assertEqual(ack["ack_status"], BT_ACK_APPLIED)

            res = recv_msg(sess.ui_sock)
            rc, out, err = sess.wait_done()
            other_conn.close()

            self.assertEqual(rc, 0)
            self.assertEqual(err, "")
            self.assertNotIn("042819", out)
            self.assertNotIn("042819", err)

            # Typed properties match on both binary socket and typed property output
            self.assertEqual(res["type"], BT_MSG_RESULT)
            self.assertEqual(res["op_id"], 101)
            self.assertTrue(res["available"])
            self.assertTrue(res["paired"])
            self.assertTrue(res["bonded"])
            self.assertFalse(res["connected"])
            self.assertTrue(res["trusted"])
            self.assertEqual(res["outcome"], BT_OUTCOME_PAIRED)

            props = parse_typed_props(out)
            self.assertEqual(props["op_id"], 101)
            self.assertIs(props["bonded"], True)
            self.assertIs(props["trusted"], True)
            self.assertEqual(props["outcome"], "paired")

            # Same bus caller for RegisterAgent and Device1.Pair; no RequestDefaultAgent!
            self.assertEqual(len(bus.register_history), 2)
            our_reg_sender, our_agent_path, our_cap = bus.register_history[1]
            self.assertEqual(our_cap, "KeyboardDisplay")
            self.assertEqual(dev.pair_callers, [our_reg_sender])
            self.assertEqual(len(bus.default_agent_requests), 1)  # only sentinel!
            self.assertEqual(sentinel.calls, [])
            self.assertEqual(bus.unregister_history, [(our_reg_sender, our_agent_path)])
            self.assertEqual(bus.unclean_agent_disconnects, [])
            # Temporary Pairable window restored cleanly!
            self.assertEqual(
                bus.adapter_set_history,
                [
                    ("PairableTimeout", 30),
                    ("Pairable", True),
                    ("Pairable", False),
                    ("PairableTimeout", 180),
                ],
            )
            self.assertEqual(live_agent_pids(), [])

    def test_arm_binary_under_qemu_parity(self):
        with PrivateBluezBus() as bus:
            bus.add_device(
                "02:00:00:00:00:02",
                "Pocket speaker",
                mode="passkey_entry",
                passkey=70512,
                connect_after_pair=True,
            )
            sess = PairSession(bus, 202, "02:00:00:00:00:02", use_arm=True)
            prompt = recv_msg(sess.ui_sock)
            self.assertEqual(prompt["prompt_kind"], BT_PROMPT_ENTER_PASSKEY)
            sess.send_action(
                BT_ACTION_SUBMIT_PASSKEY,
                req_id=prompt["req_id"],
                action_seq=1,
                secret="070512",
            )
            ack = recv_msg(sess.ui_sock)
            self.assertEqual(ack["ack_status"], BT_ACK_APPLIED)
            res = recv_msg(sess.ui_sock)
            rc, out, err = sess.wait_done()
            self.assertEqual(rc, 0)
            self.assertNotIn("070512", out + err)
            self.assertTrue(res["bonded"] and res["connected"] and res["trusted"])
            self.assertEqual(res["outcome"], BT_OUTCOME_CONNECTED)

    def test_passkey_and_pin_entry_valid_wrong_and_secret_hygiene(self):
        with PrivateBluezBus() as bus:
            # 1. Wrong passkey -> AuthenticationFailed -> outcome=FAILED, Bonded=False
            bus.add_device("02:00:00:00:00:03", "Headset", mode="passkey_entry", passkey=123456)
            sess = PairSession(bus, 301, "02:00:00:00:00:03")
            p = recv_msg(sess.ui_sock)
            sess.send_action(BT_ACTION_SUBMIT_PASSKEY, req_id=p["req_id"], action_seq=1, secret="654321")
            self.assertEqual(recv_msg(sess.ui_sock)["ack_status"], BT_ACK_APPLIED)
            res = recv_msg(sess.ui_sock)
            _, out, err = sess.wait_done()
            self.assertNotIn("654321", out + err)
            self.assertFalse(res["bonded"])
            self.assertEqual(res["outcome"], BT_OUTCOME_FAILED)

            # 2. Alphanumeric 16-char legacy PIN -> Bonded=True
            pin16 = "FlipKey#2026AbCd"
            bus.add_device("02:00:00:00:00:04", "Hands-free kit", mode="pin_entry", pin=pin16)
            sess2 = PairSession(bus, 302, "02:00:00:00:00:04")
            p2 = recv_msg(sess2.ui_sock)
            self.assertEqual(p2["prompt_kind"], BT_PROMPT_ENTER_PIN)
            sess2.inspect_proc_no_secret(pin16)
            sess2.send_action(BT_ACTION_SUBMIT_PIN, req_id=p2["req_id"], action_seq=2, secret=pin16)
            self.assertEqual(recv_msg(sess2.ui_sock)["ack_status"], BT_ACK_APPLIED)
            res2 = recv_msg(sess2.ui_sock)
            _, out2, err2 = sess2.wait_done()
            self.assertNotIn(pin16, out2 + err2)
            self.assertTrue(res2["bonded"] and res2["trusted"])
            self.assertEqual(res2["outcome"], BT_OUTCOME_PAIRED)

    def test_display_passkey_progress_and_display_pin_sync_ack(self):
        with PrivateBluezBus() as bus:
            # DisplayPasskey: initial + entered=3 update (same req_id) + auto-dismiss on Pair() return
            bus.add_device(
                "02:00:00:00:00:05",
                "Wireless keyboard",
                mode="display_passkey",
                passkey=739204,
                display_hold_ms=140,
            )
            sess = PairSession(bus, 401, "02:00:00:00:00:05")
            m1 = recv_msg(sess.ui_sock)
            self.assertEqual(m1["type"], BT_MSG_PROMPT)
            self.assertEqual(m1["prompt_kind"], BT_PROMPT_DISPLAY_PASSKEY)
            self.assertEqual(m1["secret"], "739204")
            self.assertEqual(m1["entered"], 0)

            m2 = recv_msg(sess.ui_sock)
            self.assertEqual(m2["type"], BT_MSG_PROMPT)
            self.assertEqual(m2["req_id"], m1["req_id"])  # updated in place!
            self.assertEqual(m2["entered"], 3)

            mc = recv_msg(sess.ui_sock)
            self.assertEqual(mc["type"], BT_MSG_PROMPT_CANCEL)
            self.assertEqual(mc["req_id"], m1["req_id"])

            res = recv_msg(sess.ui_sock)
            _, out, err = sess.wait_done()
            self.assertNotIn("739204", out + err)
            self.assertTrue(res["bonded"])
            self.assertEqual(res["outcome"], BT_OUTCOME_PAIRED)

            # DisplayPinCode: bluetoothd blocks MGMT_OP_PIN_CODE_REPLY until empty return ()
            dev_pin = bus.add_device(
                "02:00:00:00:00:06",
                "Legacy keypad",
                mode="display_pin",
                pin="814902",
                display_hold_ms=120,
            )
            sess2 = PairSession(bus, 402, "02:00:00:00:00:06")
            mp = recv_msg(sess2.ui_sock)
            self.assertEqual(mp["prompt_kind"], BT_PROMPT_DISPLAY_PIN)
            self.assertEqual(mp["secret"], "814902")
            mc2 = recv_msg(sess2.ui_sock)
            self.assertEqual(mc2["type"], BT_MSG_PROMPT_CANCEL)
            res2 = recv_msg(sess2.ui_sock)
            _, out2, err2 = sess2.wait_done()
            self.assertNotIn("814902", out2 + err2)
            self.assertTrue(res2["bonded"])
            self.assertEqual(res2["outcome"], BT_OUTCOME_PAIRED)
            self.assertEqual(dev_pin.cancel_count, 0)

    def test_acknowledgement_and_authorize_service_never_auto_approved(self):
        with PrivateBluezBus() as bus:
            # 1. RequestAuthorization without user consent MUST NOT auto-approve -> times out!
            dev_no_ack = bus.add_device("02:00:00:00:00:07", "Speaker A", mode="authorize")
            sess = PairSession(bus, 501, "02:00:00:00:00:07", prompt_timeout_ms=160)
            p = recv_msg(sess.ui_sock)
            self.assertEqual(p["prompt_kind"], BT_PROMPT_AUTHORIZE_PAIRING)
            # Do NOT send any user action!
            mc = recv_msg(sess.ui_sock)
            self.assertEqual(mc["type"], BT_MSG_PROMPT_CANCEL)
            self.assertEqual(mc["cancel_reason"], BT_CANCEL_TIMEOUT)
            res = recv_msg(sess.ui_sock)
            sess.wait_done()
            self.assertFalse(dev_no_ack.bonded)
            self.assertFalse(res["bonded"])
            self.assertEqual(res["outcome"], BT_OUTCOME_TIMED_OUT)

            # 2. RequestAuthorization rejected explicitly -> REJECTED
            bus.add_device("02:00:00:00:00:08", "Speaker B", mode="authorize")
            sess2 = PairSession(bus, 502, "02:00:00:00:00:08")
            p2 = recv_msg(sess2.ui_sock)
            sess2.send_action(BT_ACTION_REJECT, req_id=p2["req_id"], action_seq=3)
            self.assertEqual(recv_msg(sess2.ui_sock)["ack_status"], BT_ACK_APPLIED)
            res2 = recv_msg(sess2.ui_sock)
            sess2.wait_done()
            self.assertFalse(res2["bonded"])
            self.assertEqual(res2["outcome"], BT_OUTCOME_REJECTED)

            # 3. AuthorizeService accepted explicitly -> PAIRED
            bus.add_device("02:00:00:00:00:09", "Speaker C", mode="authorize_service")
            sess3 = PairSession(bus, 503, "02:00:00:00:00:09")
            p3 = recv_msg(sess3.ui_sock)
            self.assertEqual(p3["prompt_kind"], BT_PROMPT_AUTHORIZE_PAIRING)
            sess3.send_action(BT_ACTION_ACCEPT, req_id=p3["req_id"], action_seq=4)
            self.assertEqual(recv_msg(sess3.ui_sock)["ack_status"], BT_ACK_APPLIED)
            res3 = recv_msg(sess3.ui_sock)
            sess3.wait_done()
            self.assertTrue(res3["bonded"])
            self.assertEqual(res3["outcome"], BT_OUTCOME_PAIRED)

    def test_selected_peer_only_and_spoofed_bus_sender_rejected(self):
        with PrivateBluezBus() as bus:
            dev = bus.add_device(
                "02:00:00:00:00:0A",
                "Selected peer",
                mode="confirm_wrong_peer_first",
                passkey=314159,
            )
            sess = PairSession(bus, 601, "02:00:00:00:00:0A")
            prompt = recv_msg(sess.ui_sock)
            # Only the selected peer's prompt reached the GUI!
            self.assertEqual(prompt["address"], "02:00:00:00:00:0A")
            self.assertEqual(prompt["secret"], "314159")

            # Also attempt a spoofed D-Bus Agent1 call from a non-org.bluez connection!
            rogue_conn = dbus.bus.BusConnection(bus.bus_address)
            our_sender, our_agent_path, _ = bus.register_history[-1]
            rogue_proxy = rogue_conn.get_object(our_sender, our_agent_path)
            with self.assertRaises(dbus.DBusException) as ctx_err:
                dbus.Interface(rogue_proxy, AGENT_IF).RequestPinCode(dbus.ObjectPath(dev.path))
            self.assertEqual(ctx_err.exception.get_dbus_name(), "org.bluez.Error.Rejected")
            rogue_conn.close()

            # Complete the legitimate selected peer prompt
            sess.send_action(BT_ACTION_ACCEPT, req_id=prompt["req_id"], action_seq=1)
            self.assertEqual(recv_msg(sess.ui_sock)["ack_status"], BT_ACK_APPLIED)
            res = recv_msg(sess.ui_sock)
            sess.wait_done()
            self.assertEqual(dev.wrong_peer_results, ["org.bluez.Error.Rejected"])
            self.assertTrue(res["bonded"])
            self.assertEqual(res["outcome"], BT_OUTCOME_PAIRED)

    def test_bounded_private_ipc_op_id_ack_and_late_wrong_peer_discard(self):
        with PrivateBluezBus() as bus:
            dev = bus.add_device("02:00:00:00:00:0B", "Car audio", mode="confirm", passkey=654321)
            sess = PairSession(bus, 701, "02:00:00:00:00:0B")
            prompt = recv_msg(sess.ui_sock)

            # 1. Oversized datagram (>256 bytes) -> discarded via MSG_TRUNC
            sess.ui_sock.sendall(pack_pair_msg(BT_MSG_ACTION, 701, "02:00:00:00:00:0B") + b"X" * 44)
            # 2. Truncated datagram (<256 bytes) -> discarded
            sess.ui_sock.sendall(b"short")
            # 3. Wrong op_id -> silently discarded, no approval!
            sess.send_action(BT_ACTION_ACCEPT, req_id=prompt["req_id"], action_seq=10, op_id=999)
            # 4. Wrong peer address -> silently discarded, no approval!
            sess.send_action(
                BT_ACTION_ACCEPT,
                req_id=prompt["req_id"],
                action_seq=11,
                address="02:00:00:00:00:FF",
            )
            # 5. Stale/wrong req_id -> acknowledged with BT_ACK_STALE and NOT sent to BlueZ!
            sess.send_action(BT_ACTION_ACCEPT, req_id=prompt["req_id"] + 99, action_seq=12)
            stale_ack = recv_msg(sess.ui_sock)
            self.assertEqual(stale_ack["type"], BT_MSG_ACK)
            self.assertEqual(stale_ack["op_id"], 701)
            self.assertEqual(stale_ack["action_seq"], 12)
            self.assertEqual(stale_ack["ack_status"], BT_ACK_STALE)
            self.assertFalse(dev.bonded)

            # 6. Now send valid explicit action for (op_id=701, req_id=prompt["req_id"])
            sess.send_action(BT_ACTION_ACCEPT, req_id=prompt["req_id"], action_seq=13)
            good_ack = recv_msg(sess.ui_sock)
            self.assertEqual(good_ack["ack_status"], BT_ACK_APPLIED)
            self.assertEqual(good_ack["action_seq"], 13)
            res = recv_msg(sess.ui_sock)
            sess.wait_done()
            self.assertTrue(res["bonded"])

            # 7. World-writable --ui-sock parent directory is refused!
            bad_dir = tempfile.mkdtemp(prefix="flip-bt-badperm-")
            try:
                os.chmod(bad_dir, 0o777)
                srv = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                sock_file = os.path.join(bad_dir, "ui.sock")
                srv.bind(sock_file)
                srv.listen(1)
                p = subprocess.run(
                    [
                        str(HOST_BIN),
                        "--ui-sock",
                        sock_file,
                        "--op-id",
                        "1",
                        "--address",
                        "02:00:00:00:00:0B",
                        "--print-props",
                    ],
                    capture_output=True,
                    text=True,
                    env={"FLIP_BT_BUS_ADDRESS": bus.bus_address, "FLIP_BT_LOCK_PATH": bus.lock_path},
                )
                srv.close()
                self.assertNotEqual(p.returncode, 0)
                props = parse_typed_props(p.stdout)
                self.assertEqual(props["outcome"], "unavailable")
            finally:
                shutil.rmtree(bad_dir, ignore_errors=True)

    def test_cancellations_back_end_call_lid_remote_and_release(self):
        with PrivateBluezBus() as bus:
            # Test all 4 local cancel reasons across interactive and display-only prompts
            cases = [
                ("00:00:00:11", "confirm", BT_CANCEL_BACK, "back"),
                ("00:00:00:12", "pin_entry", BT_CANCEL_END, "end"),
                ("00:00:00:13", "passkey_entry", BT_CANCEL_INCOMING_CALL, "incoming-call"),
                ("00:00:00:14", "display_pin", BT_CANCEL_LID_CLOSED, "lid-closed"),
            ]
            for idx, (suffix, mode, reason_code, reason_str) in enumerate(cases, start=1):
                addr = "02:00:" + suffix
                dev = bus.add_device(addr, f"Peer {idx}", mode=mode, display_hold_ms=2000)
                sess = PairSession(bus, 800 + idx, addr)
                p = recv_msg(sess.ui_sock)
                sess.send_action(
                    BT_ACTION_CANCEL_OP,
                    req_id=p["req_id"],
                    action_seq=idx,
                    cancel_reason=reason_code,
                )
                ack = recv_msg(sess.ui_sock)
                self.assertEqual(ack["ack_status"], BT_ACK_APPLIED)
                res = recv_msg(sess.ui_sock)
                _, out, _ = sess.wait_done()
                props = parse_typed_props(out)
                self.assertFalse(dev.bonded)
                self.assertGreaterEqual(dev.cancel_count, 1)
                self.assertEqual(res["outcome"], BT_OUTCOME_CANCELLED)
                self.assertEqual(res["cancel_reason"], reason_code)
                self.assertEqual(props["cancel_reason"], reason_str)
                self.assertFalse(bus.pairable)

            # Remote Agent1.Cancel()
            bus.add_device("02:00:02:00:00:15", "Remote cancel peer", mode="remote_cancel_mid_prompt")
            sess_rc = PairSession(bus, 810, "02:00:02:00:00:15")
            recv_msg(sess_rc.ui_sock)
            mc = recv_msg(sess_rc.ui_sock)
            self.assertEqual(mc["type"], BT_MSG_PROMPT_CANCEL)
            self.assertEqual(mc["cancel_reason"], BT_CANCEL_REMOTE)
            res_rc = recv_msg(sess_rc.ui_sock)
            sess_rc.wait_done()
            self.assertEqual(res_rc["outcome"], BT_OUTCOME_CANCELLED)
            self.assertEqual(res_rc["cancel_reason"], BT_CANCEL_REMOTE)

            # Agent1.Release() mid-pairing -> skips UnregisterAgent without error
            bus.add_device("02:00:02:00:00:16", "Release peer", mode="release_mid_pair")
            sess_rel = PairSession(bus, 811, "02:00:02:00:00:16")
            recv_msg(sess_rel.ui_sock)
            mc_rel = recv_msg(sess_rel.ui_sock)
            self.assertEqual(mc_rel["type"], BT_MSG_PROMPT_CANCEL)
            res_rel = recv_msg(sess_rel.ui_sock)
            sess_rel.wait_done()
            self.assertEqual(res_rel["outcome"], BT_OUTCOME_CANCELLED)
            self.assertEqual(bus.unclean_agent_disconnects, [])

    def test_daemon_restart_real_bus_ordering_and_two_pair_requests(self):
        with PrivateBluezBus() as bus:
            # 1. Daemon restart mid-prompt (new unique bus owner immediately replaces old owner)
            bus.add_device("02:00:03:00:00:01", "Restart peer", mode="daemon_restart_mid_prompt")
            t0 = time.monotonic()
            sess = PairSession(bus, 901, "02:00:03:00:00:01", pair_timeout_ms=10000)
            recv_msg(sess.ui_sock)
            mc = recv_msg(sess.ui_sock)
            self.assertEqual(mc["type"], BT_MSG_PROMPT_CANCEL)
            self.assertEqual(mc["cancel_reason"], BT_CANCEL_DAEMON_RESTART)
            res = recv_msg(sess.ui_sock)
            sess.wait_done()
            self.assertLess(time.monotonic() - t0, 2.0)
            self.assertFalse(res["available"])
            self.assertEqual(res["outcome"], BT_OUTCOME_UNAVAILABLE)
            self.assertEqual(res["cancel_reason"], BT_CANCEL_DAEMON_RESTART)

            # 2. Real bus callback ordering variants after daemon restart:
            #    (a) PropertiesChanged emitted BEFORE Pair() return + trust write refused -> paired-untrusted
            bus.add_device(
                "02:00:03:00:00:02",
                "Untrusted peer",
                mode="confirm",
                emit_props_before_return=True,
                refuse_trust_write=True,
            )
            sess2 = PairSession(bus, 902, "02:00:03:00:00:02")
            p2 = recv_msg(sess2.ui_sock)
            sess2.send_action(BT_ACTION_ACCEPT, req_id=p2["req_id"], action_seq=1)
            recv_msg(sess2.ui_sock)
            res2 = recv_msg(sess2.ui_sock)
            sess2.wait_done()
            self.assertTrue(res2["available"] and res2["bonded"] and not res2["trusted"])
            self.assertEqual(res2["outcome"], BT_OUTCOME_PAIRED_UNTRUSTED)

            #    (b) Pair() returns exit 0 with Paired=True, Bonded=False -> not-saved (typed Bonded wins!)
            bus.add_device("02:00:03:00:00:03", "Non-bondable mouse", mode="not_saved")
            sess3 = PairSession(bus, 903, "02:00:03:00:00:03")
            res3 = recv_msg(sess3.ui_sock)
            sess3.wait_done()
            self.assertTrue(res3["available"] and res3["paired"] and not res3["bonded"])
            self.assertEqual(res3["outcome"], BT_OUTCOME_NOT_SAVED)

            #    (c) Temporary Device1 removed by bluetoothd upon rejected pairing while Adapter1 stays Powered
            bus.add_device(
                "02:00:03:00:00:04",
                "Ephemeral sensor",
                mode="confirm",
                remove_on_fail=True,
            )
            sess4 = PairSession(bus, 904, "02:00:03:00:00:04")
            p4 = recv_msg(sess4.ui_sock)
            sess4.send_action(BT_ACTION_REJECT, req_id=p4["req_id"], action_seq=1)
            recv_msg(sess4.ui_sock)
            res4 = recv_msg(sess4.ui_sock)
            sess4.wait_done()
            self.assertTrue(res4["available"])
            self.assertFalse(res4["bonded"])
            self.assertEqual(res4["outcome"], BT_OUTCOME_REJECTED)

            #    (d) Pairing not saved, but the peer became Trusted during the attempt -> trust undone;
            #        a peer that was already Trusted before the attempt keeps it.
            for n, (before, after) in enumerate(((False, False), (True, True)), start=7):
                addr = "02:00:03:00:01:%02X" % n
                bus.add_device(addr, "Trust peer %d" % n, mode="not_saved", trusted=before, trust_on_pair=True)
                sess_t = PairSession(bus, 900 + n, addr)
                res_t = recv_msg(sess_t.ui_sock)
                sess_t.wait_done()
                self.assertEqual(res_t["outcome"], BT_OUTCOME_NOT_SAVED)
                self.assertFalse(res_t["bonded"])
                self.assertEqual(res_t["trusted"], after)
                self.assertEqual(bus.devices[addr].trusted, after)

            # 3. Two pair requests concurrently:
            #    First holds operation lock waiting for user confirmation; second returns BUSY immediately!
            bus.add_device("02:00:03:00:00:05", "First peer", mode="confirm", passkey=222333)
            bus.add_device("02:00:03:00:00:06", "Second peer", mode="confirm", passkey=444555)
            first = PairSession(bus, 905, "02:00:03:00:00:05")
            p_first = recv_msg(first.ui_sock)

            second = PairSession(bus, 906, "02:00:03:00:00:06")
            res_second = recv_msg(second.ui_sock)
            second.wait_done()
            self.assertFalse(res_second["available"])
            self.assertEqual(res_second["outcome"], BT_OUTCOME_BUSY)

            # First request is completely undisturbed and succeeds!
            first.send_action(BT_ACTION_ACCEPT, req_id=p_first["req_id"], action_seq=1)
            self.assertEqual(recv_msg(first.ui_sock)["ack_status"], BT_ACK_APPLIED)
            res_first = recv_msg(first.ui_sock)
            first.wait_done()
            self.assertTrue(res_first["bonded"])
            self.assertEqual(res_first["outcome"], BT_OUTCOME_PAIRED)

            # And BlueZ Error.InProgress maps to BT_OUTCOME_BUSY
            bus.add_device("02:00:03:00:00:07", "Busy controller peer", mode="in_progress")
            sess_ip = PairSession(bus, 907, "02:00:03:00:00:07")
            res_ip = recv_msg(sess_ip.ui_sock)
            sess_ip.wait_done()
            self.assertEqual(res_ip["outcome"], BT_OUTCOME_BUSY)

    # ---- A peer found by a scan stays pairable after BlueZ's TemporaryTimeout ----

    def _expired_peer(self, bus: PrivateBluezBus, addr: str, name: str, **opts):
        """A peer seen by a scan whose Device1 BlueZ has since dropped (TemporaryTimeout)."""
        bus.add_device(addr, name, **opts)
        bus.scan(0.15)
        deadline = time.monotonic() + 3.0
        while addr in bus.devices and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertNotIn(addr, bus.devices, "TemporaryTimeout model did not drop the peer")

    def _assert_discovery_closed(self, bus: PrivateBluezBus, addr: str) -> str:
        """Our discovery was filtered to the peer and is stopped; returns the agent's bus name."""
        ours = [h for h in bus.discovery_history if h[0] == "start" and h[1] != ":scanner"]
        self.assertEqual(len(ours), 1, bus.discovery_history)
        sender = ours[0][1]
        self.assertIn(("filter", sender, {"Transport": "auto", "Pattern": addr}), bus.discovery_history)
        self.assertIn(("stop", sender), bus.discovery_history)
        self.assertNotIn(("disconnect", sender), bus.discovery_history)
        self.assertEqual(bus.discovery_clients, set())
        return sender

    def test_pair_after_temporary_timeout_rediscovers_the_selected_peer(self):
        addr = "02:00:00:00:00:31"
        with PrivateBluezBus(temporary_timeout=0.4) as bus:
            self._expired_peer(bus, addr, "Laptop", mode="confirm", passkey=55974)
            bus.add_device("02:00:00:00:00:32", "Other laptop", mode="confirm")
            bus.leave_range("02:00:00:00:00:32")
            bus.in_loop(lambda: bus.remove_device_object("02:00:00:00:00:32"))
            bus.enter_range("02:00:00:00:00:33", "Speaker")  # in range, but not the selected peer
            sess = PairSession(bus, 3101, addr)
            prompt = recv_msg(sess.ui_sock)
            self.assertEqual(prompt["prompt_kind"], BT_PROMPT_CONFIRM_PASSKEY)
            self.assertEqual(prompt["secret"], "055974")
            self.assertEqual(prompt["peer_name"], "Laptop")
            sess.send_action(BT_ACTION_ACCEPT, req_id=prompt["req_id"], action_seq=1)
            self.assertEqual(recv_msg(sess.ui_sock)["ack_status"], BT_ACK_APPLIED)
            res = recv_msg(sess.ui_sock)
            rc, out, err = sess.wait_done()
            self.assertEqual((rc, err), (0, ""))
            self.assertEqual(res["outcome"], BT_OUTCOME_PAIRED)
            self.assertTrue(res["available"] and res["bonded"] and res["trusted"])
            sender = self._assert_discovery_closed(bus, addr)
            # Discovery stopped before Pair(), on the same connection that owns the agent.
            self.assertLess(bus.discovery_history.index(("stop", sender)),
                            bus.discovery_history.index(("pair", sender)))
            self.assertEqual(bus.devices[addr].pair_callers, [sender])
            self.assertEqual(bus.register_history[-1][0], sender)
            # The filter let only the selected peer through.
            self.assertNotIn("02:00:00:00:00:33", bus.devices)
            self.assertEqual(parse_typed_props(out)["outcome"], "paired")
            self.assertEqual(
                bus.adapter_set_history,
                [("PairableTimeout", 30), ("Pairable", True), ("Pairable", False), ("PairableTimeout", 180)],
            )

    def test_peer_that_never_reappears_is_unreachable_with_discovery_stopped(self):
        addr = "02:00:00:00:00:34"
        with PrivateBluezBus(temporary_timeout=0.3) as bus:
            self._expired_peer(bus, addr, "Car kit", mode="confirm")
            bus.leave_range(addr)
            t0 = time.monotonic()
            sess = PairSession(bus, 3102, addr, discovery_timeout_ms=600)
            res = recv_msg(sess.ui_sock, timeout=5.0)
            rc, out, err = sess.wait_done()
            elapsed = time.monotonic() - t0
            self.assertEqual((rc, err), (0, ""))
            self.assertGreaterEqual(elapsed, 0.55)
            self.assertLess(elapsed, 3.0)
            self.assertEqual(res["outcome"], BT_OUTCOME_UNREACHABLE)
            self.assertTrue(res["available"])
            self.assertFalse(res["paired"] or res["bonded"])
            props = parse_typed_props(out)
            self.assertEqual((props["outcome"], props["available"]), ("unreachable", True))
            self._assert_discovery_closed(bus, addr)
            # Nothing else was touched: no agent, no Pairable window, no Pair().
            self.assertEqual(bus.register_history, [])
            self.assertEqual(bus.adapter_set_history, [])
            self.assertNotIn(addr, bus.devices)

    def test_cancel_signal_and_gui_loss_during_rediscovery_stop_discovery(self):
        addr = "02:00:00:00:00:35"
        with PrivateBluezBus(temporary_timeout=0.3) as bus:
            self._expired_peer(bus, addr, "Headset", mode="confirm")
            bus.leave_range(addr)

            def run_until_discovering(op_id: int) -> PairSession:
                bus.discovery_started.clear()
                sess = PairSession(bus, op_id, addr, discovery_timeout_ms=8000)
                self.assertTrue(bus.discovery_started.wait(3.0))
                return sess

            # 1. Explicit cancel from the GUI (lid closed) -> ACK, cancelled, discovery stopped.
            sess = run_until_discovering(3103)
            t0 = time.monotonic()
            sess.send_action(BT_ACTION_CANCEL_OP, action_seq=1, cancel_reason=BT_CANCEL_LID_CLOSED)
            ack = recv_msg(sess.ui_sock)
            self.assertEqual((ack["type"], ack["ack_status"]), (BT_MSG_ACK, BT_ACK_APPLIED))
            res = recv_msg(sess.ui_sock)
            rc, out, _ = sess.wait_done()
            self.assertLess(time.monotonic() - t0, 2.0)
            self.assertEqual(res["outcome"], BT_OUTCOME_CANCELLED)
            self.assertEqual(res["cancel_reason"], BT_CANCEL_LID_CLOSED)
            self.assertEqual(parse_typed_props(out)["cancel_reason"], "lid-closed")
            self._assert_discovery_closed(bus, addr)

            # 2. GUI gone (socket closed) -> the helper stops discovering and exits.
            bus.discovery_history.clear()
            sess = run_until_discovering(3104)
            t0 = time.monotonic()
            sess.ui_sock.close()
            sess.proc.communicate(timeout=3.0)
            self.assertLess(time.monotonic() - t0, 2.0)
            self._assert_discovery_closed(bus, addr)

            # 3. SIGTERM -> same.
            bus.discovery_history.clear()
            sess = run_until_discovering(3105)
            sess.proc.send_signal(signal.SIGTERM)
            res = recv_msg(sess.ui_sock)
            sess.wait_done()
            self.assertEqual((res["outcome"], res["cancel_reason"]), (BT_OUTCOME_CANCELLED, BT_CANCEL_BACK))
            self._assert_discovery_closed(bus, addr)
            self.assertEqual(bus.register_history, [])

    def test_spoofed_interfaces_added_is_ignored_during_rediscovery(self):
        addr = "02:00:00:00:00:36"
        with PrivateBluezBus(temporary_timeout=0.3) as bus:
            self._expired_peer(bus, addr, "Keyboard", mode="confirm", passkey=246810)
            bus.leave_range(addr)
            bus.discovery_started.clear()
            sess = PairSession(bus, 3106, addr, discovery_timeout_ms=4000)
            self.assertTrue(bus.discovery_started.wait(3.0))
            agent_name = [h for h in bus.discovery_history if h[0] == "start"][-1][1]
            # A non-BlueZ connection unicasts InterfacesAdded for the selected path to the helper.
            rogue = dbus.bus.BusConnection(bus.bus_address)
            spoof = dbus.lowlevel.SignalMessage("/", OBJ_MGR_IF, "InterfacesAdded")
            spoof.set_destination(agent_name)
            spoof.append(
                dbus.ObjectPath("/org/bluez/hci0/dev_" + addr.replace(":", "_")),
                dbus.Dictionary({DEVICE_IF: dbus.Dictionary({}, signature="sv")}, signature="sa{sv}"),
            )
            rogue.send_message(spoof)
            rogue.flush()
            time.sleep(0.3)
            self.assertIn(agent_name, bus.discovery_clients)  # still looking
            bus.enter_range(addr, "Keyboard", mode="confirm", passkey=246810)
            prompt = recv_msg(sess.ui_sock)
            sess.send_action(BT_ACTION_ACCEPT, req_id=prompt["req_id"], action_seq=1)
            self.assertEqual(recv_msg(sess.ui_sock)["ack_status"], BT_ACK_APPLIED)
            res = recv_msg(sess.ui_sock)
            sess.wait_done()
            rogue.close()
            self.assertEqual(res["outcome"], BT_OUTCOME_PAIRED)
            self._assert_discovery_closed(bus, addr)

    def test_object_dropped_between_look_and_page_is_found_once_more(self):
        addr = "02:00:00:00:00:37"
        with PrivateBluezBus() as bus:
            first = bus.add_device(addr, "Phone", mode="confirm", passkey=135790, expire_on_pair=True)
            sess = PairSession(bus, 3107, addr)
            prompt = recv_msg(sess.ui_sock)
            sess.send_action(BT_ACTION_ACCEPT, req_id=prompt["req_id"], action_seq=1)
            self.assertEqual(recv_msg(sess.ui_sock)["ack_status"], BT_ACK_APPLIED)
            res = recv_msg(sess.ui_sock)
            sess.wait_done()
            self.assertEqual(res["outcome"], BT_OUTCOME_PAIRED)
            sender = self._assert_discovery_closed(bus, addr)
            self.assertEqual(first.pair_callers, [sender])
            self.assertIsNot(bus.devices[addr], first)
            self.assertEqual(bus.devices[addr].pair_callers, [sender])
            self.assertEqual(
                [h[0] for h in bus.discovery_history if h[1] == sender],
                ["pair", "filter", "start", "stop", "pair"],
            )
            self.assertEqual(bus.unregister_history, [(sender, bus.register_history[-1][1])])

    def test_page_timeout_and_a_second_vanish_report_unreachable(self):
        with PrivateBluezBus() as bus:
            # MGMT connect failure: stock's REMOTE_DEVICE_DOWN, "Can't communicate with ...".
            bus.add_device("02:00:00:00:00:38", "Out of reach", mode="page_timeout")
            sess = PairSession(bus, 3108, "02:00:00:00:00:38")
            res = recv_msg(sess.ui_sock)
            _, out, _ = sess.wait_done()
            self.assertEqual(res["outcome"], BT_OUTCOME_UNREACHABLE)
            self.assertEqual(res["bluez_error"], "org.bluez.Error.ConnectionAttemptFailed")
            self.assertEqual(parse_typed_props(out)["outcome"], "unreachable")
            self.assertEqual([h for h in bus.discovery_history if h[0] != "pair"], [])
            self.assertFalse(bus.pairable)

            # The object vanishes at the page and the peer has left: one search only, then unreachable.
            addr = "02:00:00:00:00:39"
            first = bus.add_device(addr, "Leaving", mode="confirm", expire_on_pair=True)
            bus.leave_range(addr)
            sess = PairSession(bus, 3109, addr, discovery_timeout_ms=400)
            res = recv_msg(sess.ui_sock)
            sess.wait_done()
            self.assertEqual(res["outcome"], BT_OUTCOME_UNREACHABLE)
            self.assertEqual(len(first.pair_callers), 1)
            self.assertEqual(len([h for h in bus.discovery_history if h[0] == "start"]), 1)
            self.assertEqual(bus.discovery_clients, set())
            self.assertFalse(bus.pairable)
            self.assertEqual(bus.agents, {})

    def test_a_headset_gets_its_audio_connected_after_the_bond(self):
        """Pair() leaves a bare link: the A2DP sink is connected too, and a link without audio is not "connected"."""
        sink = "0000110b-0000-1000-8000-00805f9b34fb"
        cases = (
            ("audio connects", dict(uuids=["0000110e-0000-1000-8000-00805f9b34fb", sink]), [sink], BT_OUTCOME_CONNECTED),
            ("already connected by the headset", dict(uuids=[sink], profile_error="org.bluez.Error.AlreadyConnected"),
             [sink], BT_OUTCOME_CONNECTED),
            ("audio fails", dict(uuids=[sink], profile_error="org.bluez.Error.Failed"), [sink], BT_OUTCOME_PAIRED),
            ("no audio offered", dict(), [], BT_OUTCOME_CONNECTED),
            ("no UUIDs", dict(uuids=[]), [], BT_OUTCOME_CONNECTED),
            ("trust refused", dict(uuids=[sink], refuse_trust_write=True), [], BT_OUTCOME_PAIRED_UNTRUSTED),
            ("not bonded", dict(uuids=[sink], mode="not_saved"), [], BT_OUTCOME_NOT_SAVED),
            ("bonded before", dict(uuids=[sink], paired=True, bonded=True, connected=True), [sink], BT_OUTCOME_CONNECTED),
        )
        with PrivateBluezBus() as bus:
            for number, (name, opts, calls, outcome) in enumerate(cases, start=1):
                with self.subTest(name):
                    addr = f"02:00:0A:00:00:{number:02d}"
                    dev = bus.add_device(addr, name, **{"mode": "just_works", "connect_after_pair": True, **opts})
                    sess = PairSession(bus, 1100 + number, addr)
                    res = recv_msg(sess.ui_sock)
                    sess.wait_done()
                    self.assertEqual((dev.profile_calls, res["outcome"]), (calls, outcome))

    @needs_commit(REPO_ROOT, "e544320")
    def test_before_fix_e62ae63_fails_and_old_vs_old_control_passes(self):
        """Prove unmodified e62ae63 flip-bt-peers passes list/forget control but FAILS real PIN/passkey/confirm."""
        old_script_text = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "show", "e544320:build/rootfs-overlay/usr/local/sbin/flip-bt-peers"],
            text=True,
        )

        with PrivateBluezBus() as bus, tempfile.TemporaryDirectory(prefix="flip-bt-old-") as wrap_dir:
            # Patch only the lock path in a temp copy of e62ae63 flip-bt-peers so it runs unprivileged in sandbox
            patched_old = Path(wrap_dir) / "flip-bt-peers-e62ae63"
            patched_old.write_text(
                old_script_text.replace(
                    "/run/lock/flip-bt-operation.lock", bus.lock_path
                ),
                encoding="utf-8",
            )
            patched_old.chmod(0o755)
            env = {"PATH": "/usr/bin:/bin", "DBUS_SYSTEM_BUS_ADDRESS": bus.bus_address}

            # 1. Old-vs-old control: list, connect, disconnect, forget on an already-bonded peer PASS!
            bonded_dev = bus.add_device(
                "02:00:09:00:00:01", "Saved Headphones", paired=True, bonded=True, trusted=True
            )
            r_list = subprocess.run([str(patched_old), "list"], capture_output=True, text=True, env=env)
            self.assertEqual(r_list.returncode, 0)
            self.assertIn("02:00:09:00:00:01\tpaired\tSaved Headphones", r_list.stdout)

            r_conn = subprocess.run(
                [str(patched_old), "connect", "02:00:09:00:00:01"],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(r_conn.returncode, 0)
            self.assertEqual(r_conn.stdout.strip(), "connected")
            self.assertTrue(bonded_dev.connected)

            # 2. Before-the-fix failure: e62ae63 flip-bt-peers pair CANNOT handle PIN, passkey, or confirmation!
            for idx, mode in enumerate(("confirm", "passkey_entry", "pin_entry"), start=2):
                addr = f"02:00:09:00:00:0{idx}"
                peer = bus.add_device(addr, f"Interactive {mode}", mode=mode, passkey=345678, pin="4321")
                r_old = subprocess.run(
                    [str(patched_old), "pair", addr],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=10,
                )
                self.assertNotEqual(
                    r_old.returncode,
                    0,
                    f"e62ae63 unexpectedly paired {mode} without keypad agent!",
                )
                self.assertFalse(peer.bonded)

                # Now run our new flip-bt-pair against the EXACT SAME peer on the EXACT SAME bus -> PASSES!
                sess = PairSession(bus, 1000 + idx, addr)
                prompt = recv_msg(sess.ui_sock)
                if mode == "confirm":
                    sess.send_action(BT_ACTION_ACCEPT, req_id=prompt["req_id"], action_seq=1)
                elif mode == "passkey_entry":
                    sess.send_action(
                        BT_ACTION_SUBMIT_PASSKEY,
                        req_id=prompt["req_id"],
                        action_seq=1,
                        secret="345678",
                    )
                else:
                    sess.send_action(
                        BT_ACTION_SUBMIT_PIN,
                        req_id=prompt["req_id"],
                        action_seq=1,
                        secret="4321",
                    )
                self.assertEqual(recv_msg(sess.ui_sock)["ack_status"], BT_ACK_APPLIED)
                res = recv_msg(sess.ui_sock)
                sess.wait_done()
                self.assertTrue(peer.bonded and res["bonded"] and res["trusted"])
                self.assertEqual(res["outcome"], BT_OUTCOME_PAIRED)


if __name__ == "__main__":
    unittest.main(verbosity=2)
