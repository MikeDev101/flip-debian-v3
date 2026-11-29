#!/usr/bin/python3 -B
"""flip-hotspot: Wi-Fi hotspot (tethering) control, installed as /usr/local/sbin/flip-hotspot. Built and host-tested;
not yet run on the phone. Design and stock evidence: DESIGN.md beside this file.

    flip-hotspot status              key<TAB>value lines (state, reason, ssid, security, password, max_devices,
                                     auto_off, devices) then one "device<TAB>mac<TAB>ip<TAB>name" per device
    flip-hotspot start | stop        exit 0 done; exit 1 with one reason word on stdout (REASONS)
    flip-hotspot set name|password   the value is ONE line on stdin (never an argument)
    flip-hotspot set security wpa2|open | set auto-off 5|10|20|30|60|0 | set max-devices 1..10
    flip-hotspot recover             remove whatever an interrupted run left (boot, and before every start)
    flip-hotspot stage STEP          one step for the native supervisor only (refused for anyone else)

Layers: pure rules (configuration, carrier rules, generated hostapd/dnsmasq/iptables input), the staged start, the
upstream/entitlement/settings steps and the teardown with their undo journal (Controller), and LinuxSystem, the
only class that touches the machine. The resident part while the hotspot is on is native: flip-hotspotd
(tools/platform/hotspot-native) owns hostapd and dnsmasq, waits for events and deadlines, and runs the steps
here as one-shot "stage" calls. Tests drive the rules and the Controller through a fake System.
"""
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import string
import struct
import sys

REPO = Path(os.environ.get("FLIP_REPO") or Path(__file__).resolve().parents[3])
for candidate in ("/usr/local/lib/flip", str(REPO / "build/rootfs-overlay/usr/local/lib/flip"),
                  str(REPO / "tools/platform/atomic-file")):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)
from data_connection import APN_TYPE_BITS        # one APN-type table for data and hotspot (stock ApnSetting bits)
import flip_device                                 # this phone's stock identity (family properties, flip-model)

# ----------------------------------------------------------------------------------------------- configuration
ALNUM = string.digits + string.ascii_lowercase + string.ascii_uppercase   # stock WifiApConfigStore alphabet
AUTO_OFF_CHOICES = (5, 10, 20, 30, 60, 0)    # minutes, 0 = never (stock TimeOutActivity mTimeoutMins)
DEFAULT_AUTO_OFF = 5                         # stock def_servicewifiresources_softap_inactivity_time_out
MAX_DEVICE_CHOICES = tuple(range(1, 11))     # stock mobile_hotspot_max_users 1..10
DEFAULT_MAX_DEVICES = 10                     # stock def_servicewifiresources_softap_max_client_num
SECURITIES = ("wpa2", "open")                # stock wifi_tether_security: WPA2-Personal, None (SAE not supported)
KEYS = ("ssid", "security", "password", "max_devices", "auto_off")


class Invalid(ValueError):
    """A value the user gave cannot be used; nothing was changed."""


def default_config(choice=secrets.choice, public_name=None):
    """Stock getTctDefaultSoftApConfiguration: publicname + "_" + 4 random characters, 8-character password. The
    publicname is this phone's own (TCL FLIP 2, TCL CLASSIC, TCL Flip, TCL FLIP Plus: flip_device)."""
    name = public_name or flip_device.public_name()
    return {"ssid": name + "_" + "".join(choice(ALNUM) for _ in range(4)), "security": "wpa2",
            "password": "".join(choice(ALNUM) for _ in range(8)), "max_devices": DEFAULT_MAX_DEVICES,
            "auto_off": DEFAULT_AUTO_OFF}


def check_name(name):
    """1..32 bytes of UTF-8 (stock TetherConfigureDialogActivity.validate). Control characters are refused: the
    name is shown on screen and in tab-separated output (stock does not refuse them; a deliberate difference)."""
    if not isinstance(name, str) or not 1 <= len(name.encode("utf-8")) <= 32:
        raise Invalid("name")
    if any(ord(c) < 32 or 127 <= ord(c) < 160 for c in name):
        raise Invalid("name")
    return name


def check_password(password):
    """8..63 printable ASCII (stock WifiUtils.isHotspotPasswordValid; hostapd refuses non-printable ones)."""
    if not isinstance(password, str) or not 8 <= len(password) <= 63 or any(not 32 <= ord(c) <= 126 for c in password):
        raise Invalid("password")
    return password


def check_config(config):
    if not isinstance(config, dict) or set(config) != set(KEYS):
        raise Invalid("config")
    check_name(config["ssid"])
    if config["security"] not in SECURITIES:
        raise Invalid("security")
    if config["security"] == "wpa2":
        check_password(config["password"])
    elif config["password"] != "":
        check_password(config["password"])          # kept for switching back to WPA2; still has to be valid
    if type(config["max_devices"]) is not int or config["max_devices"] not in MAX_DEVICE_CHOICES:
        raise Invalid("max_devices")
    if type(config["auto_off"]) is not int or config["auto_off"] not in AUTO_OFF_CHOICES:
        raise Invalid("auto_off")
    return config


def apply_setting(config, key, value):
    """A copy of config with one user setting changed, or Invalid."""
    new = dict(config)
    if key == "name":
        new["ssid"] = check_name(value)
    elif key == "password":
        new["password"] = check_password(value)
    elif key == "security":
        if value not in SECURITIES:
            raise Invalid("security")
        new["security"] = value
    elif key in ("auto-off", "max-devices"):
        if not re.fullmatch(r"[0-9]{1,3}", value or ""):
            raise Invalid(key)
        new["auto_off" if key == "auto-off" else "max_devices"] = int(value)
    else:
        raise Invalid(key)
    return check_config(new)


# ----------------------------------------------------------------------------------------------- carrier rules
DUN = APN_TYPE_BITS["dun"]
ALL_TYPES = APN_TYPE_BITS["*"]
# RIL radio technology -> TelephonyManager network type (stock ServiceState.rilRadioTechnologyToNetworkType)
RADIO_TECH_TO_NETWORK = {1: 1, 2: 2, 3: 3, 9: 8, 10: 9, 11: 10, 14: 13, 15: 15, 16: 16, 17: 17, 18: 18, 19: 19, 20: 20}
# 27.007 access technology (the modem status "rat" field) -> network type
ACT_TO_NETWORK = {0: 16, 1: 16, 2: 3, 3: 2, 4: 8, 5: 9, 6: 10, 7: 13}


def apn_types(row):
    """Stock ApnSetting.getApnTypesBitmaskFromString: an empty type string means every type (0xff), DUN included."""
    text = row.get("type")
    if text is None or not text.strip():
        return ALL_TYPES
    mask = 0
    for name in text.split(","):
        mask |= APN_TYPE_BITS.get(name.strip().lower(), 0)
    return mask


