#!/usr/bin/python3 -B
"""Host tests for the hotspot tool. Every network, radio and firewall operation goes through FakeSystem, a
model of the machine's state (processes, chains, jumps, rules, addresses, bearers, radio, Wi-Fi), so a test can
check what is LEFT after a failure, a crash or a stop, not only which commands were called. Unprivileged.

    python3 -B tools/platform/hotspot/test_flip_hotspot.py
FLIP_HOTSPOT_MODULE=path runs the same tests against another copy (the mutation pass, mutate.py)."""
import importlib.machinery
import importlib.util
import http.server
import io
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
spec = importlib.util.spec_from_file_location("flip_hotspot", os.environ.get("FLIP_HOTSPOT_MODULE", HERE / "flip_hotspot.py"))
hs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hs)

LTE, UMTS = 13, 3


# ------------------------------------------------------------------------------------------------ fixtures
def carrier(default, rows, operator="310260", name=""):
    return {"operator": operator, "operator_name": name, "profiles": {"default": default}, "modem_apns": rows}


TMO_DEFAULT = {"apn": "fast.t-mobile.com", "type": "default,mms,supl,hipri,xcap,rcs", "protocol": "IPV6", "source": "stock"}
TMO_DUN = {"apn": "pcweb.tmobile.com", "type": "dun", "protocol": "IPV6", "source": "stock"}
ATT_DEFAULT = {"apn": "nxtgenphone", "type": "default,mms,supl,fota,hipri,xcap", "source": "stock"}
ATT_DUN = {"apn": "hotspot", "type": "dun", "protocol": "IPV4V6", "source": "stock"}
ORANGE = {"apn": "orange", "type": "default,mms,dun,supl,xcap", "source": "stock"}
VZW = {"apn": "VZWINTERNET", "type": "default,supl", "source": "stock"}

V4 = {"interface": "ccmni1", "table": 30005, "addresses": ["10.20.30.40/32", "2001:db8::1/64"], "dns": ["10.0.0.53", "2001:db8::53"]}
V6 = {"interface": "ccmni2", "table": 30006, "addresses": ["2001:db8::2/64"], "dns": ["2001:db8::53"]}
DEFAULT_V4 = {"interface": "ccmni0", "table": 30004, "addresses": ["10.9.8.7/32"], "dns": ["10.0.0.53"]}


class FakeSystem:
    """The machine as state. Faults: names of steps that fail (see run/spawn/bearer_up/radio_ap/http_status).
    spawn() stands for the native supervisor starting hostapd/dnsmasq (tools/platform/hotspot-native)."""

    def __init__(self, carrier_json, sim=1, rat=7, wifi_on=True, bearers=None, active=(), http=200, faults=(),
                 device="Gflip6_NA_OM", airplane=False):
        self.files, self.procs, self.chains, self.jumps, self.rules = {}, set(), set(), [], []
        self.carrier_json, self.modem_status, self.dev = carrier_json, {"sim": sim, "reg": 1, "rat": rat}, device
        self.wifi_on, self.reconnects, self.radio, self.addr = wifi_on, 0, "off", None
        self.bearer_results = dict(bearers or {"default": DEFAULT_V4, "dun": V4})
        self.active = {role: self.bearer_results[role] for role in active}
        self.http, self.http_calls, self.faults, self.log = http, [], set(faults), []
        self.ip_forward, self.signals, self.tether = "0", [], False
        self.airplane_on = airplane

    # files
    def path(self, name):
        return "/run/flip-hotspot/" + name if name else "/run/flip-hotspot"

    def read(self, name):
        return self.files.get(name, "")

    def write(self, name, text, secret=False):
        self.files[name] = text

    def remove(self, names):
        for name in names:
            self.files.pop(name, None)

    def read_proc(self, path):
        return self.ip_forward

    def write_proc(self, path, value):
        if "forward" in self.faults and value == "1":
            return False
        if "forward-restore" in self.faults and value != "1":
            return False
        self.ip_forward = value
        return True

    # commands
    def run(self, argv, input=None, timeout=60):
        self.log.append(tuple(argv))
        if argv == ["flip-wifi", "down"]:
            if "wifi-down" in self.faults:
                return False
            self.wifi_on, self.radio = False, "off"
            return True
        if argv == ["flip-wifi", "reconnect"]:
            self.reconnects += 1
            self.wifi_on = True
            return True
        if argv[:4] == ["ip", "-4", "addr", "replace"]:
            if "addr" in self.faults or self.radio != "ap":
                return False
            self.addr = argv[4]
            return True
        if argv[:4] == ["ip", "-4", "addr", "flush"]:
            self.addr = None
            return self.radio == "ap"
        if argv[:3] == ["ip", "link", "set"]:
            return self.radio == "ap"
        if argv[:4] == ["ip", "-4", "rule", "add"]:
            if "rule" in self.faults:
                return False
            self.rules.append(tuple(argv[4:]))
            return True
        if argv[:4] == ["ip", "-4", "rule", "del"]:
            match = [r for r in self.rules if r[:2] == tuple(argv[4:6])]
            if not match:
                return False
            self.rules.remove(match[0])
            return True
        if argv[0] == "iptables-legacy-restore":
            if "iptables" in self.faults:
                return False
            table = None
            for line in input.splitlines():
                if line.startswith("*"):
                    table = line[1:]
                elif line.startswith(":"):
                    self.chains.add((table, line[1:].split()[0]))
                elif line.startswith("-I "):
                    parts = line.split()
                    self.jumps.append((table, parts[1], tuple(parts[3:])))
            return True
        if argv[0] == "iptables-legacy":
            table, op, rest = argv[2], argv[3], argv[4:]
            if op == "-D":
                key = (table, rest[0], tuple(rest[1:]))
                if key in self.jumps:
                    self.jumps.remove(key)
                    return True
                return False
            if op == "-F":
                return (table, rest[0]) in self.chains
            if op == "-X":
                if (table, rest[0]) in self.chains and not any(j[0] == table and j[2][-1] == rest[0] for j in self.jumps):
                    self.chains.discard((table, rest[0]))
                    return True
                return False
        raise AssertionError("unexpected command %r" % (argv,))

    def spawn(self, name, argv, ready=None):
        self.log.append(("spawn", name))
        if name in self.faults:
            return False
        if name == "hostapd" and (self.radio != "ap" or not self.addr):
            return False
        self.procs.add(name)
        return True

    def stop(self, name):
        self.procs.discard(name)

    def signal(self, name, which):
        self.signals.append((name, which))

    def iface_exists(self, name):
        return name == "ap0" and self.radio == "ap"

    def modem(self):
        return self.modem_status

    def airplane(self):
        return self.airplane_on

    def carrier(self):
        return self.carrier_json

    def device(self):
        return self.dev

    def country(self, mcc):
        return {"310": "us", "208": "fr"}.get(mcc)

    def wifi_station(self):
        return {"on": self.wifi_on, "neighbours": [(1, -40)]}

    def radio_ap(self):
        self.log.append(("radio", "ap"))
        if "radio" in self.faults:
            self.radio = "station"          # powered by flip-wifi up, but ap0 never appeared
            return False
        self.radio = "ap"
        return True

    def radio_off(self):
        self.radio = "off"
        self.addr = None
        return True

    def bearer_active(self, role):
        return role in self.active

    def bearer_state(self, role):
        return self.active.get(role)

    def bearer_up(self, role, profile):
        self.log.append(("bearer", role, (profile or {}).get("apn")))
        self.unsubscribed = "no-plan-" + role in self.faults
        if "bearer-" + role in self.faults or self.unsubscribed:
            return None
        self.active[role] = self.bearer_results[role]
        return self.active[role]

    def bearer_unsubscribed(self):
        return getattr(self, "unsubscribed", False)          # subclasses (the native harness) keep their own bearer_up

    def bearer_down(self, role):
        if "bearer-down" in self.faults:                # flip-data refused the release: the context stays
            return False
        self.active.pop(role, None)
        return True

    def reclaim_steps(self):
        return "orphan" not in self.faults              # a killed supervisor's step command that will not end

    def http_status(self, iface, url, dns, timeout):
        self.http_calls.append((iface, url, timeout))
        return self.http

    def reset_control(self):
        self.log.append(("reset-control",))

    def device_state(self, key, on):
        assert key == "tether"
        self.tether = on

    def bearer_path(self, role):
        return "/run/flip-data-%s.json" % role

    # what is left
    def leftovers(self):
        left = []
        if self.procs:
            left.append(("processes", sorted(self.procs)))
        if self.chains or self.jumps:
            left.append(("firewall", sorted(self.chains), self.jumps))
        if self.rules:
            left.append(("rules", self.rules))
        if self.radio != "off" or self.addr:
            left.append(("radio", self.radio, self.addr))
        if self.ip_forward != "0":
            left.append(("ip_forward", self.ip_forward))
        if self.tether:
            left.append(("tether",))
        for name in ("journal", "plan.json", "status.json", "hostapd.conf", "servers"):
            if self.files.get(name, "{}") not in ("{}", ""):
                left.append(("file", name))
        return left


