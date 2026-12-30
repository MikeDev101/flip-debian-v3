#!/usr/bin/env python3
"""Private test-bus BlueZ daemon modeling bluetoothd 5.82/5.85 Agent1, Device1 and discovery.

Discovery model (bluetoothd adapter.c / device.c): an unpaired Device1 is temporary and is removed
(InterfacesRemoved) TemporaryTimeout seconds after it was last seen, i.e. after the last discovery client
stops, unless it is connected or being paired. A peer that is in range comes back (InterfacesAdded) when a
discovery runs whose filter lets it through: a Pattern must be a prefix of its address or name.
"""

import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

ADAPTER_PATH = "/org/bluez/hci0"
BLUEZ_BUS = "org.bluez"
OBJ_MGR_IF = "org.freedesktop.DBus.ObjectManager"
PROPS_IF = "org.freedesktop.DBus.Properties"
AGENT_MGR_IF = "org.bluez.AgentManager1"
ADAPTER_IF = "org.bluez.Adapter1"
DEVICE_IF = "org.bluez.Device1"
AGENT_IF = "org.bluez.Agent1"

VALID_CAPABILITIES = {
    "DisplayOnly",
    "DisplayYesNo",
    "KeyboardOnly",
    "NoInputNoOutput",
    "KeyboardDisplay",
}

MSG_STRUCT = struct.Struct("<IHBBQIIHBBBBBBBBBB18s18s97s64s23s")
assert MSG_STRUCT.size == 256

BT_PAIR_MAGIC = 0x42545031
BT_PAIR_VERSION = 1

BT_MSG_START = 1
BT_MSG_PROMPT = 2
BT_MSG_PROMPT_CANCEL = 3
BT_MSG_ACTION = 4
BT_MSG_ACK = 5
BT_MSG_RESULT = 6

BT_PROMPT_CONFIRM_PASSKEY = 1
BT_PROMPT_AUTHORIZE_PAIRING = 2
BT_PROMPT_ENTER_PASSKEY = 3
BT_PROMPT_ENTER_PIN = 4
BT_PROMPT_DISPLAY_PASSKEY = 5
BT_PROMPT_DISPLAY_PIN = 6

BT_ACTION_ACCEPT = 1
BT_ACTION_SUBMIT_PASSKEY = 2
BT_ACTION_SUBMIT_PIN = 3
BT_ACTION_REJECT = 4
BT_ACTION_CANCEL_OP = 5

BT_ACK_APPLIED = 1
BT_ACK_STALE = 2
BT_ACK_INVALID = 3

BT_OUTCOME_PAIRED = 1
BT_OUTCOME_CONNECTED = 2
BT_OUTCOME_PAIRED_UNTRUSTED = 3
BT_OUTCOME_NOT_SAVED = 4
BT_OUTCOME_CANCELLED = 5
BT_OUTCOME_REJECTED = 6
BT_OUTCOME_TIMED_OUT = 7
BT_OUTCOME_FAILED = 8
BT_OUTCOME_BUSY = 9
BT_OUTCOME_UNAVAILABLE = 10
BT_OUTCOME_UNREACHABLE = 11

BT_CANCEL_NONE = 0
BT_CANCEL_BACK = 1
BT_CANCEL_END = 2
BT_CANCEL_INCOMING_CALL = 3
BT_CANCEL_LID_CLOSED = 4
BT_CANCEL_REMOTE = 5
BT_CANCEL_DAEMON_RESTART = 6
BT_CANCEL_TIMEOUT = 7


def cstr_decode(raw: bytes) -> str:
    end = raw.find(b"\x00")
    if end != -1:
        raw = raw[:end]
    return raw.decode("utf-8", errors="replace")


def cstr_encode(text: str, size: int) -> bytes:
    b = text.encode("utf-8")[: size - 1]
    return b + b"\x00" * (size - len(b))


def pack_pair_msg(
    msg_type: int,
    op_id: int,
    address: str,
    *,
    prompt_kind: int = 0,
    req_id: int = 0,
    action_seq: int = 0,
    entered: int = 0,
    action: int = 0,
    ack_status: int = 0,
    outcome: int = 0,
    cancel_reason: int = 0,
    available: int = 0,
    paired: int = 0,
    bonded: int = 0,
    connected: int = 0,
    trusted: int = 0,
    secret: str = "",
    peer_name: str = "",
    bluez_error: str = "",
    magic: int = BT_PAIR_MAGIC,
    version: int = BT_PAIR_VERSION,
    reserved: int = 0,
    pad: bytes = b"\x00" * 23,
) -> bytes:
    return MSG_STRUCT.pack(
        magic,
        version,
        msg_type,
        prompt_kind,
        op_id,
        req_id,
        action_seq,
        entered,
        action,
        ack_status,
        outcome,
        cancel_reason,
        available,
        paired,
        bonded,
        connected,
        trusted,
        reserved,
        cstr_encode(address, 18),
        cstr_encode(secret, 18),
        cstr_encode(peer_name, 97),
        cstr_encode(bluez_error, 64),
        pad,
    )