def _bitmask(value, stock_row):
    """carriers.json keeps stock rows' bitmasks as integers (merge-apn-db) and AOSP rows' as "13|14" lists."""
    value = str(value or "").strip()
    if not value:
        return 0
    if stock_row:
        return int(value) if value.isdigit() else 0
    mask = 0
    for item in value.split("|"):
        if item.strip().isdigit() and int(item) > 0:
            mask |= 1 << (int(item) - 1)
    return mask


def supports_network(row, network_type):
    """Stock ApnSetting.canSupportNetworkType: network_type_bitmask, else the bearer bitmask converted; none = all."""
    stock_row = row.get("source") == "stock"
    mask = _bitmask(row.get("network_type_bitmask"), stock_row)
    if not mask:
        bearers = _bitmask(row.get("bearer_bitmask"), stock_row)
        for tech, network in RADIO_TECH_TO_NETWORK.items():
            if bearers & (1 << (tech - 1)):
                mask |= 1 << (network - 1)
    if not mask or network_type is None:
        return True
    return bool(mask & (1 << (network_type - 1)))


def dun_rows(rows, network_type):
    """Stock DcTracker.fetchDunApns over the subscription's APN list: carrier-enabled rows that can handle DUN and
    support the current network type. When the SIM matched MVNO rows, only those form the list (TelephonyProvider
    subscription query; AOSP behaviour, not traced in MtkTelephonyProvider)."""
    rows = [r for r in rows if r.get("carrier_enabled") != "false"]
    if any(r.get("mvno_type") for r in rows):
        rows = [r for r in rows if r.get("mvno_type")]
    return [r for r in rows if apn_types(r) & DUN and supports_network(r, network_type)]


def upstream_plan(carrier, network_type):
    """Which data context carries hotspot traffic. role "default": the phone's own internet context (no DUN row,
    or the default APN itself can handle DUN, so stock reuses that connection); role "dun": a separate PDN on the
    carrier's tethering APN (stock: TelephonyManager.isTetheringApnRequired -> UpstreamNetworkMonitor finds the
    DUN network)."""
    profiles = carrier.get("profiles") or {}
    default = profiles.get("default") or {}
    rows = dun_rows(carrier.get("modem_apns") or [], network_type)
    if not rows:
        return {"role": "default", "dun_required": False, "profile": default}
    if default.get("apn") and any(r.get("apn", "").casefold() == default["apn"].casefold() for r in rows):
        return {"role": "default", "dun_required": True, "profile": default}     # the same APN: the same PDN
    usable = [r for r in rows if r.get("apn")]
    if not usable:
        return {"role": "default", "dun_required": True, "profile": default}
    return {"role": "dun", "dun_required": True, "profile": usable[0]}


# stock TctSettings com.tct.CarrierConfigUtils / serviceEntitlement HttpUtils (see DESIGN.md "Entitlement")
ATT_MCC_MNC = frozenset("310030 310070 310090 310150 310170 310280 310380 310410 310560 310680 310950 311180 "
                        "312670 313100 313110 313120 313130 313140 334050 334090".split())
ATT_FAMILY_NAMES = frozenset(n.casefold() for n in ("AT&T", "Tracfone-ATT", "Cricket-Wireless", "Cricket", "FirstNet"))
ENTITLEMENT_URL = "http://entitlement.mobile.att.net/mhs1"
ENTITLEMENT_URL_LLA = "http://ases-pr.mobilecore.lla.com/mhs1"
ENTITLEMENT_RECHECK_S = 86400                # serviceEntitlementService.reEntitlemetInterval 0x5265c00 ms
ENTITLEMENT_TIMEOUT_S = 15                   # HttpUtils connect and read timeout 0x3a98 ms


def entitlement_url(device, mccmnc, operator_name):
    """Stock TctTetheringUtils.isNeedEntitlementCheck: AT&T/Tracfone/Dish builds always; the open-market build
    (the 4058G, Build.DEVICE Gflip6_NA_OM) for AT&T-family SIMs (operator name, or the SIM's MCC/MNC in the
    AT&T list). None = no check. LLA (313790) uses its own server."""
    suffix = (device or "").upper()
    always = any(suffix.endswith(p) for p in ("ATT", "TF", "DISH"))
    family = (operator_name or "").casefold() in ATT_FAMILY_NAMES or mccmnc in ATT_MCC_MNC
    if not (always or (suffix.endswith("NA_OM") and family)):
        return None
    return ENTITLEMENT_URL_LLA if mccmnc == "313790" else ENTITLEMENT_URL


def entitlement_result(http_status):
    """Stock entitlementHandle: HTTP 200 passes; any other answer is a refusal; no answer is a network problem."""
    if http_status is None:
        return "entitlement-unavailable"
    return None if http_status == 200 else "entitlement"


# ---------------------------------------------------------------------------------------- generated inputs
CHANNELS = (1, 6, 11)                        # non-overlapping and legal in every regulatory domain
SUBNETS = tuple("192.168.%d" % n for n in (43, 44, 45, 46, 47, 48, 49, 50))   # 43 = Android's Wi-Fi tether address
CHAINS = {"filter": ("flip_hs_fwd", "FORWARD"), "nat": ("flip_hs_nat", "POSTROUTING"),
          "mangle": ("flip_hs_mss", "FORWARD")}
INPUT_CHAIN = "flip_hs_in"
RULE_PREF = 19990                            # below data_connection's oif rules (20000 + ifindex)


def choose_channel(neighbours, station_channel=None):
    """neighbours: (channel, dBm) of networks in range. A station connection on the same radio fixes the channel
    (single radio); otherwise the least occupied of 1/6/11, signal-weighted, ties to the lowest."""
    if station_channel in range(1, 14):
        return station_channel

    def load(channel):
        return sum(10 ** ((dbm + 100) / 20) for other, dbm in neighbours if abs(other - channel) < 5 and dbm > -100)
    return min(CHANNELS, key=lambda c: (load(c), c))


def choose_subnet(upstream_addresses):
    """The first /24 that does not overlap an address the upstream carries."""
    taken = [ipaddress.ip_interface(a).network for a in upstream_addresses if ":" not in a]
    for prefix in SUBNETS:
        net = ipaddress.ip_network(prefix + ".0/24")
        if not any(net.overlaps(t) for t in taken):
            return prefix
    raise RuntimeError("addresses")


