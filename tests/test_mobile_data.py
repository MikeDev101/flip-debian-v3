"""The internet context as the phone's fallback route: main-table route, name servers, stock retry."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "build/rootfs-overlay/usr/local/lib/flip"))
import data_connection as data

WIFI_DEFAULT = "default via 192.168.1.1 dev wlan0 proto dhcp\n"
IMS_RA_DEFAULT = "default via fe80::1 dev ccmni0 proto ra metric 1024 expires 1700sec\n"


class RoutingFixture(unittest.TestCase):
    OWNER = "123:44"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.commands = []; self.listing = []; self.routes = {"-4": "", "-6": ""}
        self.resolv = self.root / "resolv.conf"
        self.resolv.write_text("nameserver 192.168.1.1\n")             # dhcpcd's (Wi-Fi)
        real_path = Path
        for patcher in (patch.object(data, "Path", side_effect=lambda p: self.root / real_path(p).name),
                        patch.object(data, "RESOLV", self.resolv),
                        patch.object(data, "identity", side_effect=lambda: self.OWNER),
                        patch.object(data, "request", side_effect=self.answer),
                        patch.object(data, "sync_data_settings"),
                        patch.object(data, "run_ip", side_effect=self.ip),
                        patch.object(data.os, "makedirs"),
                        patch("builtins.open", side_effect=self.open),
                        patch.object(data.socket, "if_nametoindex", return_value=12),
                        patch.object(data, "cellular_ipv6", side_effect=self.policy, create=True)):
            patcher.start(); self.addCleanup(patcher.stop)
        (self.root / "carrier.json").write_text(json.dumps({"profiles": {
            "default": {"apn": "internet.example", "type": "default,supl", "protocol": "IPV4V6"},
            "mms": {"apn": "mms.example", "type": "mms", "protocol": "IP"}}}))

    real_open = open

    def open(self, path, *a, **kw):
        path = Path(path)
        return RoutingFixture.real_open(path if path.parent == self.root else self.root / path.name, *a, **kw)

    def ip(self, *a, **kw):
        self.commands.append(a)
        listed = self.routes[a[0]] if a[1:4] == ("route", "show", "default") else ""
        return subprocess.CompletedProcess(a, 0, listed, "")

    def policy(self, interface):                     # flip-cellular-ipv6 on the context's link
        self.commands.append(("cellular-ipv6", interface))

    def answer(self, command, timeout=150):
        if command == "AT+FLIPDATALIST":
            return self.listing
        if command.startswith("AT+FLIPDATA="):
            return [dict(status=0, active=2, interface="ccmni3", cid=7, addresses="10.20.30.40 2001:db8::5/64",
                         gateways="10.20.30.41 ::", dns="192.0.2.1 192.0.2.2 192.0.2.3 2001:db8::53")]
        return None

    def main_routes(self):
        return [c for c in self.commands if c[1:3] == ("route", "replace") and "table" not in c]


class Routing(RoutingFixture):
    def test_the_internet_context_is_a_main_table_default_behind_wifi(self):
        result = data.up("default")
        self.assertEqual(result["main_metric"], 600)
        self.assertEqual(self.main_routes(), [
            ("-4", "route", "replace", "default", "via", "10.20.30.41", "dev", "ccmni3", "onlink", "src", "10.20.30.40",
             "metric", 600),
            ("-6", "route", "replace", "default", "dev", "ccmni3", "src", "2001:db8::5", "metric", 600)])
        # the bound-socket table and rule are kept as for every role
        self.assertIn(("-4", "rule", "add", "pref", 20012, "oif", "ccmni3", "lookup", 30012), self.commands)

    def test_mms_and_tethering_contexts_never_touch_the_main_table(self):
        result = data.up("mms")
        self.assertNotIn("main_metric", result)
        self.assertEqual(self.main_routes(), [])
        self.assertEqual(self.resolv.read_text(), "nameserver 192.168.1.1\n")

    def test_name_servers_follow_the_route_wifi_keeps_its_own(self):
        self.routes["-4"] = WIFI_DEFAULT
        data.up("default")
        self.assertEqual(self.resolv.read_text(), "nameserver 192.168.1.1\n")      # Wi-Fi is the route
        self.routes["-4"], self.routes["-6"] = "", IMS_RA_DEFAULT                     # Wi-Fi gone; IMS RA is cellular
        data.up("default")                                                            # the supervisor's call
        self.assertEqual(self.resolv.read_text(), data.RESOLV_MARK +
                         "nameserver 192.0.2.1\nnameserver 192.0.2.2\nnameserver 2001:db8::53\n")

    def test_release_takes_back_only_its_own_name_servers(self):
        data.up("default")
        self.assertTrue(self.resolv.read_text().startswith(data.RESOLV_MARK))
        data.down("default")
        self.assertEqual(self.resolv.read_text(), data.RESOLV_MARK)                 # no stale cellular servers
        self.assertIn(("-4", "route", "del", "default", "dev", "ccmni3", "metric", 600), self.commands)
        self.assertIn(("-6", "route", "del", "default", "dev", "ccmni3", "metric", 600), self.commands)
        self.resolv.write_text("nameserver 192.168.1.1\n")                           # dhcpcd wrote meanwhile
        data.up("default"); self.resolv.write_text("nameserver 192.168.1.1\n")
        data.down("default")
        self.assertEqual(self.resolv.read_text(), "nameserver 192.168.1.1\n")

    def test_a_dropped_internet_context_loses_its_main_route_and_servers(self):
        data.up("default")
        self.listing = []                                                             # URC 1010: gone
        self.assertEqual(data.reconcile(), ["default"])
        self.assertIn(("-4", "route", "del", "default", "dev", "ccmni3", "metric", 600), self.commands)
        self.assertEqual(self.resolv.read_text(), data.RESOLV_MARK)
        self.assertFalse((self.root / "flip-data-default.json").exists())

    def test_new_servers_of_a_live_context_replace_the_old_ones(self):
        data.up("default")
        self.listing = [dict(status=0, active=2, interface="ccmni3", cid=7, addresses="10.20.30.40",
                             gateways="10.20.30.41", dns="198.51.100.7")]
        self.assertEqual(data.reconcile(), ["default"])
        self.assertEqual(self.resolv.read_text(), data.RESOLV_MARK + "nameserver 198.51.100.7\n")

    def test_a_resolver_failure_never_drops_the_context(self):
        with patch.object(data, "publish_dns", side_effect=OSError("read-only")):
            with self.assertRaises(OSError):
                data.up("default")
        self.assertTrue((self.root / "flip-data-default.json").exists())             # kept: the next call retries
        self.assertNotIn("AT+FLIPDATAOFF=7", [c for c in self.commands])


class SharedApn(RoutingFixture):
    """Stock DcTracker.checkForCompatibleDataConnection: a request is served by an active connection whose APN
    setting can handle its type; the modem refuses a second activation of an active APN (4058W on an AT&T MVNO:
    default and mms share "ereseller"; with default up, an mms activation was refused locally, RIL error 65535)."""
    SHARED = {"apn": "ereseller", "type": "default,mms,supl,fota,hipri", "protocol": "IPV4V6"}
    ipv6 = ""                                        # " fe80::...": the modem's link-local IPv6 of each context
    VERIZON = {"default": {"apn": "VZWINTERNET", "type": "default,ia,dun", "protocol": "IPV4V6"},
               "mms": {"apn": "VZWAPP", "type": "cbs,mms", "protocol": "IPV4V6"}}

    def setUp(self):
        super().setUp()
        self.active, self.requests, self.next_cid = {}, [], 1
        self.profiles({"default": self.SHARED, "mms": self.SHARED})

    def profiles(self, profiles):
        (self.root / "carrier.json").write_text(json.dumps({"profiles": profiles}))

    def answer(self, command, timeout=150):
        """A modem with per-APN contexts: one activation per APN, each on its own link and address."""
        self.requests.append(command)
        if command == "AT+FLIPDATALIST":
            return list(self.active.values())
        if command.startswith("AT+FLIPDATAOFF="):
            self.active.pop(int(command.split("=")[1]))
            return None
        if command.startswith("AT+FLIPDATA="):
            apn = (self.root / f"flip-data-{command.split('=')[1]}.args").read_text().split("\n")[2]
            if any(c["apn"] == apn for c in self.active.values()):
                raise data.DataCallFailure(None, None, 65535)       # "AT+EAPNACT CAUSE: FFFF"
            cid = self.next_cid; self.next_cid += 1
            self.active[cid] = dict(status=0, active=2, cid=cid, apn=apn, interface=f"ccmni{cid}",
                                    addresses=f"10.0.0.{cid}{self.ipv6}", gateways="", dns="192.0.2.1")
            return [self.active[cid]]
        return None

    def activations(self):
        return [c for c in self.requests if c.startswith(("AT+FLIPDATA=", "AT+FLIPDATAOFF="))]

    def state(self, role):
        path = self.root / f"flip-data-{role}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def test_root_files_in_run_are_never_written_through_a_link(self):
        """/run/flip-data-ROLE.args and .json are root's files (flip_run.write): a link another user planted
        at either name is replaced, what it named is untouched, and the context still comes up."""
        target = self.root / "elsewhere"; target.write_text("precious\n")
        for name in ("flip-data-default.args", "flip-data-default.json"):
            (self.root / name).symlink_to(target)
        self.assertEqual(data.up("default")["cid"], 1)
        for name in ("flip-data-default.args", "flip-data-default.json"):
            self.assertFalse((self.root / name).is_symlink(), name)
        self.assertEqual(target.read_text(), "precious\n")
        self.assertEqual(self.state("default")["cid"], 1)

    def test_mms_while_the_internet_context_is_up_uses_it(self):
        internet = data.up("default")
        mms = data.up("mms")
        self.assertEqual(self.activations(), ["AT+FLIPDATA=default"])               # no second activation
        self.assertEqual((mms["cid"], mms["interface"], mms["addresses"]), (1, "ccmni1", ["10.0.0.1/32"]))
        self.assertNotIn("main_metric", mms)                                         # MMS gets no main route
        self.assertEqual(self.state("mms")["cid"], internet["cid"])

    def test_the_internet_context_uses_an_active_mms_connection_of_the_same_apn(self):
        data.up("mms")
        internet = data.up("default")
        self.assertEqual(self.activations(), ["AT+FLIPDATA=mms"])
        self.assertEqual((internet["cid"], internet["main_metric"]), (1, 600))
        self.assertIn(("-4", "route", "replace", "default", "dev", "ccmni1", "src", "10.0.0.1", "metric", 600),
                      self.commands)
        self.assertTrue(self.resolv.read_text().startswith(data.RESOLV_MARK))

    def test_releasing_mms_keeps_the_internet_context(self):
        data.up("default"); data.up("mms"); self.commands.clear()
        data.down("mms")
        self.assertEqual(self.activations(), ["AT+FLIPDATA=default"])               # no AT+FLIPDATAOFF
        self.assertEqual(self.commands, [])                                          # table, rule, main route kept
        self.assertTrue(self.resolv.read_text().startswith(data.RESOLV_MARK + "nameserver"))
        self.assertIsNone(self.state("mms")); self.assertEqual(self.state("default")["cid"], 1)
        data.down("default")
        self.assertEqual(self.activations()[1:], ["AT+FLIPDATAOFF=1"])
        self.assertIn(("-4", "route", "flush", "table", 30012), self.commands)

    def test_releasing_the_internet_role_keeps_the_connection_mms_is_using(self):
        data.up("default"); data.up("mms"); self.commands.clear()
        data.down("default")                                                         # Wi-Fi back, or Mobile data off
        self.assertEqual(self.activations(), ["AT+FLIPDATA=default"])               # the bearer stays for MMS
        self.assertEqual(self.commands, [("-4", "route", "del", "default", "dev", "ccmni1", "metric", 600),
                                         ("-6", "route", "del", "default", "dev", "ccmni1", "metric", 600)])
        self.assertEqual(self.resolv.read_text(), data.RESOLV_MARK)                  # its name servers go too
        self.assertEqual(self.state("mms")["interface"], "ccmni1")
        data.down("mms")
        self.assertEqual(self.activations()[1:], ["AT+FLIPDATAOFF=1"])
        data.up("default")                                                           # a new context: the APN is free
        self.assertEqual(self.activations()[2:], ["AT+FLIPDATA=default"])

    def test_the_shared_connection_outlives_the_role_that_set_it_up(self):
        data.up("default"); data.up("mms"); data.down("default")
        data.up("default")                                                           # served by the MMS role's share
        self.assertEqual(self.activations(), ["AT+FLIPDATA=default"])
        self.assertEqual(self.state("default")["cid"], 1)

    def test_a_different_apn_for_the_role_gets_its_own_connection(self):
        # Verizon: the internet APN does not carry type mms. A guard: never share by mistake.
        self.profiles(self.VERIZON)
        data.up("default"); mms = data.up("mms")
        self.assertEqual(self.activations(), ["AT+FLIPDATA=default", "AT+FLIPDATA=mms"])
        self.assertEqual((mms["cid"], mms["interface"]), (2, "ccmni2"))
        data.down("mms")
        self.assertEqual(self.activations()[2:], ["AT+FLIPDATAOFF=2"])
        self.assertEqual(sorted(self.active), [1])

    def test_tethering_shares_only_the_same_apn_setting(self):
        # dun: stock compares the whole setting (ApnSetting.equals), not only the types
        self.profiles(self.VERIZON)
        data.up("default")
        dun = data.up("dun", dict(self.VERIZON["default"]))
        self.assertEqual((dun["cid"], self.activations()), (1, ["AT+FLIPDATA=default"]))
        data.down("dun")
        self.assertNotIn("AT+FLIPDATAOFF=1", self.requests)
        data.up("dun", dict(self.VERIZON["default"], apn="dun.example", type="dun"))  # a carrier's own DUN APN
        self.assertEqual(self.activations()[1:], ["AT+FLIPDATA=dun"])

    def test_a_dropped_shared_connection_clears_both_roles(self):
        data.up("default"); data.up("mms"); self.commands.clear()
        self.active.clear()                                                          # URC 1010: gone
        self.assertEqual(sorted(data.reconcile()), ["default", "mms"])
        self.assertEqual([c for c in self.commands if "flush" in c], [("-4", "route", "flush", "table", 30012),
                                                                      ("-6", "route", "flush", "table", 30012)])
        self.assertIn(("-4", "route", "del", "default", "dev", "ccmni1", "metric", 600), self.commands)
        self.assertEqual(self.resolv.read_text(), data.RESOLV_MARK)

    def test_a_connection_the_modem_dropped_is_not_shared(self):
        data.up("default")
        self.active.clear()                                                          # dropped; reconcile not yet run
        data.up("mms")
        self.assertEqual(self.activations(), ["AT+FLIPDATA=default", "AT+FLIPDATA=mms"])

    def test_what_a_connection_can_serve_survives_its_refresh(self):
        data.up("default"); data.up("default")                                       # the supervisor's second call
        self.active[1]["addresses"] = "10.0.0.99"
        self.assertEqual(data.reconcile(), ["default"])                              # new address, file rewritten
        self.assertEqual(data.up("mms")["addresses"], ["10.0.0.99/32"])
        self.assertEqual(self.activations(), ["AT+FLIPDATA=default"])

    def test_a_failure_while_joining_a_connection_leaves_it_to_its_other_role(self):
        data.up("default"); self.commands.clear()
        failing = subprocess.CalledProcessError(2, "ip")
        def ip(*a, **kw):
            self.commands.append(a)
            if a[1:3] == ("addr", "replace"):
                raise failing
            return subprocess.CompletedProcess(a, 0, "", "")
        with patch.object(data, "run_ip", side_effect=ip), self.assertRaises(subprocess.CalledProcessError):
            data.up("mms")
        self.assertEqual([c for c in self.commands if "flush" in c or "rule" in c], [])
        self.assertEqual(self.activations(), ["AT+FLIPDATA=default"])
        self.assertIsNone(self.state("mms")); self.assertEqual(self.state("default")["cid"], 1)

    def test_an_unpublished_join_takes_its_main_route_back(self):
        data.up("mms")
        with patch.object(data, "atomic_json", side_effect=OSError("read-only")), self.assertRaises(OSError):
            data.up("default")
        self.assertIn(("-4", "route", "del", "default", "dev", "ccmni1", "metric", 600), self.commands)
        self.assertEqual(self.activations(), ["AT+FLIPDATA=mms"])                    # the MMS role keeps its bearer
        self.assertIsNone(self.state("default"))

    def test_mms_after_the_internet_context_uses_its_own_address_as_source(self):
        # The issue's "MMS shows the default's /32": the reply's address is reported; the link may still carry the
        # earlier context's address (release keeps link addresses), so every route names the new one as its source.
        data.up("default"); data.down("default")
        self.next_cid = 1                                                            # the modem reuses the link
        original = self.answer
        def other_address(command, timeout=150):
            result = original(command, timeout)
            if command.startswith("AT+FLIPDATA="):
                result[0]["addresses"] = "10.0.0.77"
            return result
        with patch.object(data, "request", side_effect=other_address):
            mms = data.up("mms")
        self.assertEqual((mms["interface"], mms["addresses"]), ("ccmni1", ["10.0.0.77/32"]))
        self.assertEqual([c for c in self.commands if c[1:3] == ("route", "replace")][-1],
                         ("-4", "route", "replace", "default", "table", "30012", "dev", "ccmni1", "src", "10.0.0.77"))


class CellularIpv6(RoutingFixture):
    """A cellular link's router advertisements never route the phone (flip-cellular-ipv6, stock netd's
    accept_ra_rt_table); the internet context's own route carries its IPv6, also when the modem reports that IPv6
    only as a link-local address (the global one then comes from the link's router advertisement)."""
    LINK_LOCAL = [dict(status=0, active=2, interface="ccmni3", cid=7, addresses="10.20.30.40 fe80::5:6/64",
                       gateways="10.20.30.41 ::", dns="192.0.2.1 2001:db8::53")]

    def setUp(self):
        super().setUp(); self.requests = []; self.reply = None; self.refuse = None

    def answer(self, command, timeout=150):
        self.requests.append(command)
        if command.startswith("AT+FLIPDATA=") and self.reply is not None:
            return self.reply
        return super().answer(command, timeout)

    def policy(self, interface):
        super().policy(interface)
        if self.refuse:
            raise subprocess.CalledProcessError(1, ["flip-cellular-ipv6", interface])

    def test_the_context_link_gets_the_policy_before_anything_on_it(self):
        for role in ("mms", "default"):
            with self.subTest(role=role):
                self.commands.clear()
                data.up(role)
                self.assertEqual(self.commands[0], ("cellular-ipv6", "ccmni3"))
                self.assertEqual(self.commands[1], ("link", "set", "dev", "ccmni3", "up"))

    def test_a_link_without_the_policy_gets_no_routes_and_its_context_is_released(self):
        self.refuse = True
        with self.assertRaises(subprocess.CalledProcessError):
            data.up("default")
        self.assertIn("AT+FLIPDATAOFF=7", self.requests)
        self.assertFalse([c for c in self.commands if "replace" in c or "add" in c])
        self.assertFalse((self.root / "flip-data-default.json").exists())
        self.assertEqual(self.resolv.read_text(), "nameserver 192.168.1.1\n")

    def test_link_local_ipv6_of_the_internet_context_is_its_own_route(self):
        self.reply = self.LINK_LOCAL
        result = data.up("default")
        self.assertEqual(result["families"], ["ipv4", "ipv6"])
        self.assertEqual(result["addresses"], ["10.20.30.40/32"])               # the link-local is the modem's
        self.assertIn(("-6", "route", "replace", "default", "dev", "ccmni3", "metric", 600), self.main_routes())
        self.assertIn(("-6", "route", "replace", "default", "table", "30012", "dev", "ccmni3"), self.commands)
        self.assertIn(("-6", "rule", "add", "pref", 20012, "oif", "ccmni3", "lookup", 30012), self.commands)
        self.assertFalse([c for c in self.commands if c[0] == "-6" and "addr" in c])
        data.down("default")
        self.assertIn(("-6", "route", "del", "default", "dev", "ccmni3", "metric", 600), self.commands)
        self.assertIn(("-6", "route", "flush", "table", 30012), self.commands)

    def test_mms_keeps_ipv4_only_on_a_link_local_ipv6_context(self):
        self.reply = self.LINK_LOCAL
        result = data.up("mms")
        self.assertEqual(result["families"], ["ipv4"])
        self.assertFalse([c for c in self.commands if c[0] == "-6" and ("replace" in c or "add" in c)])


class CellularIpv6Helper(unittest.TestCase):
    def test_the_helper_runs_on_the_link_and_its_failure_is_raised(self):
        with tempfile.TemporaryDirectory() as directory:
            helper, seen = Path(directory) / "helper", Path(directory) / "seen"
            helper.write_text('#!/bin/sh\necho "$@" > "%s"\nexit "$(cat "%s.exit")"\n' % (seen, helper))
            helper.chmod(0o755); Path(str(helper) + ".exit").write_text("0")
            with patch.object(data, "CELLULAR_IPV6", str(helper), create=True):
                data.cellular_ipv6("ccmni3")
                self.assertEqual(seen.read_text(), "ccmni3\n")
                Path(str(helper) + ".exit").write_text("1")
                with self.assertRaises(subprocess.CalledProcessError):
                    data.cellular_ipv6("ccmni3")


class SharedLinkLocal(SharedApn):
    ipv6 = " fe80::1/64"

    def test_the_last_role_clears_the_ipv6_route_only_the_internet_role_had(self):
        data.up("default"); data.up("mms")                                          # one context, ccmni1
        self.assertIn(("-6", "rule", "add", "pref", 20012, "oif", "ccmni1", "lookup", 30012), self.commands)
        self.assertEqual(self.state("mms")["families"], ["ipv4"])
        data.down("default"); data.down("mms")
        self.assertIn(("-6", "rule", "del", "pref", 20012, "oif", "ccmni1", "lookup", 30012), self.commands)
        self.assertIn(("-6", "route", "flush", "table", 30012), self.commands)
        self.assertEqual(self.activations(), ["AT+FLIPDATA=default", "AT+FLIPDATAOFF=1"])


class ModemRetryReset(RoutingFixture):
    """Stock clears the modem's per-APN retry count when a new setup sequence starts, not on every retry."""
    def sent(self):
        return [c for c in self.requests if not c.startswith("AT+FLIPDATALIST")]

    def setUp(self):
        super().setUp()
        self.requests = []
        answer = self.answer
        def record(command, timeout=150):
            self.requests.append(command)
            return answer(command, timeout)
        patcher = patch.object(data, "request", side_effect=record); patcher.start(); self.addCleanup(patcher.stop)

    def test_a_fresh_sequence_resets_the_modem_retry_count_first(self):
        data.up("default", fresh=True)
        self.assertEqual(self.sent(), ['AT+FLIPDATARESET="internet.example"', "AT+FLIPDATA=default"])

    def refusing(self):
        """The fixture's modem, refusing the typed reset (data.request is patched by setUp; patch it again)."""
        answer = self.answer
        def refuse(command, timeout=150):
            self.requests.append(command)
            if command.startswith("AT+FLIPDATARESET"):
                raise RuntimeError("Mobile network request failed")
            return answer(command, timeout)
        return patch.object(data, "request", side_effect=refuse)

    def test_the_reset_and_its_refusal_are_told_to_the_log(self):
        import io, contextlib
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            data.up("default", fresh=True); data.down("default")
            with self.refusing():
                data.up("default", fresh=True)
        self.assertEqual(err.getvalue().splitlines(), [
            "flip-data: modem retry count reset for internet.example",
            "flip-data: modem retry count reset for internet.example refused: Mobile network request failed"])

    def test_a_scheduled_retry_does_not(self):
        data.up("default")
        self.assertEqual(self.sent(), ["AT+FLIPDATA=default"])

    def test_a_refused_reset_does_not_stop_the_setup(self):
        with self.refusing():
            self.assertEqual(data.up("default", fresh=True)["interface"], "ccmni3")
        self.assertEqual(self.sent(), ['AT+FLIPDATARESET="internet.example"', "AT+FLIPDATA=default"])

    def test_the_supervisor_asks_for_it_on_its_first_attempt_only(self):
        with patch.object(data, "up", return_value={}) as up, patch.object(data, "carrier_settings", return_value={}):
            data.connect(0); data.connect(3)
        self.assertEqual([c.kwargs.get("fresh") for c in up.call_args_list], [True, False])


class RoamingSetting(unittest.TestCase):
    def test_the_roaming_switch_reaches_the_modem(self):
        with tempfile.TemporaryDirectory() as etc:
            for value, expected in ((None, "AT+FLIPDATASETTINGS=1,0,0"), ("1\n", "AT+FLIPDATASETTINGS=1,1,0"),
                                    ("0\n", "AT+FLIPDATASETTINGS=1,0,0"), ("x", "AT+FLIPDATASETTINGS=1,0,0")):
                if value is not None:
                    (Path(etc) / "data_roaming").write_text(value)
                with patch.object(data, "SETTINGS", Path(etc)), \
                     patch.object(data, "request", side_effect=[[{"version": 1}], None]) as request:
                    data.sync_data_settings()
                self.assertEqual(request.call_args_list[-1].args[0], expected)
            (Path(etc) / "data_roaming").write_text("1\n")
            with patch.object(data, "SETTINGS", Path(etc)), \
                 patch.object(data, "request", side_effect=[RuntimeError("old frontend"), None, None, None]) as request:
                data.sync_data_settings()
            self.assertEqual(request.call_args_list[2].args[0], "AT+ECNCFG=1,1,,0")


VERIZON = {"carrier_data_call_retry_config_strings": [
    "default:default_randomization=2000,5000,10000,20000,40000,80000:5000,160000:5000,320000:5000,640000:5000,"
    "1280000:5000,1800000:5000", "others:max_retries=3, 5000, 5000, 5000"],
    "carrier_data_call_permanent_failure_strings": [
        "UNKNOWN_PDP_ADDRESS_TYPE", "ACTIVATION_REJECT_GGSN", "NSAPI_IN_USE", "ONLY_IPV4_ALLOWED", "ONLY_IPV6_ALLOWED",
        "PROTOCOL_ERRORS", "RADIO_POWER_OFF", "TETHERED_CALL_ACTIVE", "RADIO_NOT_AVAILABLE",
        "UNACCEPTABLE_NETWORK_PARAMETER", "SIGNAL_LOST"],
    "carrier_data_call_apn_retry_after_disconnect_long": 10000}


def failure(cause, retry=-1):
    return data.DataCallFailure(cause, retry, cause)


class StockRetry(unittest.TestCase):
    def test_stock_schedule_with_randomization_bounds(self):
        # "default_randomization=2000" is a key, not the first delay: ten retries, 5 s .. 1800 s
        low = [data.next_retry(n, failure(33), VERIZON, randomize=lambda r: 0) for n in range(10)]
        high = [data.next_retry(n, failure(33), VERIZON, randomize=lambda r: r - 1) for n in range(10)]
        self.assertEqual(low, [5000, 10000, 20000, 40000, 80000, 160000, 320000, 640000, 1280000, 1800000])
        self.assertEqual([h - l for h, l in zip(high, low)], [1999] * 4 + [4999] * 6)
        self.assertIsNone(data.next_retry(10, failure(33), VERIZON))                 # "Reached maximum retry count"

    def test_cause_33_is_retried_under_verizon_but_permanent_by_default(self):
        self.assertIsNotNone(data.next_retry(0, failure(33), VERIZON))                # Verizon's list leaves it out
        self.assertIsNone(data.next_retry(0, failure(33), {}))                        # DataFailCause built-in set
        self.assertIsNone(data.next_retry(0, failure(50), VERIZON))                   # ONLY_IPV4_ALLOWED: listed

    def test_the_modem_suggestion_wins(self):
        self.assertIsNone(data.next_retry(0, failure(33, data.NEVER_RETRY), VERIZON))
        self.assertEqual(data.next_retry(5, failure(33, 45000), VERIZON), 45000)
        self.assertEqual(data.next_retry(0, failure(33, 0), VERIZON), 0)

    def test_local_failures_follow_the_schedule(self):
        self.assertEqual(data.next_retry(1, None, VERIZON, randomize=lambda r: 0), 10000)

    def test_other_roles_and_broken_bundles_use_stocks_fallbacks(self):
        settings = {"carrier_data_call_retry_config_strings": ["others:max_retries=3, 5000, 5000, 5000"]}
        self.assertEqual([data.next_retry(n, None, settings) for n in range(4)], [5000, 5000, 5000, None])
        broken = {"carrier_data_call_retry_config_strings": ["default:fish=1, 2000"]}
        self.assertEqual([data.next_retry(n, None, broken) for n in range(4)], [5000, 5000, 5000, None])
        forever = {"carrier_data_call_retry_config_strings": ["default:max_retries=infinite, 1000, 3000"]}
        self.assertEqual(data.next_retry(500, None, forever), 3000)

    def test_unknown_cause_names_in_a_bundle_are_ignored(self):
        self.assertEqual(data.permanent_causes({"carrier_data_call_permanent_failure_strings": ["NOT_A_CAUSE",
                                                                                               "OPERATOR_BARRED"]}), {8})


class SupervisorAnswer(unittest.TestCase):
    def answer(self, outcome, retries=0, settings=VERIZON):
        with patch.object(data, "carrier_settings", return_value=settings), \
             patch.object(data, "up", side_effect=outcome):
            return data.connect(retries)

    def test_one_line_answers(self):
        self.assertEqual(self.answer(lambda role, **kw: {}), "ok 10000")
        self.assertEqual(self.answer(data.NoProfile("none")), "block")
        self.assertEqual(self.answer(failure(33, data.NEVER_RETRY)), "block 33")
        self.assertEqual(self.answer(failure(33, 45000)), "retry 45000 33")
        self.assertEqual(self.answer(failure(8, -1), settings={}), "block 8")         # built-in permanent set
        self.assertRegex(self.answer(RuntimeError("Cellular radio is not ready"), 2), r"^retry 2[01][0-9]{3}$")
        self.assertEqual(self.answer(lambda role, **kw: {}, settings={}), "ok 10000")

    def test_a_line_without_data_is_told_apart(self):
        import runpy, io, contextlib
        tool = str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-data")
        for cause, code, text in ((33, 3, "no data plan"), (27, 1, "rejected")):
            err = io.StringIO()
            with patch.object(data, "up", side_effect=failure(cause)), patch.object(sys, "argv", [tool, "up", "default"]), \
                 contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as done:
                runpy.run_path(tool, run_name="__main__")
            self.assertEqual(done.exception.code, code); self.assertIn(text, err.getvalue())

    def test_the_command_line_exit_status_and_output(self):
        tool = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-data"
        for argv in (["connect", "default"], ["connect", "mms", "0"], ["connect", "default", "-1"]):
            done = subprocess.run([sys.executable, "-B", str(tool), *argv], capture_output=True, text=True, timeout=30)
            self.assertNotEqual(done.returncode, 0); self.assertIn("usage", done.stderr)


if __name__ == "__main__":
    unittest.main()