def start(machine, cfg, unwind=True):
    """The start as flip-hotspotd runs it (prepare, hostapd, services, dnsmasq, activate; the teardown step after
    any failure), in one process with the fake machine's spawn. unwind=False: the supervisor was killed."""
    ctl = hs.Controller(machine)
    try:
        plan = ctl.prepare(cfg)
        if not machine.spawn("hostapd", ["hostapd", machine.path("hostapd.conf")]):
            raise hs.Failed("access-point")
        if not machine.spawn("dnsmasq", ctl.services(plan)):
            raise hs.Failed("addresses")
        return ctl.activate(plan)
    except hs.Failed:
        if unwind:
            ctl.stop()
        raise
    except Exception:
        if unwind:
            ctl.stop()
        raise hs.Failed("internal")


def config(**changes):
    value = {"ssid": "TCL FLIP 2_a9Kx", "security": "wpa2", "password": "s3cretpw", "max_devices": 10, "auto_off": 5}
    value.update(changes)
    return value


# ------------------------------------------------------------------------------------------- configuration
class Configuration(unittest.TestCase):
    def test_default_follows_stock_shape(self):
        picks = iter("abcdQRST1234")
        value = hs.default_config(lambda alphabet: next(picks))
        self.assertEqual(value, {"ssid": "TCL FLIP 2_abcd", "security": "wpa2", "password": "QRST1234",
                                 "max_devices": 10, "auto_off": 5})
        for _ in range(50):
            real = hs.check_config(hs.default_config())
            self.assertRegex(real["ssid"], r"^TCL FLIP 2_[0-9A-Za-z]{4}$")
            self.assertRegex(real["password"], r"^[0-9A-Za-z]{8}$")

    def test_default_name_is_this_phones_public_name(self):
        """Each family names itself as its stock firmware does (ro.product.publicname, served by flip-model)."""
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".props") as props:
            props.write("ro.product.publicname=TCL FLIP 2\nro.product.publicname=TCL CLASSIC\nro.product.device=Gflip6_ATT\n")
            props.flush()
            with mock.patch.object(hs.flip_device, "PROPS", props.name), \
                 mock.patch.object(hs.flip_device.public_name, "__defaults__", (props.name,)), \
                 mock.patch.object(hs.flip_device.device, "__defaults__", (props.name,)):
                self.assertRegex(hs.default_config()["ssid"], r"^TCL CLASSIC_[0-9A-Za-z]{4}$")    # the later line wins
                self.assertEqual(hs.LinuxSystem.device(None), "Gflip6_ATT")

    def test_name_is_1_to_32_utf8_bytes_without_control_characters(self):
        self.assertEqual(hs.check_name("é" * 16), "é" * 16)              # 32 bytes
        for bad in ("", "é" * 17, "a" * 33, "tab\there", "new\nline", "x\x7f", "c1\x85"):
            with self.assertRaises(hs.Invalid, msg=repr(bad)):
                hs.check_name(bad)
        self.assertEqual(hs.check_name("שלום"), "שלום")

    def test_password_is_8_to_63_printable_ascii(self):
        for good in ("a" * 8, "a" * 63, "with space ~!"):
            self.assertEqual(hs.check_password(good), good)
        for bad in ("a" * 7, "a" * 64, "pässwort1", "tab\tpassword", ""):
            with self.assertRaises(hs.Invalid, msg=repr(bad)):
                hs.check_password(bad)

    def test_settings_accept_only_stock_choices(self):
        base = config()
        self.assertEqual(hs.apply_setting(base, "auto-off", "0")["auto_off"], 0)
        self.assertEqual(hs.apply_setting(base, "max-devices", "1")["max_devices"], 1)
        self.assertEqual(hs.apply_setting(base, "security", "open")["security"], "open")
        for key, value in (("auto-off", "15"), ("auto-off", "-5"), ("auto-off", ""), ("max-devices", "11"),
                           ("max-devices", "0"), ("security", "wpa3"), ("colour", "red"), ("password", "short")):
            with self.assertRaises(hs.Invalid, msg=(key, value)):
                hs.apply_setting(base, key, value)
        self.assertEqual(base, config())                                   # never changed in place

    def test_open_network_keeps_a_valid_password_or_none(self):
        hs.check_config(config(security="open", password=""))
        hs.check_config(config(security="open", password="kept-for-later"))
        for bad in (config(security="open", password="short"), config(security="wpa2", password=""),
                    config(max_devices=True), config(auto_off=5.0), dict(config(), extra=1)):
            with self.assertRaises(hs.Invalid):
                hs.check_config(bad)