def hostapd_conf(config, iface, ctrl_dir, channel, country=None):
    """Stock hostapd HIDL template (interface/driver/ctrl_interface/ssid2/channel/ieee80211n/hw_mode/
    ignore_broadcast_ssid + wpa=2 rsn_pairwise=CCMP wpa_passphrase), 2.4 GHz only, plus max_num_sta."""
    check_config(config)
    lines = ["interface=" + iface, "driver=nl80211", "ctrl_interface=" + ctrl_dir, "ctrl_interface_group=0",
             "ssid2=" + config["ssid"].encode("utf-8").hex(), "utf8_ssid=1", "hw_mode=g", "channel=%d" % channel,
             "ieee80211n=1", "wmm_enabled=1", "ignore_broadcast_ssid=0", "max_num_sta=%d" % config["max_devices"]]
    if country:
        if not re.fullmatch(r"[a-z]{2}", country):
            raise Invalid("country")
        lines += ["country_code=" + country.upper(), "ieee80211d=1"]
    if config["security"] == "wpa2":
        lines += ["wpa=2", "wpa_key_mgmt=WPA-PSK", "rsn_pairwise=CCMP", "wpa_passphrase=" + config["password"]]
    return "\n".join(lines) + "\n"


def dnsmasq_argv(iface, subnet, max_devices, run_dir):
    """Stock netd TetherController's dnsmasq flags; DHCP from it too (stock R uses NetworkStack's server; the
    lease time 1h is netd's). Upstream DNS servers come from servers_file(), re-read on SIGHUP."""
    return ["dnsmasq", "--keep-in-foreground", "--no-resolv", "--no-poll", "--no-hosts", "--conf-file=/dev/null",
            "--bind-interfaces", "--interface=" + iface, "--except-interface=lo", "--listen-address=" + subnet + ".1",
            "--dhcp-range=%s.10,%s.254,1h" % (subnet, subnet), "--dhcp-authoritative",
            "--dhcp-option-force=43,ANDROID_METERED", "--dhcp-lease-max=%d" % max_devices,
            "--dhcp-leasefile=%s/leases" % run_dir, "--servers-file=%s/servers" % run_dir, "--pid-file=",
            "--user=root", "--log-facility=-", "--quiet-dhcp"]


def servers_file(dns, upstream_iface):
    """dnsmasq server lines bound to the cellular interface (SO_BINDTODEVICE): the main table has no cellular
    route, only sockets bound to the interface reach it (data_connection.py)."""
    lines = []
    for server in dns:
        address = ipaddress.ip_address(server)
        if not (address.is_unspecified or address.is_loopback):
            lines.append("server=%s@%s" % (address, upstream_iface))
    return "\n".join(lines) + ("\n" if lines else "")


def _iface(name):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", name or ""):
        raise Invalid("interface")
    return name


def firewall_restore(down, up, subnet):
    """iptables-legacy-restore --noflush input (this kernel has no nf_tables). Mirrors stock netd: established
    traffic back, INVALID dropped, hotspot -> cellular accepted, the rest of the hotspot's forwarding dropped,
    MASQUERADE out of the cellular interface, TCP MSS clamped; plus only DHCP/DNS/ICMP to the phone itself."""
    down, up = _iface(down), _iface(up)
    net = str(ipaddress.ip_network(subnet + ".0/24"))
    fwd, nat, mss = CHAINS["filter"][0], CHAINS["nat"][0], CHAINS["mangle"][0]
    return "\n".join([
        "*filter", ":%s - [0:0]" % fwd, ":%s - [0:0]" % INPUT_CHAIN,
        "-A %s -i %s -o %s -m state --state ESTABLISHED,RELATED -j ACCEPT" % (fwd, up, down),
        "-A %s -i %s -o %s -m state --state INVALID -j DROP" % (fwd, down, up),
        "-A %s -i %s -o %s -s %s -j ACCEPT" % (fwd, down, up, net),
        "-A %s -i %s -j DROP" % (fwd, down), "-A %s -o %s -j DROP" % (fwd, down),
        "-A %s -m state --state ESTABLISHED,RELATED -j ACCEPT" % INPUT_CHAIN,
        "-A %s -p udp --dport 67 -j ACCEPT" % INPUT_CHAIN, "-A %s -p udp --dport 53 -j ACCEPT" % INPUT_CHAIN,
        "-A %s -p tcp --dport 53 -j ACCEPT" % INPUT_CHAIN, "-A %s -p icmp -j ACCEPT" % INPUT_CHAIN,
        "-A %s -j DROP" % INPUT_CHAIN,
        "-I FORWARD 1 -j %s" % fwd, "-I INPUT 1 -i %s -j %s" % (down, INPUT_CHAIN), "COMMIT",
        "*nat", ":%s - [0:0]" % nat, "-A %s -s %s -o %s -j MASQUERADE" % (nat, net, up),
        "-I POSTROUTING 1 -j %s" % nat, "COMMIT",
        "*mangle", ":%s - [0:0]" % mss, "-A %s -p tcp --tcp-flags SYN SYN -j TCPMSS --clamp-mss-to-pmtu" % mss,
        "-I FORWARD 1 -j %s" % mss, "COMMIT", ""])


def firewall_teardown(down):
    """argv lists that remove every rule and chain firewall_restore() made, whatever is left of them. Each delete
    is repeated by the caller until it fails, so duplicated jumps from an older crash are removed too."""
    down = _iface(down)
    jumps = [["iptables-legacy", "-t", table, "-D", parent, "-j", chain] for table, (chain, parent) in CHAINS.items()]
    jumps.append(["iptables-legacy", "-t", "filter", "-D", "INPUT", "-i", down, "-j", INPUT_CHAIN])
    chains = [(table, chain) for table, (chain, _) in CHAINS.items()] + [("filter", INPUT_CHAIN)]
    flush = [["iptables-legacy", "-t", t, "-F", c] for t, c in chains]
    delete = [["iptables-legacy", "-t", t, "-X", c] for t, c in chains]
    return jumps, flush + delete


# --------------------------------------------------------------------------------------------------- leases
def devices(macs, leases):
    """Connected stations with the address and name dnsmasq leased them (stock: name, else "unknown")."""
    known = {}
    for line in leases.splitlines():
        fields = line.split()
        if len(fields) >= 4 and re.fullmatch(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}", fields[1].lower()):
            name = fields[3] if fields[3] != "*" else ""
            known[fields[1].lower()] = (fields[2], re.sub(r"[\x00-\x1f\x7f]", "", name)[:63])
    return [(mac,) + known.get(mac, ("", "")) for mac in sorted(macs)]


# -------------------------------------------------------------------------------------------- the sequence
class Failed(Exception):
    """Start refused or failed; .reason is one word from REASONS."""
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


REASONS = ("airplane", "no-sim", "no-data", "no-plan", "ipv6-only", "entitlement", "entitlement-unavailable", "radio", "access-point",
           "addresses", "busy", "invalid", "internal")