def unpack_pair_msg(data: bytes) -> dict:
    assert len(data) == 256, f"unexpected packet size {len(data)}"
    fields = MSG_STRUCT.unpack(data)
    return {
        "magic": fields[0],
        "version": fields[1],
        "type": fields[2],
        "prompt_kind": fields[3],
        "op_id": fields[4],
        "req_id": fields[5],
        "action_seq": fields[6],
        "entered": fields[7],
        "action": fields[8],
        "ack_status": fields[9],
        "outcome": fields[10],
        "cancel_reason": fields[11],
        "available": bool(fields[12]),
        "paired": bool(fields[13]),
        "bonded": bool(fields[14]),
        "connected": bool(fields[15]),
        "trusted": bool(fields[16]),
        "reserved": fields[17],
        "address": cstr_decode(fields[18]),
        "secret": cstr_decode(fields[19]),
        "peer_name": cstr_decode(fields[20]),
        "bluez_error": cstr_decode(fields[21]),
    }


class BluezDBusError(dbus.DBusException):
    def __init__(self, name: str, msg: str = ""):
        super().__init__(msg)
        self._dbus_error_name = name


class MockDevice(dbus.service.Object):
    def __init__(self, daemon, address: str, name: str, **opts):
        self.daemon = daemon
        self.address = address
        self.path = ADAPTER_PATH + "/dev_" + address.replace(":", "_")
        super().__init__(daemon.bus, self.path)
        self.name = name
        self.alias = opts.get("alias", name)
        self.paired = bool(opts.get("paired", False))
        self.bonded = bool(opts.get("bonded", False))
        self.connected = bool(opts.get("connected", False))
        self.trusted = bool(opts.get("trusted", False))
        self.mode = opts.get("mode", "confirm")
        self.expected_passkey = int(opts.get("passkey", 482910))
        self.expected_pin = str(opts.get("pin", "7392"))
        self.uuids = list(opts.get("uuids", ["0000111e-0000-1000-8000-00805f9b34fb"]))
        self.profile_error = opts.get("profile_error")          # ConnectProfile fails with this error name
        self.profile_calls = []
        self.connect_after_pair = bool(opts.get("connect_after_pair", False))
        self.refuse_trust_write = bool(opts.get("refuse_trust_write", False))
        self.require_pairable = bool(opts.get("require_pairable", True))
        self.remove_on_fail = bool(opts.get("remove_on_fail", False))
        self.emit_props_before_return = bool(opts.get("emit_props_before_return", False))
        self.wrong_peer_path = opts.get("wrong_peer_path", ADAPTER_PATH + "/dev_DE_AD_BE_EF_00_99")
        self.display_hold_ms = int(opts.get("display_hold_ms", 120))
        self.include_mfg_data = bool(opts.get("include_mfg_data", False))
        self.expire_on_pair = bool(opts.get("expire_on_pair", False))
        self.trust_on_pair = bool(opts.get("trust_on_pair", False))   # Trusted set by someone else mid-attempt
        self.opts = dict(opts)
        self.active_pair = None
        self.cancel_count = 0
        self.pair_callers = []
        self.wrong_peer_results = []

    def props_dict(self):
        d = {
            "Adapter": dbus.ObjectPath(ADAPTER_PATH),
            "Address": dbus.String(self.address, variant_level=1),
            "Name": dbus.String(self.name, variant_level=1),
            "Alias": dbus.String(self.alias, variant_level=1),
            "Paired": dbus.Boolean(self.paired, variant_level=1),
            "Bonded": dbus.Boolean(self.bonded, variant_level=1),
            "Connected": dbus.Boolean(self.connected, variant_level=1),
            "Trusted": dbus.Boolean(self.trusted, variant_level=1),
            "RSSI": dbus.Int16(-58, variant_level=1),
            "UUIDs": dbus.Array(
                [dbus.String(uuid) for uuid in self.uuids],
                signature="s",
                variant_level=1,
            ),
        }
        if self.include_mfg_data:
            d["ManufacturerData"] = dbus.Dictionary(
                {dbus.UInt16(0x004C): dbus.Array([dbus.Byte(1), dbus.Byte(2)], signature="y", variant_level=1)},
                signature="qv",
                variant_level=1,
            )
        return dbus.Dictionary(d, signature="sv")

    @dbus.service.signal(PROPS_IF, signature="sa{sv}as")
    def PropertiesChanged(self, iface, changed, invalidated):
        pass

    @dbus.service.method(PROPS_IF, in_signature="s", out_signature="a{sv}")
    def GetAll(self, iface):
        if iface != DEVICE_IF:
            raise BluezDBusError("org.freedesktop.DBus.Error.UnknownInterface", iface)
        if self.address not in self.daemon.devices:
            raise BluezDBusError("org.freedesktop.DBus.Error.UnknownObject", self.path)
        return self.props_dict()

    @dbus.service.method(PROPS_IF, in_signature="ss", out_signature="v")
    def Get(self, iface, prop):
        d = self.GetAll(iface)
        if prop not in d:
            raise BluezDBusError("org.freedesktop.DBus.Error.UnknownProperty", prop)
        return d[prop]

    @dbus.service.method(PROPS_IF, in_signature="ssv", out_signature="")
    def Set(self, iface, prop, val):
        if iface != DEVICE_IF or prop != "Trusted" or not isinstance(val, dbus.Boolean):
            raise BluezDBusError("org.bluez.Error.InvalidArguments", prop)
        if self.refuse_trust_write:
            raise BluezDBusError("org.bluez.Error.Failed", "Trust storage refused")
        self.trusted = bool(val)
        self.PropertiesChanged(DEVICE_IF, {"Trusted": dbus.Boolean(self.trusted)}, [])

    def _finish_success(self, pair_state, bonded=True):
        if self.active_pair is not pair_state or pair_state["done"]:
            return
        pair_state["done"] = True
        self.active_pair = None
        self.paired = True
        self.bonded = bonded and (self.daemon.pairable or not self.require_pairable)
        if self.trust_on_pair:
            self.trusted = True
        if self.connect_after_pair:
            self.connected = True
        changed = {
            "Paired": dbus.Boolean(self.paired),
            "Bonded": dbus.Boolean(self.bonded),
            "Connected": dbus.Boolean(self.connected),
            "Trusted": dbus.Boolean(self.trusted),
        }
        if self.emit_props_before_return:
            self.PropertiesChanged(DEVICE_IF, changed, [])
            pair_state["reply_cb"]()
        else:
            pair_state["reply_cb"]()
            GLib.idle_add(lambda: self.PropertiesChanged(DEVICE_IF, changed, []) and False)

    def _finish_error(self, pair_state, err_name: str, msg: str = ""):
        if self.active_pair is not pair_state or pair_state["done"]:
            return
        pair_state["done"] = True
        self.active_pair = None
        if self.remove_on_fail and self.address in self.daemon.devices:
            del self.daemon.devices[self.address]
            self.remove_from_connection()
        pair_state["err_cb"](BluezDBusError(err_name, msg or err_name))

    def _map_agent_error(self, pair_state, exc):
        ename = getattr(exc, "get_dbus_name", lambda: "")()
        if ename in ("org.bluez.Error.Canceled",):
            self._finish_error(pair_state, "org.bluez.Error.AuthenticationCanceled")
        elif ename in ("org.freedesktop.DBus.Error.NoReply", "org.freedesktop.DBus.Error.Timeout"):
            self._finish_error(pair_state, "org.bluez.Error.AuthenticationTimeout")
        else:
            self._finish_error(pair_state, "org.bluez.Error.AuthenticationRejected")

    @dbus.service.method(
        DEVICE_IF,
        in_signature="",
        out_signature="",
        async_callbacks=("reply_cb", "err_cb"),
        sender_keyword="sender",
    )
    def Pair(self, reply_cb, err_cb, sender=None):
        self.pair_callers.append(sender)
        self.daemon.discovery_history.append(("pair", sender))
        if self.expire_on_pair:
            # TemporaryTimeout fired while paging: bluetoothd removes the object and cancels the bonding.
            self.daemon.remove_device_object(self.address, reappears_as=dict(self.opts, expire_on_pair=False))
            err_cb(BluezDBusError("org.bluez.Error.AuthenticationCanceled", "Authentication Canceled"))
            return
        if self.mode == "page_timeout":
            # MGMT_STATUS_CONNECT_FAILED -> new_authentication_return(): ConnectionAttemptFailed.
            GLib.timeout_add(30, lambda: err_cb(BluezDBusError(
                "org.bluez.Error.ConnectionAttemptFailed", "Page Timeout")) or False)
            return
        if self.mode == "in_progress" or self.active_pair is not None:
            err_cb(BluezDBusError("org.bluez.Error.InProgress", "Operation already in progress"))
            return
        if self.bonded:
            err_cb(BluezDBusError("org.bluez.Error.AlreadyExists", "Already Paired"))
            return

        # Match bluetoothd pair_device (0xd9358..0xd9394): caller's own agent first, then default_agent!
        agent_entry = self.daemon.agents.get(sender)
        if agent_entry is None and self.daemon.default_agents:
            def_sender = self.daemon.default_agents[-1]
            agent_entry = self.daemon.agents.get(def_sender)
            agent_sender = def_sender
        else:
            agent_sender = sender

        pair_state = {
            "sender": sender,
            "agent_sender": agent_sender,
            "agent": agent_entry,
            "reply_cb": reply_cb,
            "err_cb": err_cb,
            "done": False,
            "display_pin_ack": False,
        }
        self.active_pair = pair_state

        if self.mode == "just_works":
            GLib.timeout_add(30, lambda: self._finish_success(pair_state, bonded=True) or False)
            return
        if self.mode == "not_saved":
            GLib.timeout_add(30, lambda: self._finish_success(pair_state, bonded=False) or False)
            return

        if agent_entry is None:
            # No interactive agent (NoInputNoOutput): cannot perform MITM / PIN / passkey!
            GLib.timeout_add(
                20,
                lambda: self._finish_error(
                    pair_state, "org.bluez.Error.AuthenticationFailed", "No agent"
                )
                or False,
            )
            return

        agent_path, capability = agent_entry
        if capability == "NoInputNoOutput":
            GLib.timeout_add(
                20,
                lambda: self._finish_error(
                    pair_state, "org.bluez.Error.AuthenticationRejected", "Capability insufficient"
                )
                or False,
            )
            return

        proxy = self.daemon.bus.get_object(agent_sender, agent_path)
        agent_iface = dbus.Interface(proxy, AGENT_IF)

        if self.mode in ("confirm", "confirm_wrong_peer_first", "daemon_restart_mid_prompt", "remote_cancel_mid_prompt", "release_mid_pair"):
            if self.mode == "confirm_wrong_peer_first":
                def ok_wrong():
                    self.wrong_peer_results.append("APPROVED_WRONG_PEER")

                def err_wrong(e):
                    self.wrong_peer_results.append(e.get_dbus_name())

                agent_iface.RequestConfirmation(
                    dbus.ObjectPath(self.wrong_peer_path),
                    dbus.UInt32(111111),
                    reply_handler=ok_wrong,
                    error_handler=err_wrong,
                )

            agent_iface.RequestConfirmation(
                dbus.ObjectPath(self.path),
                dbus.UInt32(self.expected_passkey),
                reply_handler=lambda: self._finish_success(pair_state, bonded=True),
                error_handler=lambda e: self._map_agent_error(pair_state, e),
                timeout=10.0,
            )
            if self.mode == "remote_cancel_mid_prompt":
                def do_remote_cancel():
                    if self.active_pair is pair_state and not pair_state["done"]:
                        agent_iface.Cancel(ignore_reply=True)
                        self._finish_error(pair_state, "org.bluez.Error.AuthenticationCanceled")
                    return False
                GLib.timeout_add(120, do_remote_cancel)
            elif self.mode == "release_mid_pair":
                def do_release():
                    if self.active_pair is pair_state and not pair_state["done"]:
                        self.daemon.agents.pop(agent_sender, None)
                        agent_iface.Release(ignore_reply=True)
                        self._finish_error(pair_state, "org.bluez.Error.AuthenticationCanceled")
                    return False
                GLib.timeout_add(120, do_release)
            elif self.mode == "daemon_restart_mid_prompt":
                GLib.timeout_add(120, lambda: self.daemon.restart_bus_name() or False)
            return

        if self.mode == "authorize":
            agent_iface.RequestAuthorization(
                dbus.ObjectPath(self.path),
                reply_handler=lambda: self._finish_success(pair_state, bonded=True),
                error_handler=lambda e: self._map_agent_error(pair_state, e),
                timeout=10.0,
            )
            return

        if self.mode == "authorize_service":
            agent_iface.AuthorizeService(
                dbus.ObjectPath(self.path),
                dbus.String("0000111e-0000-1000-8000-00805f9b34fb"),
                reply_handler=lambda: self._finish_success(pair_state, bonded=True),
                error_handler=lambda e: self._map_agent_error(pair_state, e),
                timeout=10.0,
            )
            return

        if self.mode == "passkey_entry":
            def on_passkey(pk):
                if int(pk) == self.expected_passkey:
                    self._finish_success(pair_state, bonded=True)
                else:
                    self._finish_error(pair_state, "org.bluez.Error.AuthenticationFailed")

            agent_iface.RequestPasskey(
                dbus.ObjectPath(self.path),
                reply_handler=on_passkey,
                error_handler=lambda e: self._map_agent_error(pair_state, e),
                timeout=10.0,
            )
            return

        if self.mode == "pin_entry":
            def on_pin(pin):
                s = str(pin)
                if 1 <= len(s) <= 16 and s == self.expected_pin:
                    self._finish_success(pair_state, bonded=True)
                else:
                    self._finish_error(pair_state, "org.bluez.Error.AuthenticationFailed")

            agent_iface.RequestPinCode(
                dbus.ObjectPath(self.path),
                reply_handler=on_pin,
                error_handler=lambda e: self._map_agent_error(pair_state, e),
                timeout=10.0,
            )
            return

        if self.mode == "display_passkey":
            agent_iface.DisplayPasskey(
                dbus.ObjectPath(self.path),
                dbus.UInt32(self.expected_passkey),
                dbus.UInt16(0),
                ignore_reply=True,
            )
            half = max(30, self.display_hold_ms // 2)

            def step_progress():
                if self.active_pair is pair_state and not pair_state["done"]:
                    agent_iface.DisplayPasskey(
                        dbus.ObjectPath(self.path),
                        dbus.UInt32(self.expected_passkey),
                        dbus.UInt16(3),
                        ignore_reply=True,
                    )
                return False

            def step_finish():
                if self.active_pair is pair_state and not pair_state["done"]:
                    self._finish_success(pair_state, bonded=True)
                return False

            GLib.timeout_add(half, step_progress)
            GLib.timeout_add(self.display_hold_ms, step_finish)
            return

        if self.mode == "display_pin":
            # Match bluetoothd 0xc4130/0xdbf60: waits for DisplayPinCode's empty return
            # BEFORE sending MGMT_OP_PIN_CODE_REPLY and completing remote entry!
            def on_display_pin_returned():
                pair_state["display_pin_ack"] = True
                GLib.timeout_add(
                    self.display_hold_ms,
                    lambda: self._finish_success(pair_state, bonded=True) or False,
                )

            agent_iface.DisplayPinCode(
                dbus.ObjectPath(self.path),
                dbus.String(self.expected_pin),
                reply_handler=on_display_pin_returned,
                error_handler=lambda e: self._map_agent_error(pair_state, e),
                timeout=10.0,
            )
            return

        self._finish_error(pair_state, "org.bluez.Error.Failed", f"unknown mode {self.mode}")

    @dbus.service.method(DEVICE_IF, in_signature="", out_signature="")
    def CancelPairing(self):
        self.cancel_count += 1
        pair_state = self.active_pair
        if not pair_state or pair_state["done"]:
            raise BluezDBusError("org.bluez.Error.DoesNotExist", "Does Not Exist")
        agent_entry = pair_state.get("agent")
        if agent_entry is not None:
            agent_path, _ = agent_entry
            try:
                proxy = self.daemon.bus.get_object(pair_state["agent_sender"], agent_path)
                dbus.Interface(proxy, AGENT_IF).Cancel(ignore_reply=True)
            except Exception:
                pass
        self._finish_error(pair_state, "org.bluez.Error.AuthenticationCanceled", "Canceled")

    @dbus.service.method(DEVICE_IF, in_signature="", out_signature="")
    def Connect(self):
        if not self.bonded:
            raise BluezDBusError("org.bluez.Error.Failed", "Not bonded")
        self.connected = True

    @dbus.service.method(DEVICE_IF, in_signature="s", out_signature="")
    def ConnectProfile(self, uuid):
        self.profile_calls.append(str(uuid))
        if self.profile_error:
            raise BluezDBusError(self.profile_error, "profile")
        self.connected = True

    @dbus.service.method(DEVICE_IF, in_signature="", out_signature="")
    def Disconnect(self):
        self.connected = False


class MockRootObject(dbus.service.Object):
    def __init__(self, daemon):
        self.daemon = daemon
        super().__init__(daemon.bus, "/")

    @dbus.service.signal(OBJ_MGR_IF, signature="oa{sa{sv}}")
    def InterfacesAdded(self, path, interfaces):
        pass

    @dbus.service.signal(OBJ_MGR_IF, signature="oas")
    def InterfacesRemoved(self, path, interfaces):
        pass

    @dbus.service.method(OBJ_MGR_IF, in_signature="", out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        objs = {
            dbus.ObjectPath(ADAPTER_PATH): dbus.Dictionary(
                {ADAPTER_IF: self.daemon.adapter_obj.props_dict()},
                signature="sa{sv}",
            )
        }
        for dev in list(self.daemon.devices.values()):
            objs[dbus.ObjectPath(dev.path)] = dbus.Dictionary(
                {DEVICE_IF: dev.props_dict()},
                signature="sa{sv}",
            )
        return dbus.Dictionary(objs, signature="oa{sa{sv}}")


class MockAgentManager(dbus.service.Object):
    def __init__(self, daemon):
        self.daemon = daemon
        super().__init__(daemon.bus, "/org/bluez")

    @dbus.service.method(AGENT_MGR_IF, in_signature="os", out_signature="", sender_keyword="sender")
    def RegisterAgent(self, agent, capability, sender=None):
        cap = str(capability)
        if cap not in VALID_CAPABILITIES:
            raise BluezDBusError("org.bluez.Error.InvalidArguments", cap)
        if sender in self.daemon.agents:
            raise BluezDBusError("org.bluez.Error.AlreadyExists", "Already Exists")
        self.daemon.agents[sender] = (str(agent), cap)
        self.daemon.register_history.append((sender, str(agent), cap))

    @dbus.service.method(AGENT_MGR_IF, in_signature="o", out_signature="", sender_keyword="sender")
    def UnregisterAgent(self, agent, sender=None):
        entry = self.daemon.agents.get(sender)
        if not entry or entry[0] != str(agent):
            raise BluezDBusError("org.bluez.Error.DoesNotExist", "Does Not Exist")
        del self.daemon.agents[sender]
        self.daemon.unregister_history.append((sender, str(agent)))

    @dbus.service.method(AGENT_MGR_IF, in_signature="o", out_signature="", sender_keyword="sender")
    def RequestDefaultAgent(self, agent, sender=None):
        if sender not in self.daemon.agents or self.daemon.agents[sender][0] != str(agent):
            raise BluezDBusError("org.bluez.Error.DoesNotExist", "Does Not Exist")
        self.daemon.default_agent_requests.append((sender, str(agent)))
        if sender not in self.daemon.default_agents:
            self.daemon.default_agents.append(sender)


class MockAdapter(dbus.service.Object):
    def __init__(self, daemon):
        self.daemon = daemon
        super().__init__(daemon.bus, ADAPTER_PATH)

    def props_dict(self):
        return dbus.Dictionary(
            {
                "Address": dbus.String("02:11:22:33:44:55"),
                "Powered": dbus.Boolean(self.daemon.powered),
                "Pairable": dbus.Boolean(self.daemon.pairable),
                "PairableTimeout": dbus.UInt32(self.daemon.pairable_timeout),
                "Discovering": dbus.Boolean(bool(self.daemon.discovery_clients)),
            },
            signature="sv",
        )

    @dbus.service.method(PROPS_IF, in_signature="s", out_signature="a{sv}")
    def GetAll(self, iface):
        if iface != ADAPTER_IF:
            raise BluezDBusError("org.freedesktop.DBus.Error.UnknownInterface", iface)
        return self.props_dict()

    @dbus.service.method(PROPS_IF, in_signature="ss", out_signature="v")
    def Get(self, iface, prop):
        d = self.GetAll(iface)
        if prop not in d:
            raise BluezDBusError("org.freedesktop.DBus.Error.UnknownProperty", prop)
        return d[prop]

    @dbus.service.method(PROPS_IF, in_signature="ssv", out_signature="")
    def Set(self, iface, prop, val):
        if iface != ADAPTER_IF:
            raise BluezDBusError("org.bluez.Error.InvalidArguments", iface)
        if prop == "Pairable" and isinstance(val, dbus.Boolean):
            self.daemon.pairable = bool(val)
            self.daemon.adapter_set_history.append(("Pairable", bool(val)))
            return
        if prop == "PairableTimeout" and isinstance(val, (dbus.UInt32, int)):
            self.daemon.pairable_timeout = int(val)
            self.daemon.adapter_set_history.append(("PairableTimeout", int(val)))
            return
        if prop == "Powered" and isinstance(val, dbus.Boolean):
            self.daemon.powered = bool(val)
            self.daemon.adapter_set_history.append(("Powered", bool(val)))
            return
        raise BluezDBusError("org.bluez.Error.InvalidArguments", prop)

    @dbus.service.method(ADAPTER_IF, in_signature="a{sv}", out_signature="", sender_keyword="sender")
    def SetDiscoveryFilter(self, props, sender=None):
        filt = {}
        for key, val in props.items():
            if key == "Transport" and isinstance(val, dbus.String) and str(val) in ("auto", "bredr", "le"):
                filt[str(key)] = str(val)
            elif key == "Pattern" and isinstance(val, dbus.String):
                filt[str(key)] = str(val)
            else:
                raise BluezDBusError("org.bluez.Error.InvalidArguments", str(key))
        self.daemon.discovery_history.append(("filter", sender, filt))
        if filt:
            self.daemon.discovery_filters[sender] = filt
        else:
            self.daemon.discovery_filters.pop(sender, None)

    @dbus.service.method(ADAPTER_IF, in_signature="", out_signature="", sender_keyword="sender")
    def StartDiscovery(self, sender=None):
        if not self.daemon.powered:
            raise BluezDBusError("org.bluez.Error.NotReady", "Resource Not Ready")
        if sender in self.daemon.discovery_clients:
            raise BluezDBusError("org.bluez.Error.InProgress", "Operation already in progress")
        self.daemon.discovery_history.append(("start", sender))
        self.daemon.discovery_clients.add(sender)
        self.daemon.discovery_started.set()
        self.daemon.schedule_inquiry()

    @dbus.service.method(ADAPTER_IF, in_signature="", out_signature="", sender_keyword="sender")
    def StopDiscovery(self, sender=None):
        if sender not in self.daemon.discovery_clients:
            raise BluezDBusError("org.bluez.Error.Failed", "No discovery started")
        self.daemon.discovery_history.append(("stop", sender))
        self.daemon.end_discovery(sender)

    @dbus.service.method(ADAPTER_IF, in_signature="o", out_signature="")
    def RemoveDevice(self, path):
        p = str(path)
        for addr, dev in list(self.daemon.devices.items()):
            if dev.path == p:
                dev.remove_from_connection()
                del self.daemon.devices[addr]
                return
        raise BluezDBusError("org.bluez.Error.DoesNotExist", p)


class PrivateBluezBus:
    """Self-contained private dbus-daemon + mock org.bluez service."""

    def __init__(self, *, powered=True, pairable=False, pairable_timeout=180,
                 temporary_timeout=None, inquiry_delay=0.08):
        self.tmpdir = tempfile.mkdtemp(prefix="flip-bt-bus-")
        os.chmod(self.tmpdir, 0o700)
        self.sock_path = os.path.join(self.tmpdir, "bus")
        self.lock_path = os.path.join(self.tmpdir, "bt.lock")
        self.conf_path = os.path.join(self.tmpdir, "bus.conf")
        with open(self.conf_path, "w", encoding="utf-8") as f:
            f.write(
                f"""<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-BUS Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>custom</type>
  <listen>unix:path={self.sock_path}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow own="*"/>
    <allow send_destination="*"/>
    <allow send_interface="*"/>
    <allow receive_sender="*"/>
  </policy>
</busconfig>
"""
            )
        self.bus_proc = subprocess.Popen(
            ["dbus-daemon", f"--config-file={self.conf_path}", "--nofork", "--nopidfile"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 5.0
        while not os.path.exists(self.sock_path):
            if time.monotonic() > deadline:
                raise RuntimeError("dbus-daemon socket did not appear")
            time.sleep(0.01)

        self.bus_address = f"unix:path={self.sock_path}"
        self.powered = powered
        self.pairable = pairable
        self.pairable_timeout = pairable_timeout

        self.agents = {}
        self.default_agents = []
        self.default_agent_requests = []
        self.register_history = []
        self.unregister_history = []
        self.unclean_agent_disconnects = []
        self.adapter_set_history = []
        self.devices = {}
        # Discovery: peers in range (address -> (name, opts)), clients, filters, timers, history.
        self.temporary_timeout = temporary_timeout
        self.inquiry_delay = inquiry_delay
        self.in_range = {}
        self.discovery_clients = set()
        self.discovery_filters = {}
        self.discovery_history = []
        self.discovery_started = threading.Event()
        self.expiry_timers = {}

        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        self._ready = threading.Event()
        self.loop = None
        self.bus = None
        self.bus_name = None
        self.root_obj = None
        self.agent_mgr_obj = None
        self.adapter_obj = None
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        if not self._ready.wait(5.0):
            raise RuntimeError("Mock org.bluez service failed to start")

    def _on_name_owner_changed(self, name, old_owner, new_owner):
        if old_owner and not new_owner:
            # bluetoothd's discovery disconnect watch: a client that leaves stops its discovery.
            self.discovery_filters.pop(old_owner, None)
            if old_owner in self.discovery_clients:
                self.discovery_history.append(("disconnect", old_owner))
                self.end_discovery(old_owner)
        if old_owner and not new_owner and old_owner in self.agents:
            # Client dropped off the bus without UnregisterAgent!
            del self.agents[old_owner]
            self.unclean_agent_disconnects.append(old_owner)
            for dev in list(self.devices.values()):
                if dev.active_pair and dev.active_pair["sender"] == old_owner:
                    dev._finish_error(dev.active_pair, "org.bluez.Error.AuthenticationCanceled")

    def _bind_bluez_objects(self):
        self.bus = dbus.bus.BusConnection(self.bus_address)
        self.bus.add_signal_receiver(
            self._on_name_owner_changed,
            signal_name="NameOwnerChanged",
            dbus_interface="org.freedesktop.DBus",
        )
        self.bus_name = dbus.service.BusName(
            BLUEZ_BUS,
            self.bus,
            allow_replacement=True,
            replace_existing=True,
            do_not_queue=True,
        )
        self.root_obj = MockRootObject(self)
        self.agent_mgr_obj = MockAgentManager(self)
        self.adapter_obj = MockAdapter(self)

    def _run_loop(self):
        self.loop = GLib.MainLoop()
        self._bind_bluez_objects()
        self._ready.set()
        self.loop.run()

    def add_device(self, address: str, name: str, **opts) -> MockDevice:
        done = threading.Event()
        holder = {}

        def _create():
            holder["dev"] = self.create_device_object(address, name, opts)
            done.set()
            return False

        self.in_range[address] = (name, dict(opts))
        GLib.idle_add(_create)
        done.wait(3.0)
        return holder["dev"]

    # ---- Discovery and TemporaryTimeout (run on the GLib loop thread) ----

    def in_loop(self, fn):
        """Run fn on the mock's loop thread and return its result."""
        done = threading.Event()
        holder = {}

        def _run():
            holder["value"] = fn()
            done.set()
            return False

        GLib.idle_add(_run)
        assert done.wait(3.0), "mock loop did not run"
        return holder.get("value")

    def create_device_object(self, address, name, opts):
        dev = MockDevice(self, address, name, **opts)
        self.devices[address] = dev
        self.root_obj.InterfacesAdded(dbus.ObjectPath(dev.path), {DEVICE_IF: dev.props_dict()})
        return dev

    def remove_device_object(self, address, reappears_as=None):
        dev = self.devices.pop(address, None)
        timer = self.expiry_timers.pop(address, None)
        if timer:
            GLib.source_remove(timer)
        if dev is None:
            return
        dev.active_pair = None
        dev.remove_from_connection()
        self.root_obj.InterfacesRemoved(dbus.ObjectPath(dev.path), [DEVICE_IF])
        if reappears_as is not None and address in self.in_range:
            self.in_range[address] = (dev.name, reappears_as)

    def is_temporary(self, dev):
        return not (dev.paired or dev.bonded or dev.trusted or dev.connected)

    def arm_expiry(self, address):
        if self.temporary_timeout is None or address not in self.devices:
            return
        old = self.expiry_timers.pop(address, None)
        if old:
            GLib.source_remove(old)

        def _expire():
            self.expiry_timers.pop(address, None)
            dev = self.devices.get(address)
            if dev is None or not self.is_temporary(dev):
                return False
            if dev.active_pair is not None:
                self.arm_expiry(address)   # connected while pairing: the timer restarts afterwards
                return False
            self.remove_device_object(address)
            return False

        self.expiry_timers[address] = GLib.timeout_add(int(self.temporary_timeout * 1000), _expire)

    def discoverable_now(self, address, name):
        """bluetoothd device_is_discoverable(): with any client Pattern, only prefix matches pass."""
        patterns = [self.discovery_filters[c].get("Pattern") for c in self.discovery_clients
                    if c in self.discovery_filters and "Pattern" in self.discovery_filters[c]]
        if not patterns:
            return True
        return any(not p or address.startswith(p) or name.startswith(p) for p in patterns)

    def schedule_inquiry(self):
        def _inquiry():
            if not self.discovery_clients:
                return False
            for address, (name, opts) in list(self.in_range.items()):
                if not self.discoverable_now(address, name):
                    continue
                if address in self.devices:
                    old = self.expiry_timers.pop(address, None)
                    if old:
                        GLib.source_remove(old)
                else:
                    self.create_device_object(address, name, opts)
            return False

        GLib.timeout_add(int(self.inquiry_delay * 1000), _inquiry)

    def end_discovery(self, sender):
        self.discovery_clients.discard(sender)
        self.discovery_filters.pop(sender, None)
        if self.discovery_clients:
            return
        for address, dev in list(self.devices.items()):
            if self.is_temporary(dev):
                self.arm_expiry(address)

    def enter_range(self, address, name, **opts):
        def _enter():
            self.in_range[address] = (name, dict(opts))
            if self.discovery_clients:
                self.schedule_inquiry()

        self.in_loop(_enter)

    def leave_range(self, address):
        self.in_loop(lambda: self.in_range.pop(address, None))

    def scan(self, seconds):
        """A discovery by another client (the GUI's bluetoothctl scan): start, wait, stop."""
        self.in_loop(lambda: (self.discovery_clients.add(":scanner"), self.schedule_inquiry()))
        time.sleep(seconds)
        self.in_loop(lambda: self.end_discovery(":scanner"))

    def restart_bus_name(self):
        """Simulate bluetoothd crash + immediate restart under a new unique bus name."""
        old_devices = [
            (d.address, d.name, dict(paired=False, bonded=False, connected=False, trusted=False, mode="confirm"))
            for d in self.devices.values()
        ]
        for dev in list(self.devices.values()):
            dev.active_pair = None
            dev.remove_from_connection()
        self.devices.clear()
        self.agents.clear()
        self.root_obj.remove_from_connection()
        self.agent_mgr_obj.remove_from_connection()
        self.adapter_obj.remove_from_connection()
        del self.bus_name
        self.bus.close()
        self._bind_bluez_objects()
        for addr, name, kw in old_devices:
            self.devices[addr] = MockDevice(self, addr, name, **kw)

    def close(self):
        if self.loop is not None:
            GLib.idle_add(self.loop.quit)
            self._thread.join(timeout=3.0)
            self.loop = None
        if self.bus is not None:
            try:
                self.bus.close()
            except Exception:
                pass
            self.bus = None
        if self.bus_proc is not None:
            self.bus_proc.terminate()
            try:
                self.bus_proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.bus_proc.kill()
                self.bus_proc.wait()
            self.bus_proc = None
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