# ------------------------------------------------------------------------------------------- carrier rules
class CarrierRules(unittest.TestCase):
    def test_apn_types_follow_stock_bitmask(self):
        self.assertEqual(hs.apn_types({"type": ""}), 0xff)
        self.assertEqual(hs.apn_types({}), 0xff)
        self.assertTrue(hs.apn_types({"type": "*"}) & hs.DUN)
        self.assertTrue(hs.apn_types({"type": "default, DUN "}) & hs.DUN)
        self.assertFalse(hs.apn_types({"type": "default,mms,supl,hipri"}) & hs.DUN)

    def test_network_type_support_reads_both_bitmask_forms(self):
        self.assertTrue(hs.supports_network({"network_type_bitmask": str(1 << 12), "source": "stock"}, LTE))
        self.assertFalse(hs.supports_network({"network_type_bitmask": str(1 << 12), "source": "stock"}, UMTS))
        self.assertTrue(hs.supports_network({"network_type_bitmask": "13"}, LTE))          # AOSP list form
        self.assertFalse(hs.supports_network({"network_type_bitmask": "13"}, UMTS))
        self.assertTrue(hs.supports_network({"network_type_bitmask": "3|13"}, UMTS))
        self.assertTrue(hs.supports_network({"bearer_bitmask": "14"}, LTE))                  # RIL tech 14 = LTE
        self.assertFalse(hs.supports_network({"bearer_bitmask": "14"}, UMTS))
        self.assertTrue(hs.supports_network({"bearer_bitmask": str(1 << 13), "source": "stock"}, LTE))
        self.assertTrue(hs.supports_network({}, UMTS))
        self.assertTrue(hs.supports_network({"network_type_bitmask": "13"}, None))

    def test_plans_for_the_four_kinds_of_carrier(self):
        tmo = hs.upstream_plan(carrier(TMO_DEFAULT, [TMO_DEFAULT, TMO_DUN]), LTE)
        self.assertEqual((tmo["role"], tmo["dun_required"], tmo["profile"]["apn"]), ("dun", True, "pcweb.tmobile.com"))
        orange = hs.upstream_plan(carrier(ORANGE, [ORANGE], "20801"), LTE)
        self.assertEqual((orange["role"], orange["dun_required"]), ("default", True))
        vzw = hs.upstream_plan(carrier(VZW, [VZW], "311480"), LTE)
        self.assertEqual((vzw["role"], vzw["dun_required"]), ("default", False))
        same = dict(TMO_DUN, apn="FAST.t-mobile.com")
        self.assertEqual(hs.upstream_plan(carrier(TMO_DEFAULT, [TMO_DEFAULT, same]), LTE)["role"], "default")

    def test_disabled_wrong_network_and_mvno_rows(self):
        disabled = dict(TMO_DUN, carrier_enabled="false")
        self.assertFalse(hs.upstream_plan(carrier(TMO_DEFAULT, [TMO_DEFAULT, disabled]), LTE)["dun_required"])
        only_3g = dict(TMO_DUN, network_type_bitmask=str(1 << 2))
        self.assertFalse(hs.upstream_plan(carrier(TMO_DEFAULT, [TMO_DEFAULT, only_3g]), LTE)["dun_required"])
        self.assertEqual(hs.upstream_plan(carrier(TMO_DEFAULT, [TMO_DEFAULT, only_3g]), UMTS)["role"], "dun")
        mvno = dict(VZW, apn="mvno.internet", mvno_type="gid", mvno_match_data="BA01")
        plan = hs.upstream_plan(carrier(mvno, [TMO_DUN, mvno]), LTE)       # the MNO's DUN row is not the MVNO's
        self.assertEqual((plan["role"], plan["dun_required"]), ("default", False))
        nameless = dict(TMO_DUN, apn="")
        self.assertEqual(hs.upstream_plan(carrier(TMO_DEFAULT, [TMO_DEFAULT, nameless]), LTE)["role"], "default")

    def test_every_network_in_the_shipped_database(self):
        """flip-carrier's own selection for a synthetic SIM of every operator, every network type; known carriers
        pinned. Prints the decision counts DESIGN.md quotes."""
        loader = importlib.machinery.SourceFileLoader("flip_carrier", str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-carrier"))
        fc = importlib.util.module_from_spec(importlib.util.spec_from_loader("flip_carrier", loader))
        loader.exec_module(fc)
        database = json.loads((ROOT / "build/rootfs-overlay/usr/share/flip/carriers.json").read_text())
        overrides = json.loads((ROOT / "build/rootfs-overlay/usr/share/flip/carrier-overrides.json").read_text())
        operators = sorted({a["mcc"] + a["mnc"] for a in database["apns"] if a.get("mcc") and a.get("mnc")})
        counts, pinned = {}, {}
        for operator in operators:
            sim = {"imsi": (operator + "0" * 15)[:15], "mnc_digits": len(operator) - 3, "spn": "", "gid1": "", "gid2": "", "iccid": ""}
            try:
                selected = fc.select(sim, database, overrides)
            except (RuntimeError, ValueError):
                counts["no selection"] = counts.get("no selection", 0) + 1
                continue
            for network in (LTE, UMTS, None):
                plan = hs.upstream_plan(selected, network)
                self.assertIn(plan["role"], ("default", "dun"))
                if plan["role"] == "dun":
                    self.assertTrue(hs.apn_types(plan["profile"]) & hs.DUN, operator)
                    self.assertTrue(plan["profile"]["apn"], operator)
                    self.assertTrue(hs.supports_network(plan["profile"], network), operator)
                    self.assertNotEqual(plan["profile"]["apn"].casefold(), selected["profiles"]["default"]["apn"].casefold())
                if network == LTE:
                    key = plan["role"] + (" (DUN-capable default)" if plan["role"] == "default" and plan["dun_required"] else "")
                    counts[key] = counts.get(key, 0) + 1
                    pinned[operator] = (plan["role"], plan["profile"].get("apn"))
        self.assertEqual(pinned["310260"], ("dun", "pcweb.tmobile.com"))
        self.assertEqual(pinned["310410"], ("dun", "hotspot"))
        self.assertEqual(pinned["311480"][0], "default")
        self.assertEqual(pinned["50501"], ("dun", "telstra.internet"))
        self.assertEqual(pinned["302720"], ("dun", "ltedata.apn"))
        self.assertEqual(pinned["20801"][0], "default")
        print("\n  operators %d: %s" % (len(operators), ", ".join("%s %d" % kv for kv in sorted(counts.items()))))

    def test_entitlement_rule(self):
        self.assertEqual(hs.entitlement_url("Gflip6_NA_OM", "310410", ""), hs.ENTITLEMENT_URL)
        self.assertEqual(hs.entitlement_url("Gflip6_NA_OM", "310150", ""), hs.ENTITLEMENT_URL)     # Cricket
        self.assertEqual(hs.entitlement_url("Gflip6_NA_OM", "313790", "AT&T"), hs.ENTITLEMENT_URL_LLA)
        self.assertEqual(hs.entitlement_url("Gflip6_NA_OM", "312999", "cricket"), hs.ENTITLEMENT_URL)
        self.assertIsNone(hs.entitlement_url("Gflip6_NA_OM", "311480", "Verizon"))
        self.assertIsNone(hs.entitlement_url("Gflip6_NA_OM", "310260", "T-Mobile"))
        self.assertIsNone(hs.entitlement_url("Gflip6_VZW", "310410", ""))
        self.assertEqual(hs.entitlement_url("Gflip6_ATT", "311480", ""), hs.ENTITLEMENT_URL)
        self.assertEqual([hs.entitlement_result(s) for s in (200, 403, 500, None)],
                         [None, "entitlement", "entitlement", "entitlement-unavailable"])


# ------------------------------------------------------------------------------------------ generated input
class Generated(unittest.TestCase):
    def test_channel(self):
        self.assertEqual(hs.choose_channel([]), 1)
        self.assertEqual(hs.choose_channel([(1, -40)]), 6)
        self.assertEqual(hs.choose_channel([(1, -40), (6, -45)]), 11)
        self.assertEqual(hs.choose_channel([(1, -90), (6, -40), (11, -40)]), 1)
        self.assertEqual(hs.choose_channel([(3, -40)]), 11)               # 3 overlaps 1 and 6
        self.assertEqual(hs.choose_channel([(1, -40)], station_channel=4), 4)

    def test_subnet_avoids_the_upstream(self):
        self.assertEqual(hs.choose_subnet(["10.1.2.3/32", "2001:db8::1/64"]), "192.168.43")
        self.assertEqual(hs.choose_subnet(["192.168.43.7/32"]), "192.168.44")
        self.assertEqual(hs.choose_subnet(["192.168.0.0/16"][:0] + ["192.168.43.1/24", "192.168.44.1/24"]), "192.168.45")
        with self.assertRaises(RuntimeError):
            hs.choose_subnet(["192.168.0.1/16"])

    def test_hostapd_conf(self):
        text = hs.hostapd_conf(config(ssid="Café", max_devices=3), "ap0", "/run/x", 6, "us")
        lines = text.splitlines()
        self.assertIn("ssid2=" + "Café".encode().hex(), lines)
        for expected in ("interface=ap0", "driver=nl80211", "hw_mode=g", "channel=6", "max_num_sta=3", "wpa=2",
                         "rsn_pairwise=CCMP", "wpa_key_mgmt=WPA-PSK", "wpa_passphrase=s3cretpw", "country_code=US",
                         "ignore_broadcast_ssid=0"):
            self.assertIn(expected, lines)
        self.assertFalse([l for l in lines if l.startswith("ssid=")])
        open_text = hs.hostapd_conf(config(security="open", password=""), "ap0", "/run/x", 1)
        self.assertFalse([l for l in open_text.splitlines() if l.startswith(("wpa", "rsn", "country"))])
        for bad in ("USA", "u1", "../"):
            with self.assertRaises(hs.Invalid):
                hs.hostapd_conf(config(), "ap0", "/run/x", 1, bad)
        with self.assertRaises(hs.Invalid):
            hs.hostapd_conf(config(password="x\nwpa=0"), "ap0", "/run/x", 1)

    def test_dnsmasq_and_servers(self):
        argv = hs.dnsmasq_argv("ap0", "192.168.44", 4, "/run/h")
        for expected in ("--interface=ap0", "--listen-address=192.168.44.1", "--dhcp-range=192.168.44.10,192.168.44.254,1h",
                         "--dhcp-lease-max=4", "--servers-file=/run/h/servers", "--no-resolv", "--keep-in-foreground",
                         "--dhcp-option-force=43,ANDROID_METERED"):
            self.assertIn(expected, argv)
        self.assertEqual(hs.servers_file(["10.0.0.53", "0.0.0.0", "2001:db8::53", "127.0.0.1"], "ccmni1"),
                         "server=10.0.0.53@ccmni1\nserver=2001:db8::53@ccmni1\n")
        self.assertEqual(hs.servers_file([], "ccmni1"), "")

    def test_firewall_teardown_undoes_exactly_what_restore_makes(self):
        text = hs.firewall_restore("ap0", "ccmni1", "192.168.43")
        table, made_chains, made_jumps = None, set(), []
        for line in text.splitlines():
            if line.startswith("*"):
                table = line[1:]
            elif line.startswith(":"):
                made_chains.add((table, line[1:].split()[0]))
            elif line.startswith("-I "):
                parts = line.split()
                made_jumps.append((table, parts[1], parts[3:]))
        self.assertEqual(text.count("COMMIT"), 3)
        self.assertIn("-A flip_hs_nat -s 192.168.43.0/24 -o ccmni1 -j MASQUERADE", text)
        self.assertIn("-A flip_hs_fwd -i ccmni1 -o ap0 -m state --state ESTABLISHED,RELATED -j ACCEPT", text)
        self.assertIn("-I INPUT 1 -i ap0 -j flip_hs_in", text)
        jumps, rest = hs.firewall_teardown("ap0")
        removed_jumps = [(j[2], j[4], j[5:]) for j in jumps]
        self.assertEqual(sorted(map(str, removed_jumps)), sorted(map(str, made_jumps)))
        flushed = {(a[2], a[4]) for a in rest if a[3] == "-F"}
        deleted = {(a[2], a[4]) for a in rest if a[3] == "-X"}
        self.assertEqual(flushed, made_chains)
        self.assertEqual(deleted, made_chains)
        self.assertLess(max(i for i, a in enumerate(rest) if a[3] == "-F"), min(i for i, a in enumerate(rest) if a[3] == "-X"))

    def test_interface_names_cannot_inject_rules(self):
        for bad in ("ap0 -j ACCEPT", "", "a" * 16, "ccmni1\n-A"):
            with self.assertRaises(hs.Invalid):
                hs.firewall_restore(bad, "ccmni1", "192.168.43")
            with self.assertRaises(hs.Invalid):
                hs.firewall_restore("ap0", bad, "192.168.43")


class Events(unittest.TestCase):
    def test_devices_join_stations_and_leases(self):
        leases = ("1700000000 02:aa:bb:cc:dd:ee 192.168.43.12 laptop 01:02\n"
                  "1700000000 02:11:22:33:44:55 192.168.43.13 * *\n"
                  "1700000000 02:99:99:99:99:99 192.168.43.14 bad\x1bname *\n" "garbage line\n")
        rows = hs.devices({"02:aa:bb:cc:dd:ee", "02:11:22:33:44:55", "02:99:99:99:99:99", "02:00:00:00:00:01"}, leases)
        self.assertEqual(rows, [("02:00:00:00:00:01", "", ""), ("02:11:22:33:44:55", "192.168.43.13", ""),
                                ("02:99:99:99:99:99", "192.168.43.14", "badname"),
                                ("02:aa:bb:cc:dd:ee", "192.168.43.12", "laptop")])

    def test_status_lines(self):
        text = hs.status_lines("on", config(), None, ["02:aa:bb:cc:dd:ee"], "1 02:aa:bb:cc:dd:ee 192.168.43.12 laptop *\n")
        self.assertEqual(text.splitlines(), ["state\ton", "reason\t-", "ssid\tTCL FLIP 2_a9Kx", "security\twpa2",
                                             "password\ts3cretpw", "max_devices\t10", "auto_off\t5", "devices\t1",
                                             "device\t02:aa:bb:cc:dd:ee\t192.168.43.12\tlaptop"])
        self.assertIn("devices\t0", hs.status_lines("off", config(), "idle", ["02:aa:bb:cc:dd:ee"], ""))


# ------------------------------------------------------------------------------------------ start and stop
TMO = carrier(TMO_DEFAULT, [TMO_DEFAULT, TMO_DUN])
ATT = carrier(ATT_DEFAULT, [ATT_DEFAULT, ATT_DUN], "310410", "AT&T")
VERIZON = carrier(VZW, [VZW], "311480", "Verizon")


class StartStop(unittest.TestCase):
    def test_tmobile_like_start_order_and_state(self):
        machine = FakeSystem(TMO)
        status = start(machine, config())
        self.assertEqual((status["state"], status["role"], status["upstream"], status["subnet"]), ("on", "dun", "ccmni1", "192.168.43"))
        order = [entry for entry in machine.log if entry[0] in ("bearer", "radio", "spawn") or entry[:2] == ("flip-wifi", "down")]
        self.assertEqual(order, [("bearer", "dun", "pcweb.tmobile.com"), ("flip-wifi", "down"), ("radio", "ap"),
                                 ("spawn", "hostapd"), ("spawn", "dnsmasq")])
        self.assertEqual(machine.procs, {"hostapd", "dnsmasq"})
        self.assertEqual(machine.rules, [("pref", "19990", "iif", "ap0", "lookup", "30005")])
        self.assertEqual(machine.ip_forward, "1")
        self.assertIn(("nat", "POSTROUTING", ("-j", "flip_hs_nat")), machine.jumps)
        self.assertIn("wpa_passphrase=s3cretpw", machine.files["hostapd.conf"])
        self.assertIn("channel=6\n", machine.files["hostapd.conf"])                 # neighbour on 1
        self.assertIn("country_code=US\n", machine.files["hostapd.conf"])
        self.assertEqual(machine.files["servers"], "server=10.0.0.53@ccmni1\nserver=2001:db8::53@ccmni1\n")
        self.assertEqual(machine.http_calls, [])
        self.assertNotIn("default", machine.active)
        hs.Controller(machine).stop()
        self.assertEqual(machine.leftovers(), [])
        self.assertTrue(machine.wifi_on)
        self.assertEqual(machine.reconnects, 1)
        self.assertNotIn("dun", machine.active)

    def test_wifi_that_was_off_stays_off(self):
        machine = FakeSystem(VERIZON, wifi_on=False)
        start(machine, config())
        self.assertNotIn(("flip-wifi", "down"), machine.log)
        hs.Controller(machine).stop()
        self.assertEqual((machine.reconnects, machine.wifi_on, machine.leftovers()), (0, False, []))

    def test_an_already_active_default_context_is_kept(self):
        machine = FakeSystem(VERIZON, active=("default",))
        start(machine, config())
        hs.Controller(machine).stop()
        self.assertIn("default", machine.active)                                 # MMS was using it
        self.assertEqual(machine.leftovers(), [])

    def test_att_entitlement_goes_over_the_default_context(self):
        machine = FakeSystem(ATT)
        status = start(machine, config())
        self.assertEqual(machine.http_calls, [("ccmni0", hs.ENTITLEMENT_URL, 15)])
        self.assertEqual((status["role"], status["entitlement"]), ("dun", hs.ENTITLEMENT_URL))
        self.assertLess(machine.log.index(("bearer", "default", None)), machine.log.index(("bearer", "dun", "hotspot")))
        hs.Controller(machine).stop()
        self.assertEqual((machine.leftovers(), sorted(machine.active)), ([], []))

    def test_entitlement_refusal_and_no_answer(self):
        for answer, reason in ((403, "entitlement"), (None, "entitlement-unavailable")):
            machine = FakeSystem(ATT, http=answer)
            with self.assertRaises(hs.Failed) as caught:
                start(machine, config())
            self.assertEqual(caught.exception.reason, reason)
            self.assertEqual((machine.leftovers(), sorted(machine.active), machine.wifi_on, machine.reconnects), ([], [], True, 0))
            self.assertNotIn(("flip-wifi", "down"), machine.log)                 # Wi-Fi never touched

    def test_refusals_before_any_change(self):
        cases = ((FakeSystem(TMO, airplane=True), "airplane"), (FakeSystem(TMO, sim=0), "no-sim"), (FakeSystem(carrier(VZW, [VZW], operator="")), "no-sim"),
                 (FakeSystem(TMO, faults={"bearer-dun"}), "no-data"),
                 (FakeSystem(TMO, faults={"no-plan-dun"}), "no-plan"),            # ESM #33: the line has no data
                 (FakeSystem(TMO, bearers={"default": DEFAULT_V4, "dun": V6}), "ipv6-only"))
        for machine, reason in cases:
            with self.assertRaises(hs.Failed) as caught:
                start(machine, config())
            self.assertEqual(caught.exception.reason, reason)
            self.assertEqual(machine.leftovers(), [])
            self.assertEqual(machine.active, {})
            self.assertTrue(machine.wifi_on)
            if reason in ("airplane", "no-sim"):                                   # refused before any request
                self.assertFalse([e for e in machine.log if e[0] in ("flip-wifi", "bearer", "radio")], reason)

    def test_every_failure_point_unwinds_completely(self):
        points = {"wifi-down": "radio", "radio": "radio", "addr": "addresses", "hostapd": "access-point",
                  "dnsmasq": "addresses", "iptables": "addresses", "rule": "addresses", "forward": "addresses"}
        for fault, reason in points.items():
            machine = FakeSystem(TMO, faults={fault})
            with self.assertRaises(hs.Failed, msg=fault) as caught:
                start(machine, config())
            self.assertEqual(caught.exception.reason, reason, fault)
            self.assertEqual(machine.leftovers(), [], fault)
            self.assertNotIn("dun", machine.active, fault)
            self.assertTrue(machine.wifi_on, fault)                                 # station Wi-Fi given back

    def test_unexpected_error_is_internal_and_cleaned(self):
        machine = FakeSystem(TMO)
        with mock.patch.object(machine, "wifi_station", side_effect=KeyError("boom")):
            with self.assertRaises(hs.Failed) as caught:
                start(machine, config())
        self.assertEqual((caught.exception.reason, machine.leftovers()), ("internal", []))

    def test_crash_then_recover_from_the_journal(self):
        machine = FakeSystem(TMO)
        start(machine, config(), unwind=False)          # the supervisor is SIGKILLed: no unwinding happens
        self.assertTrue(machine.leftovers())
        hs.Controller(machine).recover()
        self.assertEqual(machine.leftovers(), [])
        self.assertEqual((machine.reconnects, "dun" in machine.active), (1, False))
        hs.Controller(machine).recover()                # twice is harmless
        self.assertEqual((machine.leftovers(), machine.reconnects), ([], 1))

    def test_recover_without_a_journal_still_removes_everything_generic(self):
        machine = FakeSystem(TMO)
        start(machine, config(), unwind=False)
        machine.files["journal"] = "not json"
        hs.Controller(machine).recover()
        left = machine.leftovers()
        self.assertEqual([item for item in left if item[0] != "ip_forward"], [])    # processes, rules, radio gone
        self.assertIn("dun", machine.active)            # without the journal it cannot know the context was ours

    def test_duplicated_jumps_from_older_crashes_are_all_removed(self):
        machine = FakeSystem(TMO)
        restore = hs.firewall_restore("ap0", "ccmni1", "192.168.43")
        for _ in range(3):
            machine.run(["iptables-legacy-restore", "--noflush"], restore)
        hs.Controller(machine).recover()
        self.assertEqual((machine.chains, machine.jumps), (set(), []))

    def test_a_refused_release_stays_owned_until_a_retry_gives_it_back(self):
        machine = FakeSystem(TMO)
        start(machine, config(), unwind=False)
        machine.faults.add("bearer-down")
        self.assertFalse(hs.Controller(machine).recover())
        self.assertIn("dun", machine.active)
        self.assertEqual(json.loads(machine.files["journal"]), {"bearer_dun": "ours"})     # only what is still owned
        self.assertEqual(machine.leftovers(), [("file", "journal")])                       # the rest is undone
        self.assertNotIn("hostapd.conf", machine.files)                                     # the password too
        machine.faults.discard("bearer-down")
        self.assertTrue(hs.Controller(machine).recover())
        self.assertEqual((machine.leftovers(), "dun" in machine.active, machine.reconnects), ([], False, 1))

    def test_a_failed_ip_forward_restore_keeps_the_value_to_restore(self):
        machine = FakeSystem(TMO)
        start(machine, config(), unwind=False)
        machine.faults.add("forward-restore")
        self.assertFalse(hs.Controller(machine).recover())
        self.assertEqual((machine.ip_forward, json.loads(machine.files["journal"])), ("1", {"ip_forward": "0"}))
        machine.faults.discard("forward-restore")
        self.assertTrue(hs.Controller(machine).recover())
        self.assertEqual(machine.leftovers(), [])

    def test_a_start_never_replaces_what_an_earlier_run_still_owns(self):
        machine = FakeSystem(TMO)
        start(machine, config(), unwind=False)
        machine.faults.add("bearer-down")
        with self.assertRaises(hs.Failed) as caught:
            start(machine, config())
        self.assertEqual((caught.exception.reason, json.loads(machine.files["journal"])), ("busy", {"bearer_dun": "ours"}))
        self.assertEqual(machine.log.count(("bearer", "dun", "pcweb.tmobile.com")), 1)       # nothing new was made
        machine.faults.discard("bearer-down")
        start(machine, config())
        hs.Controller(machine).stop()
        self.assertEqual((machine.leftovers(), "dun" in machine.active), ([], False))

    def test_a_step_command_that_will_not_end_keeps_the_whole_journal(self):
        machine = FakeSystem(TMO)
        start(machine, config(), unwind=False)
        machine.faults.add("orphan")
        journal = json.loads(machine.files["journal"])
        self.assertFalse(hs.Controller(machine).recover())
        journal.pop("wifi_was_on")                                   # Wi-Fi is given back once, never again
        self.assertEqual(json.loads(machine.files["journal"]), journal)
        machine.faults.discard("orphan")
        self.assertTrue(hs.Controller(machine).recover())
        self.assertEqual((machine.leftovers(), "dun" in machine.active, machine.reconnects), ([], False, 1))

    def test_start_while_leftovers_exist_starts_clean(self):
        machine = FakeSystem(TMO)
        start(machine, config(), unwind=False)
        start(machine, config())
        self.assertEqual(len(machine.rules), 1)
        self.assertEqual(len([j for j in machine.jumps if j[1] == "FORWARD" and j[0] == "filter"]), 1)


# ------------------------------------------------------------------- steps while it is on (flip-hotspotd runs them)
class WhileOn(unittest.TestCase):
    """The event handling itself (stations, deadlines, signals, children) is native and proven by
    tools/platform/hotspot-native/test_hotspotd.py; these are the one-shot steps it runs."""

    def setUp(self):
        self.machine = FakeSystem(TMO)
        self.ctl = hs.Controller(self.machine)
        self.status = start(self.machine, config())
        self.plan = json.loads(self.machine.files["plan.json"])

    def test_start_publishes_tethering_and_teardown_clears_it(self):
        self.assertTrue(self.machine.tether)
        self.assertIn(("reset-control",), self.machine.log)
        self.ctl.stop()
        self.assertEqual(self.machine.leftovers(), [])

    def test_upstream_changes(self):
        moved = {"interface": "ccmni3", "table": 30008, "addresses": ["10.1.1.1/32"], "dns": ["10.1.1.53"]}
        self.assertEqual(self.ctl.reroute(self.plan, moved), ("ccmni3", True))
        self.assertEqual(self.machine.rules, [("pref", "19990", "iif", "ap0", "lookup", "30008")])
        self.assertIn(("nat", "POSTROUTING", ("-j", "flip_hs_nat")), self.machine.jumps)
        self.assertEqual(len(self.machine.jumps), 4)
        self.assertEqual(self.machine.files["servers"], "server=10.1.1.53@ccmni3\n")
        self.assertEqual(json.loads(self.machine.files["plan.json"])["upstream"], moved)
        before = len(self.machine.log)
        plan = json.loads(self.machine.files["plan.json"])
        self.assertEqual(self.ctl.reroute(plan, dict(moved)), ("ccmni3", False))      # the same: nothing touched
        self.assertEqual(self.machine.log[before:], [])
        self.assertEqual(self.ctl.reroute(plan, None), ("", True))                   # lost: the access point stays
        self.assertEqual((self.machine.jumps, self.machine.rules), ([], []))
        self.assertEqual(json.loads(self.machine.files["status.json"])["upstream"], "")
        self.assertEqual(self.ctl.reroute(plan, V6), ("", True))                     # no IPv4: no forwarding
        self.assertEqual((self.machine.jumps, self.machine.rules), ([], []))

    def test_teardown_after_an_upstream_change_gives_ip_forward_back(self):
        moved = {"interface": "ccmni3", "table": 30008, "addresses": ["10.1.1.1/32"], "dns": ["10.1.1.53"]}
        self.ctl.reroute(self.plan, moved)
        self.ctl.stop()
        self.assertEqual(self.machine.leftovers(), [])                               # ip_forward "0" again

    def test_a_failed_reroute_leaves_no_forwarding(self):
        moved = {"interface": "ccmni3", "table": 30008, "addresses": ["10.1.1.1/32"], "dns": ["10.1.1.53"]}
        self.machine.faults.add("rule")
        with self.assertRaises(hs.Failed):
            self.ctl.reroute(self.plan, moved)
        self.assertEqual((self.machine.chains, self.machine.jumps, self.machine.rules), (set(), [], []))

    def test_entitlement_recheck(self):
        machine = FakeSystem(ATT)
        ctl = hs.Controller(machine)
        start(machine, config())
        self.assertIsNone(ctl.recheck())
        self.assertEqual(machine.http_calls[-1], ("ccmni0", hs.ENTITLEMENT_URL, 15))
        machine.http = 403
        self.assertEqual(ctl.recheck(), "entitlement")
        machine.http = None
        self.assertEqual(ctl.recheck(), "entitlement-unavailable")
        machine.http = 200
        machine.active.pop("default")
        self.assertEqual(ctl.recheck(), "entitlement-unavailable")

    def test_the_supervisor_deadlines(self):
        self.assertEqual(hs.deadlines(config(), self.plan),
                         [("auto_off_ms", 300000), ("recheck_ms", 0), ("no_upstream_ms", 300000)])
        self.assertEqual(hs.deadlines(config(auto_off=0), dict(self.plan, entitlement=hs.ENTITLEMENT_URL)),
                         [("auto_off_ms", 0), ("recheck_ms", 86400000), ("no_upstream_ms", 300000)])

    def test_settings_change_keeps_channel_and_country(self):
        self.ctl.reconfigure(config(ssid="New name", security="open", password=""))
        conf = self.machine.files["hostapd.conf"]
        self.assertIn("ssid2=" + "New name".encode().hex() + "\n", conf)
        self.assertIn("channel=6\n", conf)
        self.assertIn("country_code=US\n", conf)
        self.assertNotIn("wpa_passphrase", conf)
        with self.assertRaises(hs.Invalid):
            self.ctl.reconfigure(config(auto_off=7))
        self.machine.files.pop("hostapd.conf")
        with self.assertRaises(hs.Failed):
            self.ctl.reconfigure(config())


# ------------------------------------------------------------------------------------------- DNS and HTTP
class Network(unittest.TestCase):
    def answer(self, ident, rcode=0, address=b"\x0a\x01\x02\x03"):
        question = hs.dns_query("entitlement.mobile.att.net", ident)[12:]
        header = struct.pack(">HHHHHH", ident, 0x8180 | rcode, 1, 2, 0, 0)
        cname = b"\xc0\x0c" + struct.pack(">HHIH", 5, 1, 60, 2) + b"\xc0\x0c"
        record = b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 60, 4) + address
        return header + question + cname + record

    def test_dns_codec(self):
        query = hs.dns_query("entitlement.mobile.att.net", 0x1234)
        self.assertEqual(query[:12], struct.pack(">HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0))
        self.assertIn(b"\x0bentitlement\x06mobile\x03att\x03net\x00", query)
        self.assertEqual(hs.dns_answers(self.answer(0x1234), 0x1234), ["10.1.2.3"])
        self.assertEqual(hs.dns_answers(self.answer(0x1234), 0x4321), [])
        self.assertEqual(hs.dns_answers(self.answer(0x1234, rcode=3), 0x1234), [])
        self.assertEqual(hs.dns_answers(self.answer(0x1234)[:-3], 0x1234), [])
        self.assertEqual(hs.dns_answers(query, 0x1234), [])                  # a question is not an answer

    def test_http_status_against_a_local_server(self):
        codes = iter((200, 403))

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(next(codes))
                self.end_headers()

            def log_message(self, *args):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            port = server.server_address[1]
            self.assertEqual(hs.http_get_status(None, "http://127.0.0.1/mhs1", [], 3, port=port), 200)
            self.assertEqual(hs.http_get_status(None, "http://127.0.0.1/mhs1", [], 3, port=port), 403)
        finally:
            server.shutdown()
            server.server_close()
        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            closed = unused.getsockname()[1]
        self.assertIsNone(hs.http_get_status(None, "http://127.0.0.1/mhs1", [], 2, port=closed))
        self.assertIsNone(hs.http_get_status(None, "https://127.0.0.1/", [], 2))
        self.assertIsNone(hs.http_get_status(None, "http://unresolvable.example/", [], 1))
        self.assertEqual([hs.http_status_line(x) for x in (b"HTTP/1.1 200 OK\r\n", b"HTTP/1.0 403 Forbidden", b"junk")],
                         [200, 403, None])


# -------------------------------------------------------------------------------------- CLI on real files
@unittest.skipUnless(shutil.which("cc"), "C compiler required for the shared atomic writer")
class CommandLine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="hotspot-cli-")
        cls.lib = Path(cls.tmp.name) / "atomic.so"
        subprocess.run(["cc", "-shared", "-fPIC", "-O2", str(ROOT / "tools/platform/atomic-file/flip_atomic.c"), "-o", str(cls.lib)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(prefix="hotspot-cli-run-")
        self.addCleanup(self.dir.cleanup)
        environment = mock.patch.dict(os.environ, FLIP_ATOMIC_LIBRARY=str(self.lib))
        environment.start()
        self.addCleanup(environment.stop)
        sys.modules.pop("flip_atomic", None)
        self.system = hs.LinuxSystem(run=Path(self.dir.name) / "run", etc=Path(self.dir.name) / "etc")
        (Path(self.dir.name) / "etc").mkdir()

    def call(self, *argv, stdin=""):
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", io.StringIO()):
            code = hs.main(list(argv), self.system, io.StringIO(stdin))
        return code, out.getvalue()

    def test_first_status_creates_the_default_privately(self):
        code, out = self.call("status")
        fields = dict(line.split("\t", 1) for line in out.splitlines())
        self.assertEqual((code, fields["state"], fields["devices"], fields["security"], fields["auto_off"]), (0, "off", "0", "wpa2", "5"))
        saved = Path(self.dir.name) / "etc/hotspot.json"
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(saved.read_text())["password"], fields["password"])
        self.assertEqual(self.call("status")[1], out)                     # stable, not regenerated

    def test_set_reads_secrets_from_stdin_and_refuses_bad_values(self):
        self.call("status")
        saved = Path(self.dir.name) / "etc/hotspot.json"
        self.assertEqual(self.call("set", "password", stdin="new password 1\n"), (0, ""))
        self.assertEqual(json.loads(saved.read_text())["password"], "new password 1")
        before = saved.read_bytes()
        self.assertEqual(self.call("set", "password", stdin="short\n"), (1, "invalid\n"))
        self.assertEqual(self.call("set", "auto-off", "7"), (1, "invalid\n"))
        self.assertEqual(saved.read_bytes(), before)
        self.assertEqual(self.call("set", "name", stdin="Kitchen\n")[0], 0)
        self.assertEqual(self.call("set", "auto-off", "0")[0], 0)
        self.assertEqual({k: json.loads(saved.read_text())[k] for k in ("ssid", "auto_off")}, {"ssid": "Kitchen", "auto_off": 0})
        self.assertEqual(self.call("set", "password", "on-the-command-line")[0], 2)
        self.assertEqual(self.call("set", "security")[0], 2)
        self.assertEqual(self.call("bogus")[0], 2)
        self.assertEqual(self.call()[0], 2)

    def test_stage_steps_are_refused_without_the_supervisor(self):
        self.call("status")
        before = sorted(os.listdir(self.system.run_dir))
        for step in ("prepare", "teardown", "upstream", "bogus"):
            self.assertEqual(self.call("stage", step), (1, "refused\n"), step)
        self.assertEqual(sorted(os.listdir(self.system.run_dir)), before)

    def test_airplane_mode_is_read_from_the_saved_choice(self):
        flight = Path(self.dir.name) / "etc/flight_mode"
        self.assertFalse(self.system.airplane())                          # never set: off
        for text, on in (("1\n", True), ("0\n", False), ("", False), ("1", True)):
            flight.write_text(text)
            self.assertEqual(self.system.airplane(), on, text)

    def test_the_tethering_context_gets_the_chosen_apn_on_stdin(self):
        calls = []
        def run(argv, input=None, **unused):
            calls.append((argv, input))
            return subprocess.CompletedProcess(argv, 0, json.dumps(V4), "")
        with mock.patch.object(subprocess, "run", side_effect=run):
            self.assertEqual(self.system.bearer_up("dun", TMO_DUN), V4)
            self.assertEqual(self.system.bearer_up("default", None), V4)
        self.assertEqual(calls[0][0], ["flip-data", "up", "dun", "--stdin"])
        self.assertEqual(json.loads(calls[0][1]), TMO_DUN)
        self.assertEqual(calls[1], (["flip-data", "up", "default"], None))   # its own profile: nothing on stdin

    def test_recover_and_stop_say_busy_while_something_is_still_owned(self):
        self.call("status")
        self.system.write("journal", '{"bearer_dun": "ours"}')
        with mock.patch.object(hs.Controller, "recover", return_value=False):
            for command in ("recover", "stop"):
                self.assertEqual(self.call(command), (1, "busy\n"), command)

    def test_reclaim_ends_only_a_recorded_step_group_of_the_recorded_session(self):
        session = os.getsid(0)
        step = subprocess.Popen(["sleep", "3600"], preexec_fn=os.setpgrp)
        member = subprocess.Popen(["sleep", "3600"], preexec_fn=lambda: os.setpgid(0, step.pid))
        stranger = subprocess.Popen(["sleep", "3600"], preexec_fn=os.setpgrp)
        mine = subprocess.Popen(["sleep", "3600"], preexec_fn=os.setpgrp)
        for process in (step, member, stranger, mine):
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
        records = {step.pid: session, stranger.pid: session + 7, mine.pid: session}
        for group, recorded in records.items():
            self.system.write("step-%d.sid" % group, "%d\n" % recorded)
        self.system.write("step-x.sid", "%d\n" % session)
        self.system.write("step-0.sid", "0\n")
        with mock.patch.object(os, "getpgrp", return_value=mine.pid):    # "mine": the group of a step recovering
            self.assertTrue(self.system.reclaim_steps())
        for process in (step, member):
            self.assertEqual(process.wait(timeout=2), -15)               # TERM to the whole recorded group
        self.assertEqual((stranger.poll(), mine.poll()), (None, None))   # another session's group; our own group
        self.assertEqual([p.name for p in self.system.run_dir.glob("step-*.sid")], ["step-%d.sid" % mine.pid])

    def test_a_hand_edited_broken_file_is_replaced_by_defaults(self):
        saved = Path(self.dir.name) / "etc/hotspot.json"
        saved.write_text('{"ssid": ""}')
        code, out = self.call("status")
        self.assertEqual(code, 0)
        self.assertRegex(dict(l.split("\t", 1) for l in out.splitlines())["ssid"], r"^TCL FLIP 2_")


if __name__ == "__main__":
    unittest.main(verbosity=1)