# why a running hotspot ended (status "reason" while off): stopped, idle (auto-off), entitlement /
# entitlement-unavailable (24 h re-check), no-internet (no upstream for NO_UPSTREAM_MS), failed (hostapd or dnsmasq
# died, the access point was disabled, an upstream change could not be routed)
AP_IFACE = "ap0"
SUPERVISOR = os.environ.get("FLIP_HOTSPOTD", "/usr/local/sbin/flip-hotspotd")    # tools/platform/hotspot-native
HELPER = os.environ.get("FLIP_HOTSPOT_HELPER", "/usr/local/sbin/flip-hotspot")  # this tool: its "stage" steps
MINUTE_MS = 60000                            # auto-off unit (minutes in the configuration)
NO_UPSTREAM_MS = 300000                      # stock TCL SoftApManager: off after 300000 ms with no network
                                             # ("Disable softap after 300000", mobile_hotspot_disabled_for_no_internet)


def deadlines(config, plan):
    """The supervisor's only timers, in ms (0 = none): auto-off with no device, the entitlement re-check (only
    for a checked carrier), and no upstream."""
    return [("auto_off_ms", config["auto_off"] * MINUTE_MS),
            ("recheck_ms", ENTITLEMENT_RECHECK_S * 1000 if plan["entitlement"] else 0),
            ("no_upstream_ms", NO_UPSTREAM_MS)]


IP_FORWARD = "/proc/sys/net/ipv4/ip_forward"
RUN_FILES = ("plan.json", "status.json", "hostapd.conf", "servers", "leases", "devices")


class Controller:
    """Start and stop. Every step that changes the machine is recorded in the journal BEFORE it is made, with
    what undoing it needs; a failure unwinds the journal in reverse; recover() undoes everything of every kind
    whether or not the journal survived (a crash, SIGKILL or power loss). The journal is only ever replaced whole
    (written and renamed in) and lives in /run with the volatile state it describes: a power loss clears both."""

    def __init__(self, system):
        self.sys = system

    # journal ------------------------------------------------------------------------------------------------
    def _journal(self):
        try:
            value = json.loads(self.sys.read("journal") or "{}")
            return value if isinstance(value, dict) else {}
        except ValueError:
            return {}

    def _note(self, **values):
        journal = self._journal()
        journal.update(values)
        self.sys.write("journal", json.dumps(journal, sort_keys=True))

    # staged start (flip-hotspotd runs: prepare, hostapd, services, dnsmasq, activate; teardown after any failure)
    def prepare(self, config):
        """Everything up to hostapd's configuration; returns the plan the later steps use. Starts from a clean
        machine (recover) and a fresh journal."""
        check_config(config)
        if not self.recover():
            raise Failed("busy")                 # an earlier run still owns something: its journal is never replaced
        self.sys.write("journal", "{}")
        if self.sys.airplane():
            raise Failed("airplane")             # stock TctSettings startTether: ignored in airplane mode
        modem = self.sys.modem()
        if modem.get("sim") != 1:
            raise Failed("no-sim")
        carrier = self.sys.carrier()
        if not carrier.get("operator"):
            raise Failed("no-sim")
        network = ACT_TO_NETWORK.get(modem.get("rat"))
        plan = upstream_plan(carrier, network)
        # the phone's own context first: entitlement is asked over it (stock: the default network)
        url = entitlement_url(self.sys.device(), carrier["operator"], carrier.get("operator_name", ""))
        roles = ["default"] + (["dun"] if plan["role"] == "dun" else [])
        bearers = {}
        for role in roles:
            if url is None and role == "default" and plan["role"] == "dun":
                continue
            already = self.sys.bearer_active(role)
            self._note(**{"bearer_" + role: "kept" if already else "ours"})
            bearer = self.sys.bearer_up(role, plan["profile"] if role == "dun" else None)
            if not bearer:
                # no-plan: the network said the line has no data (ESM #33, flip-data exit 3), not a passing failure
                raise Failed("no-plan" if self.sys.bearer_unsubscribed() else "no-data")
            bearers[role] = bearer
        if url:
            problem = entitlement_result(self.sys.http_status(bearers["default"]["interface"], url,
                                                              bearers["default"].get("dns", []), ENTITLEMENT_TIMEOUT_S))
            if problem:
                raise Failed(problem)
        upstream = bearers[plan["role"]]
        if not any(":" not in a for a in upstream.get("addresses", [])):
            raise Failed("ipv6-only")            # needs CLAT (464xlat), which this OS does not have yet
        subnet = choose_subnet(upstream.get("addresses", []))
        # the radio: station Wi-Fi off (stock: Wi-Fi and hotspot are exclusive), then AP mode
        station = self.sys.wifi_station()
        self._note(wifi_was_on=bool(station["on"]))
        if station["on"] and not self.sys.run(["flip-wifi", "down"]):
            raise Failed("radio")
        self._note(radio="ours")
        if not self.sys.radio_ap():
            raise Failed("radio")
        channel = choose_channel(station.get("neighbours", []))
        self._note(address=subnet)
        if not (self.sys.run(["ip", "-4", "addr", "replace", subnet + ".1/24", "dev", AP_IFACE]) and
                self.sys.run(["ip", "link", "set", "dev", AP_IFACE, "up"])):
            raise Failed("addresses")
        self.sys.write("hostapd.conf", hostapd_conf(config, AP_IFACE, self.sys.path("hostapd"), channel,
                                                    self.sys.country(carrier["operator"][:3])), secret=True)
        self.sys.reset_control()                 # no stale control socket: its appearance means this hostapd is up
        self._note(hostapd="ours")
        plan = {"subnet": subnet, "upstream": upstream, "role": plan["role"], "entitlement": url or "",
                "max_devices": config["max_devices"]}
        self.sys.write("plan.json", json.dumps(plan, sort_keys=True))
        return plan

    def services(self, plan):
        """dnsmasq's upstream servers; returns its argv (the supervisor starts it)."""
        upstream = plan["upstream"]
        self.sys.write("servers", servers_file(upstream.get("dns", []), upstream["interface"]))
        self._note(dnsmasq="ours")
        return dnsmasq_argv(AP_IFACE, plan["subnet"], plan["max_devices"], self.sys.path(""))

    def activate(self, plan):
        """Forwarding last: the hotspot is "on" only after this."""
        self.forwarding(plan["subnet"], plan["upstream"])
        self.sys.device_state("tether", True)        # stock DeviceStateMonitor tethering input (read by flip-rild)
        status = {"state": "on", "subnet": plan["subnet"], "upstream": plan["upstream"]["interface"],
                  "role": plan["role"], "entitlement": plan["entitlement"]}
        self.sys.write("status.json", json.dumps(status, sort_keys=True))
        return status

    def forwarding(self, subnet, upstream):
        """NAT and policy routing towards one upstream; also used when the upstream changes. The value of
        ip_forward to give back is the one from before the FIRST forwarding of this run, never our own "1"."""
        journal = self._journal()
        self._note(forwarding=subnet, ip_forward=journal["ip_forward"] if journal.get("ip_forward") in ("0", "1")
                   else self.sys.read_proc(IP_FORWARD) or "0")
        table = str(upstream["table"])
        ok = (self.sys.run(["iptables-legacy-restore", "--noflush"], firewall_restore(AP_IFACE, upstream["interface"], subnet))
              and self.sys.run(["ip", "-4", "rule", "add", "pref", str(RULE_PREF), "iif", AP_IFACE, "lookup", table])
              and self.sys.write_proc(IP_FORWARD, "1"))
        if not ok:
            raise Failed("addresses")

    def unforward(self):
        jumps, rest = firewall_teardown(AP_IFACE)
        for argv in jumps:
            for _ in range(16):
                if not self.sys.run(argv):
                    break
        for argv in rest:
            self.sys.run(argv)
        for _ in range(16):
            if not self.sys.run(["ip", "-4", "rule", "del", "pref", str(RULE_PREF)]):
                break

    # while it is on -----------------------------------------------------------------------------------------
    def reroute(self, plan, bearer):
        """The data context's state changed. Returns (upstream interface or "", changed). The same bearer as now
        changes nothing. Otherwise forwarding is removed first and rebuilt only towards a bearer with an IPv4
        address; a failure leaves it removed (fail closed) and raises. Without an upstream the access point stays
        (stock); the supervisor's no-internet deadline then runs."""
        status = json.loads(self.sys.read("status.json") or "{}")
        usable = bool(bearer and bearer.get("interface") and any(":" not in a for a in bearer.get("addresses", [])))
        keys = ("interface", "table", "addresses", "dns")
        if usable and status.get("upstream") and all(bearer.get(k) == plan["upstream"].get(k) for k in keys):
            return status["upstream"], False
        self.unforward()
        status["upstream"] = ""
        if usable:
            self.sys.write("servers", servers_file(bearer.get("dns", []), bearer["interface"]))
            try:
                self.forwarding(plan["subnet"], bearer)
            except Failed:
                self.unforward()
                raise
            status["upstream"] = bearer["interface"]
            self.sys.write("plan.json", json.dumps(dict(plan, upstream=bearer), sort_keys=True))
        self.sys.write("status.json", json.dumps(status, sort_keys=True))
        return status["upstream"], True

    def recheck(self):
        """The 24 h entitlement re-check over the default context: None, or the reason to stop."""
        status = json.loads(self.sys.read("status.json") or "{}")
        bearer = self.sys.bearer_state("default")
        if not bearer:
            return "entitlement-unavailable"
        return entitlement_result(self.sys.http_status(bearer["interface"], status.get("entitlement", ""),
                                                       bearer.get("dns", []), ENTITLEMENT_TIMEOUT_S))

    def reconfigure(self, config):
        """A settings change while on: hostapd's configuration again, on the same channel and country (the
        supervisor restarts hostapd; stock disconnects every device)."""
        conf = self.sys.read("hostapd.conf")
        channel = re.search(r"^channel=([0-9]+)$", conf, re.M)
        country = re.search(r"^country_code=([A-Z]{2})$", conf, re.M)
        if not channel:
            raise Failed("internal")
        self.sys.write("hostapd.conf", hostapd_conf(config, AP_IFACE, self.sys.path("hostapd"), int(channel.group(1)),
                                                    country.group(1).lower() if country else None), secret=True)
        self.sys.reset_control()

    # stop / recover -----------------------------------------------------------------------------------------
    def recover(self, wifi=True):
        """Idempotent: safe at boot, after a crash, twice in a row, and with no hotspot at all. First the commands
        of a step whose supervisor was killed (nothing may still change the machine behind this), then everything
        else. True when nothing is left. Otherwise False, and the journal keeps exactly what is still owned (a
        refused release of our context, a failed ip_forward restore; everything when a step command would not
        end), so the next recover (stop, start, boot) retries that and nothing else."""
        journal = self._journal()
        reclaimed = self.sys.reclaim_steps()
        owed = {}
        self.sys.stop("dnsmasq")
        self.sys.stop("hostapd")
        self.unforward()
        if journal.get("ip_forward") in ("0", "1") and not self.sys.write_proc(IP_FORWARD, journal["ip_forward"]):
            owed["ip_forward"] = journal["ip_forward"]
        if journal.get("radio") == "ours" or self.sys.iface_exists(AP_IFACE):
            self.sys.run(["ip", "-4", "addr", "flush", "dev", AP_IFACE])
            if not self.sys.radio_off():
                owed["radio"] = "ours"
        for role in ("dun", "default"):
            if journal.get("bearer_" + role) == "ours":
                if not self.sys.bearer_down(role):
                    owed["bearer_" + role] = "ours"
        if wifi and journal.get("wifi_was_on"):
            self.sys.run(["flip-wifi", "reconnect"])      # once: a failure leaves Wi-Fi off (never repeated by a retry)
        self.sys.device_state("tether", False)
        if not reclaimed:
            owed = dict(journal, **owed)                  # a live step command may still bring something up
            owed.pop("wifi_was_on", None)
        self.sys.remove(RUN_FILES)
        if owed:
            self.sys.write("journal", json.dumps(owed, sort_keys=True))
        else:
            self.sys.remove(["journal"])
        return reclaimed and not owed

    def stop(self, wifi=True):
        return self.recover(wifi=wifi)


# ----------------------------------------------------------------------------------------------- reporting
def status_lines(state, config, reason, macs, leases):
    rows = devices(macs, leases) if state == "on" else []
    clean = config["ssid"].replace("\t", " ")
    lines = ["state\t" + state, "reason\t" + (reason or "-"), "ssid\t" + clean, "security\t" + config["security"],
             "password\t" + config["password"], "max_devices\t%d" % config["max_devices"],
             "auto_off\t%d" % config["auto_off"], "devices\t%d" % len(rows)]
    lines += ["device\t%s\t%s\t%s" % row for row in rows]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------- DNS + HTTP over one interface
def dns_query(name, ident):
    """A DNS A query (RFC 1035) for the entitlement host."""
    labels = b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.rstrip(".").split("."))
    return struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0) + labels + b"\0" + struct.pack(">HH", 1, 1)


def dns_answers(packet, ident):
    """IPv4 addresses in a DNS answer to dns_query(ident); [] for anything malformed or not an answer."""
    try:
        got, flags, questions, answers = struct.unpack(">HHHH", packet[:8])
        if got != ident or not flags & 0x8000 or flags & 0x000f:
            return []
        offset = 12

        def skip(offset):
            while True:
                length = packet[offset]
                if length & 0xc0 == 0xc0:
                    return offset + 2
                if length == 0:
                    return offset + 1
                offset += 1 + length
        for _ in range(questions):
            offset = skip(offset) + 4
        found = []
        for _ in range(answers):
            offset = skip(offset)
            kind, klass, _, size = struct.unpack(">HHIH", packet[offset:offset + 10])
            offset += 10
            if offset + size > len(packet):
                return []
            if kind == 1 and klass == 1 and size == 4:
                found.append(socket.inet_ntoa(packet[offset:offset + 4]))
            offset += size
        return found
    except (IndexError, struct.error, OSError):
        return []


def http_status_line(response_head):
    found = re.match(rb"HTTP/1\.[01] ([0-9]{3}) ", response_head)
    return int(found.group(1)) if found else None


def _bound(kind, iface, timeout):
    sock = socket.socket(socket.AF_INET, kind)
    sock.settimeout(timeout)
    if iface:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, iface.encode() + b"\0")
    return sock


def http_get_status(iface, url, dns, timeout, port=80):
    """Status of a plain GET with every packet bound to iface (resolver included). None: no answer."""
    found = re.fullmatch(r"http://([A-Za-z0-9.-]+)(/[!-~]*)?", url)
    if not found:
        return None
    host, path = found.group(1), found.group(2) or "/"
    address = host if re.fullmatch(r"[0-9.]+", host) else None
    for server in dns if address is None else []:
        if ":" in server:
            continue
        ident = secrets.randbelow(65536)
        try:
            with _bound(socket.SOCK_DGRAM, iface, timeout) as udp:
                udp.sendto(dns_query(host, ident), (server, 53))
                answers = dns_answers(udp.recv(1500), ident)
        except OSError:
            continue
        if answers:
            address = answers[0]
            break
    if address is None:
        return None
    try:
        with _bound(socket.SOCK_STREAM, iface, timeout) as tcp:
            tcp.connect((address, port))
            tcp.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\nUser-Agent: Dalvik/2.1.0\r\n\r\n"
                         % (path, host)).encode("ascii"))
            return http_status_line(tcp.recv(256))
    except OSError:
        return None


# ---------------------------------------------------------------------------------------------- the machine
class LinuxSystem:
    """Every effect on the phone. Not exercised on the host beyond what the CLI tests reach (files only)."""
    WMT = "/dev/wmtWifi"

    def __init__(self, run=None, etc=None):
        self.run_dir = Path(run or os.environ.get("FLIP_HOTSPOT_RUN", "/run/flip-hotspot"))
        self.etc = Path(etc or os.environ.get("FLIP_HOTSPOT_ETC", "/etc/flip"))
        self.run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    def path(self, name):
        return str(self.run_dir / name) if name else str(self.run_dir)

    def read(self, name):
        try:
            return (self.run_dir / name).read_text()
        except OSError:
            return ""

    def write(self, name, text, secret=False):
        """Whole or not at all (the shared durable writer: staged, synced, renamed in): a crash at any point leaves
        the previous content or the new one, never a part. Every run file is 0600."""
        import flip_atomic
        flip_atomic.write_bytes(self.run_dir / name, text.encode())

    def remove(self, names):
        for name in names:
            try:
                (self.run_dir / name).unlink()
            except FileNotFoundError:
                pass

    def read_proc(self, path):
        try:
            return Path(path).read_text().strip()
        except OSError:
            return ""

    def write_proc(self, path, value):
        try:
            Path(path).write_text(value + "\n")
            return True
        except OSError:
            return False

    def run(self, argv, input=None, timeout=60):
        """FLIP_HOTSPOT_INTERNAL tells flip-wifi the call is the hotspot's own (its user-facing up/reconnect stop
        a running hotspot first: stock Wi-Fi and hotspot are exclusive; see DESIGN.md)."""
        import subprocess
        try:
            return subprocess.run(argv, input=input, capture_output=True, text=True, timeout=timeout,
                                  env=dict(os.environ, FLIP_HOTSPOT_INTERNAL="1")).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def _pid(self, name):
        """The pid in <name>.pid, only while it is still that program (a reused pid is never signalled)."""
        try:
            pid = int(self.read(name + ".pid"))
            if name == "supervisor":
                return pid if b"hotspot" in Path("/proc/%d/cmdline" % pid).read_bytes() else None
            return pid if Path("/proc/%d/comm" % pid).read_text().strip() == name else None
        except (OSError, ValueError):
            return None

    def stop(self, name):
        pid = self._pid(name)
        if pid:
            _terminate(lambda which: os.kill(pid, which), lambda: self._pid(name) == pid)
        self.remove([name + ".pid"])

    def reclaim_steps(self):
        """End what is left of a step whose supervisor died. flip-hotspotd gives every step its own process
        group and records it as step-<group>.sid (holding the supervisor's session) before the step can start
        anything; it drops the record when the step ends by itself. A record still here is a step that was
        killed, stopped or cut off by a SIGKILLed supervisor: its group gets TERM, then KILL, as the supervisor's
        own stop does. Only while a live member is verifiably in the recorded session (a process group never
        spans sessions, so a reused number is never signalled), and never our own group (a step that recovers).
        True when nothing of any recorded group is left; a record whose group would not end is kept."""
        clean = True
        for record in self.run_dir.glob("step-*.sid"):
            try:
                group, session = int(record.name[5:-4]), int(self.read(record.name))
            except ValueError:
                group = session = 0
            if group == os.getpgrp():
                continue
            if group > 1 and session > 1 and not _terminate(lambda which: os.killpg(group, which),
                                                             lambda: _group_alive(group, session)):
                clean = False
                continue
            self.remove([record.name])
        return clean

    def signal(self, name, which):
        import signal
        pid = self._pid(name)
        if pid:
            os.kill(pid, getattr(signal, "SIG" + which))

    def reset_control(self):
        """hostapd's control directory exists and holds no socket of an earlier run."""
        os.makedirs(self.path("hostapd"), mode=0o700, exist_ok=True)
        try:
            os.unlink(os.path.join(self.path("hostapd"), AP_IFACE))
        except FileNotFoundError:
            pass

    def device_state(self, key, on):
        """The shared device-state input (build/tools/flip-device-state.h): one "0\n"/"1\n" file, renamed in."""
        directory = Path(os.environ.get("FLIP_DEVICE_DIR", "/run/flip-device"))
        try:
            directory.mkdir(mode=0o700, exist_ok=True)
            temporary = directory / (".%s-%d" % (key, os.getpid()))
            temporary.write_text("1\n" if on else "0\n")
            temporary.chmod(0o640)            # the RIL's bridge reads it as radio (docs/platform/privileges.md)
            os.replace(temporary, directory / key)
        except OSError:
            pass

    def supervise(self):
        """Start the native supervisor and return its first word: "ok" once the hotspot is on, else why not
        (after its teardown); "" when it died without a word, so without its teardown. It owns hostapd and dnsmasq,
        runs the "stage" steps of this tool and outlives this call: its own session, no pipe of the caller (a UI
        job would otherwise not finish while the hotspot is on)."""
        import subprocess
        read_end, write_end = os.pipe()
        try:
            child = subprocess.Popen([SUPERVISOR, "--report-fd", str(write_end)], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, pass_fds=(write_end,),
                                     start_new_session=True,
                                     env=dict(os.environ, FLIP_HOTSPOT_RUN=str(self.run_dir), FLIP_HOTSPOT_HELPER=HELPER))
        except OSError:
            os.close(read_end)
            os.close(write_end)
            return "internal"
        os.close(write_end)
        with os.fdopen(read_end) as answer:
            word = answer.readline().strip()
        if word != "ok":
            child.wait()                                   # it reports a failure only after its teardown
        else:
            child.returncode = 0                           # it lives on; init reaps it
        return word

    def iface_exists(self, name):
        return os.path.exists("/sys/class/net/" + name)

    def modem(self):
        try:
            _, sim, reg, rat, _ = Path("/run/flip-modem.sock.status").read_text().split()[:5]
            return {"sim": int(sim), "reg": int(reg), "rat": int(rat)}
        except (OSError, ValueError):
            return {}

    def carrier(self):
        try:
            carrier = json.loads(Path("/etc/flip/carrier.json").read_text())
        except (OSError, ValueError):
            return {}
        try:
            bundle = json.loads(Path("/run/flip/carrier-config.json").read_text())
            carrier["operator_name"] = bundle.get("tct_carrier_name_string") or bundle.get("carrier_name_string") or ""
        except (OSError, ValueError, AttributeError):
            carrier["operator_name"] = ""
        return carrier

    def device(self):
        return flip_device.device()                 # stock Build.DEVICE of this phone's family

    def country(self, mcc):
        for table in ("/usr/share/flip/mcc_iso.h", str(Path(__file__).resolve().parents[2] / "telephony/nitz/mcc_iso.h")):
            try:
                found = re.search(r"\{%s, \"([a-z]{2})\"\}" % int(mcc), Path(table).read_text())
                return found.group(1) if found else None
            except (OSError, ValueError):
                continue
        return None

    def wifi_station(self):
        import subprocess
        def comm(path):
            try:
                return path.read_text().strip()
            except OSError:                          # the process ended while we looked
                return ""
        on = any(comm(p) == "wpa_supplicant" for p in Path("/proc").glob("[0-9]*/comm"))
        neighbours = []
        if on:
            try:
                dump = subprocess.run(["iw", "dev", "wlan0", "scan", "dump"], capture_output=True, text=True, timeout=5).stdout
            except (OSError, subprocess.TimeoutExpired):
                dump = ""
            frequency = None
            for line in dump.splitlines():
                found = re.match(r"\s*freq: ([0-9]+)", line)
                if found:
                    frequency = int(found.group(1))
                found = re.match(r"\s*signal: (-?[0-9.]+) dBm", line)
                if found and frequency and 2412 <= frequency <= 2472:
                    neighbours.append(((frequency - 2407) // 5, float(found.group(1))))
        return {"on": on, "neighbours": neighbours}

    def radio_ap(self):
        """flip-wifi up loads and powers the driver (station wlan0); "AP" to /dev/wmtWifi then registers ap0
        (stock libwifi-hal wifi_change_fw_path -> wmt_chrdev_wifi WIFI_write 'A' -> p2pSetMode(1) -> "ap%d")."""
        import time
        if not self.run(["flip-wifi", "up"], timeout=90):
            return False
        try:
            with open(self.WMT, "w") as device:
                device.write("AP")
        except OSError:
            return False
        for _ in range(100):
            if self.iface_exists(AP_IFACE):
                return True
            time.sleep(0.1)
        return False

    def radio_off(self):
        return self.run(["flip-wifi", "down"])

    def bearer_active(self, role):
        return self.bearer_state(role) is not None

    def bearer_path(self, role):
        """The data context's state file; flip-hotspotd watches it for upstream changes."""
        return "/run/flip-data-%s.json" % role

    def bearer_state(self, role):
        try:
            state = json.loads(Path(self.bearer_path(role)).read_text())
            return state if state.get("interface") else None
        except (OSError, ValueError, AttributeError):
            return None

    def airplane(self):
        """The saved airplane-mode choice (flip-flight; stock Settings.Global airplane_mode_on)."""
        try:
            return (self.etc / "flight_mode").read_text().strip() == "1"
        except OSError:
            return False

    def bearer_up(self, role, profile):
        """The phone's own context ("default"), or the tethering context ("dun") on the APN this tool chose for the
        current network type, handed to flip-data on stdin (data_connection.up)."""
        import subprocess
        argv, given = ["flip-data", "up", role], None
        if role == "dun":
            argv, given = argv + ["--stdin"], json.dumps(profile or {})
        self.unsubscribed = False
        try:
            done = subprocess.run(argv, input=given, capture_output=True, text=True, timeout=160)
            self.unsubscribed = done.returncode == 3
            return json.loads(done.stdout) if done.returncode == 0 else None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None

    def bearer_unsubscribed(self):
        """The last bearer_up was refused because the line has no data (flip-data exit 3)."""
        return getattr(self, "unsubscribed", False)

    def bearer_down(self, role):
        return self.run(["flip-data", "down", role], timeout=60)

    def http_status(self, iface, url, dns, timeout):
        return http_get_status(iface, url, dns, timeout)

    # configuration (persistent, durable: the shared atomic writer) ---------------------------------------------
    def load_config(self):
        try:
            return check_config(json.loads((self.etc / "hotspot.json").read_text()))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            raise Invalid("config")

    def save_config(self, config):
        import flip_atomic
        flip_atomic.write_bytes(self.etc / "hotspot.json", (json.dumps(check_config(config), sort_keys=True) + "\n").encode())


def _terminate(send, running):
    """TERM, then KILL after flip-hotspotd's grace (STOP_GRACE_MS 3 s, KILL_WAIT_MS 2 s). True once it is gone."""
    import signal
    import time
    for which, grace in ((signal.SIGTERM, 3.0), (signal.SIGKILL, 2.0)):
        if not running():
            return True
        try:
            send(which)
        except ProcessLookupError:
            pass
        end = time.monotonic() + grace
        while running() and time.monotonic() < end:
            time.sleep(0.05)
    return not running()


def _group_alive(group, session):
    """A live (not zombie) process is in this process group of this session."""
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
            if fields[0] != "Z" and int(fields[2]) == group and int(fields[3]) == session:
                return True
        except (OSError, IndexError, ValueError):
            continue
    return False


# ------------------------------------------------------------------------------------------------------- CLI
def _lock(system, name):
    import fcntl
    handle = open(system.path(name + ".lock"), "a")
    fcntl.flock(handle, fcntl.LOCK_EX)
    return handle


def _daemon_alive(system):
    """The supervisor holds supervisor.lock (exclusive) for its whole life: a held lock is a live hotspot. Tested
    shared, as flip-settings-info does, so readers never exclude each other; a supervisor that meets a reader's
    test retries (flip-hotspotd LOCK_TRIES)."""
    import fcntl
    try:
        handle = open(system.path("supervisor.lock"), "a")
    except OSError:
        return False
    try:
        fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except OSError:
        return True
    finally:
        handle.close()


STOP_WAIT_S = 120                            # a supervisor's teardown (flip-wifi reconnect, contexts) fits in this


def _wait_gone(system, seconds):
    """True once the supervisor has released supervisor.lock (a blocking lock: no polling), False after seconds."""
    import fcntl
    import signal

    def expired(*unused):
        raise TimeoutError
    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(seconds)
    try:
        with open(system.path("supervisor.lock"), "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
        return True
    except TimeoutError:
        return False
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def _config(system):
    """The saved configuration; created with stock-style defaults the first time. A file that is not a valid
    configuration (only possible by editing it by hand: every write is atomic) is replaced by new defaults."""
    try:
        config = system.load_config()
    except Invalid:
        config = None
    if config is None:
        config = default_config()
        system.save_config(config)
    return config


def _stage(system, controller, step):
    """One step for flip-hotspotd, which owns hostapd and dnsmasq. Only its own child may run one (it holds
    supervisor.lock); anyone else is refused before anything is read or changed. Output: key<TAB>value lines;
    exit 1 with one word. Steps: prepare, services, activate (start); upstream, recheck, reconfigure (while on);
    teardown (the end, after any failure too)."""
    if not _daemon_alive(system) or os.getppid() != system._pid("supervisor"):
        print("refused")
        return 1
    out = []
    try:
        plan = json.loads(system.read("plan.json") or "{}") if step != "prepare" else None
        if step == "prepare":
            with _lock(system, "config"):
                config = _config(system)
            plan = controller.prepare(config)
            out = [("hostapd_conf", system.path("hostapd.conf")), ("ctrl", os.path.join(system.path("hostapd"), AP_IFACE)),
                   ("upstream_state", system.bearer_path(plan["role"]))] + deadlines(config, plan)
        elif step == "services" and plan:
            out = [("arg", value) for value in controller.services(plan)]
        elif step == "activate" and plan:
            controller.activate(plan)
        elif step == "upstream" and plan:
            upstream, changed = controller.reroute(plan, system.bearer_state(plan["role"]))
            out = [("upstream", upstream), ("changed", int(changed))]
        elif step == "recheck" and plan:
            problem = controller.recheck()
            if problem:
                raise Failed(problem)
        elif step == "reconfigure" and plan:
            with _lock(system, "config"):
                try:
                    config = system.load_config()
                except Invalid:
                    config = None
            if config is None:
                raise Failed("invalid")                     # only by hand: every write is checked; nothing changes
            controller.reconfigure(config)
            out = deadlines(config, plan)[:1]
        elif step == "teardown":
            if not controller.stop():
                raise Failed("busy")                        # kept in the journal for the next recover
        else:
            print("internal")
            return 1
    except Failed as failure:
        print(failure.reason)
        return 1
    except Exception:
        print("internal")
        return 1
    if any("\n" in str(value) or "\t" in str(value) for _, value in out):
        print("internal")
        return 1
    sys.stdout.write("".join("%s\t%s\n" % pair for pair in out))
    return 0


def _recovered(system, controller):
    """recover/stop: exit 0 when nothing is left; else "busy", and what is still owned (kept for the next
    recover) on stderr, which the boot script logs."""
    if controller.recover():
        return 0
    print("busy")
    print("flip-hotspot: not given back yet: %s" % (system.read("journal").strip() or "a step's commands"),
          file=sys.stderr)
    return 1


def main(argv, system=None, stdin=sys.stdin):
    system = system or LinuxSystem()
    controller = Controller(system)
    if not argv:
        print("usage: flip-hotspot status|start|stop|recover|set ...", file=sys.stderr)
        return 2
    command = argv[0]
    if command == "status" and len(argv) == 1:
        with _lock(system, "config"):
            config = _config(system)
        alive = _daemon_alive(system)
        state = json.loads(system.read("status.json") or "{}").get("state", "starting") if alive else "off"
        macs = [m for m in system.read("devices").split() if re.fullmatch(r"[0-9a-f:]{17}", m)]
        sys.stdout.write(status_lines(state, config, system.read("last-reason").strip(), macs, system.read("leases")))
        return 0
    if command == "set" and len(argv) in (2, 3):
        secret = argv[1] in ("name", "password")           # these come on stdin, never as an argument
        if len(argv) != (2 if secret else 3):
            print("usage: flip-hotspot set name|password (value on stdin) | set KEY VALUE", file=sys.stderr)
            return 2
        value = stdin.readline().rstrip("\n") if secret else argv[2]
        with _lock(system, "config"):
            try:
                config = apply_setting(_config(system), argv[1], value)
            except Invalid:
                print("invalid")
                return 1
            system.save_config(config)
        if _daemon_alive(system):
            system.signal("supervisor", "HUP")
        return 0
    if command == "recover" and len(argv) == 1:
        with _lock(system, "start"):
            if _daemon_alive(system):
                print("busy")
                return 1
            return _recovered(system, controller)
    if command == "stop" and len(argv) == 1:
        with _lock(system, "start"):
            if _daemon_alive(system):
                system.signal("supervisor", "TERM")
                if not _wait_gone(system, STOP_WAIT_S):
                    print("busy")           # still tearing down (or hung): what it owns is not touched from here
                    return 1
            return _recovered(system, controller)       # replays anything a crashed supervisor left
    if command == "stage" and len(argv) == 2:
        return _stage(system, controller, argv[1])
    if command == "start" and len(argv) == 1:
        with _lock(system, "start"):
            if _daemon_alive(system):
                return 0
            with _lock(system, "config"):
                _config(system)                                 # created now: the supervisor's prepare reads it
            system.remove(["last-reason"])
            sys.stdout.flush()
            word = system.supervise()
            if not word and not _daemon_alive(system):
                controller.recover()                            # it died without its teardown: replay it here
        if word != "ok":
            word = word if word in REASONS else "internal"
            system.write("last-reason", word + "\n")          # status shows why, until the next start
            print(word)
            return 1
        return 0
    print("usage: flip-hotspot status|start|stop|recover|set ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
