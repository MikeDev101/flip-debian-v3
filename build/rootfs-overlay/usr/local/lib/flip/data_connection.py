"""Native RIL data contexts with routing confined to explicitly bound sockets."""
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

import flip_run

MODEM_SOCKET = "/run/flip-modem.sock"
# The contexts this phone brings up itself: its internet ("default"), MMS, and the carrier's tethering APN ("dun",
# only for the hotspot, on the APN flip-hotspot chose from the carrier's APN rows for the current network type).
ROLES = ("default", "mms", "dun")
APN_TYPE_BITS = {"default":17,"mms":2,"supl":4,"dun":8,"hipri":16,"fota":32,
                 "ims":64,"cbs":128,"ia":256,"emergency":512,"mcx":1024,"xcap":2048,"*":255}


def profile_type_mask(profile, fallback="default"):
    """The stock ApnSetting bitmap, shared by setup and bulk synchronization."""
    mask=0
    for name in profile.get("type",fallback).split(","):
        mask |= APN_TYPE_BITS.get(name.strip().lower(),0)
    return mask


class NoProfile(RuntimeError):
    """The inserted SIM has no profile for the role: nothing to retry until the carrier selection changes."""


class DataCallFailure(RuntimeError):
    """Modem cause/retry are retained privately; never echo arbitrary peer text."""
    def __init__(self, cause=None, retry_ms=None, ril_error=None):
        super().__init__("Mobile network rejected the data connection")
        self.cause, self.retry_ms, self.ril_error = cause, retry_ms, ril_error
        self.never_retry = retry_ms == 2147483647


def response(raw):
    lines = raw.decode("utf-8", "replace").strip().splitlines()
    if not lines:
        raise RuntimeError("Mobile network returned no response")
    result = None
    if lines[0].startswith("["):
        try:
            result = json.loads(lines[0])
        except ValueError:
            raise RuntimeError("Malformed mobile network response") from None
        if not isinstance(result, list) or not all(isinstance(row, dict) for row in result):
            raise RuntimeError("Malformed mobile network result")
    if lines[-1] == "OK":
        return result
    error = re.fullmatch(r"ERROR data connection (-?[0-9]{1,10})", lines[-1])
    if error:
        ril_error = int(error[1])
        if not -2147483648 <= ril_error <= 2147483647:
            raise RuntimeError("Invalid mobile network error")
        cause = retry = None
        if result is not None:
            if len(result) != 1:
                raise RuntimeError("Malformed failed mobile network result")
            cause, retry = result[0].get("status"), result[0].get("retry")
            if (type(cause) is not int or cause == 0 or not -2147483648 <= cause <= 2147483647 or
                    type(retry) is not int or not -1 <= retry <= 2147483647 or cause != ril_error):
                raise RuntimeError("Inconsistent mobile network failure")
        raise DataCallFailure(cause, retry, ril_error)
    raise RuntimeError("Mobile network request failed")


def request(command, timeout=150):
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(timeout)
        connection.connect(MODEM_SOCKET)
        connection.sendall(command.encode("ascii") + b"\n")
        connection.shutdown(socket.SHUT_WR)
        result = bytearray()
        while chunk := connection.recv(4096):
            result.extend(chunk)
            if len(result) > 1024 * 1024:
                raise RuntimeError("Unexpected mobile network response")
    return response(result)


def identity():
    pid = int(Path("/run/flip-modem.sock.status").read_text().split()[0])
    if Path(f"/proc/{pid}/comm").read_text().strip() != "flip-rild":
        raise RuntimeError("Cellular radio is not ready")
    return f"{pid}:{Path(f'/proc/{pid}/stat').read_text().split()[21]}"


def profile_fields(profile):
    """Shared stock APN/protocol/auth fields for setup, bulk and initial attach."""
    protocol = profile.get("protocol", "IP")
    roaming = profile.get("roaming_protocol", protocol)
    if protocol not in ("IP", "IPV6", "IPV4V6") or roaming not in ("IP", "IPV6", "IPV4V6"):
        raise ValueError("Unsupported carrier data protocol")
    user=profile.get("user","");auth=int(profile.get("authtype",-1))
    if auth==-1:auth=3 if user else 0
    if not 0<=auth<=3:raise ValueError("Invalid carrier authentication")
    values=[profile.get("apn",""),protocol,roaming,str(auth),user,profile.get("password","")]
    if any(not isinstance(v,str) or len(v.encode())>255 or any(ord(c)<32 or ord(c)==127 for c in v) for v in values):
        raise ValueError("Invalid carrier profile field")
    return values


def profile_arguments(profile, role):
    if role not in ROLES:
        raise ValueError("Invalid data profile")
    apn,protocol,roaming,auth,user,password=profile_fields(profile)
    persistent=str(profile.get("modem_cognitive","false")).lower() in ("true","1")
    # DcTracker.setupData: nonpersistent profiles ALWAYS use -1. For a
    # persistent zero ID, MtkDcTracker.getApnProfileID supplies the role ID
    # (default 0, dun 1 = RILConstants.DATA_PROFILE_TETHERED, mms 1001).
    profile_id=int(profile.get("profile_id",0)) if persistent else -1
    if persistent and profile_id==0:profile_id={"mms":1001,"dun":1}.get(role,0)
    if not -1<=profile_id<=2147483647:
        raise ValueError("Invalid carrier profile")
    values = ["16", str(profile_id), apn, user, password,
              auth, protocol, roaming, str(profile_type_mask(profile,role)),
              "0", "1" if persistent else "0",
              str(int(profile.get("mtu", 0))), "", "", "0", "1"]
    if any(not isinstance(v, str) or len(v.encode()) > 254 or any(c in v for c in "\r\n\0") for v in values):
        raise ValueError("Invalid carrier data profile")
    return values


def radio_readable(path, text):
    """TEXT published at PATH as root's file (flip_run.write: never through a link or another user's entry in /run),
    readable by the radio user's group: flip-mobiled and the RIL's bridge read these as stock's radio (1001)."""
    root = os.geteuid() == 0
    flip_run.write(path, text, 0o640 if root else 0o600, group=1001 if root else None)


def atomic_json(path, value):
    radio_readable(path, json.dumps(value) + "\n")


def run_ip(*args, check=True):
    return subprocess.run(["ip", *map(str, args)], capture_output=True, text=True, check=check)


def words(value):
    return value.split() if isinstance(value, str) else list(value or [])


# Router advertisements of a cellular link route only sockets bound to it (stock netd's accept_ra_rt_table):
# set at boot for every link, asserted again here for the context's link before its routes are installed.
CELLULAR_IPV6 = os.environ.get("FLIP_CELLULAR_IPV6", "/usr/local/sbin/flip-cellular-ipv6")


def cellular_ipv6(interface):
    subprocess.run([CELLULAR_IPV6, interface], capture_output=True, text=True, check=True)


# Both families, whatever the context had: the roles sharing a context can differ (only the internet role routes
# IPv6 learned from a link-local address), and deleting what is not there changes nothing.
FAMILIES = ("-4", "-6")


def release_main(result):
    """The internet role's own part of a context: its main-table default route and its name servers."""
    if result.get("main_metric"):
        for prefix in FAMILIES:
            run_ip(prefix, "route", "del", "default", "dev", result["interface"], "metric", result["main_metric"], check=False)
        withdraw_dns()


def clear_routes(result, shared=False):
    """shared: another role still uses the context, so its bound-socket table and rule stay."""
    if not shared:
        for prefix in FAMILIES:
            run_ip(prefix, "rule", "del", "pref", result["priority"], "oif", result["interface"], "lookup", result["table"], check=False)
            run_ip(prefix, "route", "flush", "table", result["table"], check=False)
    release_main(result)


# Name servers of the internet context while it is the phone's route. Wi-Fi's dhcpcd owns the file while Wi-Fi
# has an address (it rewrites it on every lease); this module writes it only when no other default route exists,
# and takes back only what it wrote (first line RESOLV_MARK).
RESOLV = Path(os.environ.get("FLIP_RESOLV_CONF", "/etc/resolv.conf"))
RESOLV_MARK = "# flip-data default\n"


def other_default_route():
    """A default route in the main table through anything but a cellular interface (Wi-Fi, USB, ...)."""
    for prefix in ("-4", "-6"):
        listed = run_ip(prefix, "route", "show", "default", check=False).stdout or ""
        for line in listed.splitlines():
            match = re.search(r"\bdev (\S+)", line)
            if match and not re.fullmatch(r"ccmni\d{1,2}", match.group(1)):
                return True
    return False


def _resolv_is_ours():
    try:
        with open(RESOLV) as file:
            return file.readline() == RESOLV_MARK
    except OSError:
        return False


def publish_dns(result):
    """Returns True when the context's servers are now the phone's."""
    if other_default_route():
        return False
    servers = [x for x in result.get("dns", []) if ":" not in x][:2] + [x for x in result.get("dns", []) if ":" in x][:1]
    text = RESOLV_MARK + "".join(f"nameserver {x}\n" for x in servers)
    try:
        with open(RESOLV) as file:
            if file.read() == text:
                return True
    except OSError:
        pass
    temporary = Path(str(RESOLV) + f".{os.getpid()}.tmp")
    with open(temporary, "w") as file:
        file.write(text)
    os.chmod(temporary, 0o644)
    os.replace(temporary, RESOLV)
    return True


def withdraw_dns():
    if _resolv_is_ours():
        temporary = Path(str(RESOLV) + f".{os.getpid()}.tmp")
        with open(temporary, "w") as file:
            file.write(RESOLV_MARK)
        os.chmod(temporary, 0o644)
        os.replace(temporary, RESOLV)


# The phone's internet context ("default") is also the main table's fallback route: behind Wi-Fi's (dhcpcd
# installs metric 0). The cellular links' own router advertisements never reach main (flip-cellular-ipv6), so this
# route is the only cellular one there.
MAIN_METRIC = 600


def _configure(result, main=False):
    interface = result.get("interface", "")
    if not re.fullmatch(r"ccmni\d{1,2}", interface):
        raise RuntimeError("Unexpected cellular interface")
    if result.get("status") != 0 or result.get("active") not in (1, 2):
        raise RuntimeError("Cellular connection did not become active")
    addresses, link_local = [], False
    for value in words(result.get("addresses")):
        if "/" not in value:
            value += "/64" if ":" in value else "/32"
        address = ipaddress.ip_interface(value)
        if address.version == 6 and address.ip.is_link_local:
            link_local = True
        elif not address.ip.is_unspecified and not address.ip.is_link_local:
            addresses.append(address)
    if not addresses:
        raise RuntimeError("Mobile network has not assigned an address")
    index = socket.if_nametoindex(interface)
    table, priority = 30000 + index, 20000 + index
    cellular_ipv6(interface)            # before the link carries anything: its router advertisements stay off main
    run_ip("link", "set", "dev", interface, "up")
    mtu = int(result.get("mtu", 0))
    if 1280 <= mtu <= 9000:
        run_ip("link", "set", "dev", interface, "mtu", mtu)
    families = set()
    for address in addresses:
        prefix = ("-6",) if address.version == 6 else ("-4",)
        run_ip(*prefix, "addr", "replace", str(address), "dev", interface,
               *(("nodad",) if address.version == 6 else ()))
        families.add(address.version)
    if main and link_local:
        # The modem reported the internet context's IPv6 only as a link-local address: its global address comes
        # from the link's router advertisement (SLAAC), which no longer routes main, so this context's own route
        # carries its IPv6, with the link's SLAAC address as source (use_oif_addrs_only). MMS and tethering keep
        # IPv4 only there, as before.
        families.add(6)
    gateways = [ipaddress.ip_address(x) for x in words(result.get("gateways"))]
    for version in families:
        prefix = ("-6",) if version == 6 else ("-4",)
        gateway = next((g for g in gateways if g.version == version and not g.is_unspecified), None)
        route = [*prefix, "route", "replace", "default", "table", str(table)]
        # CCMNI is a raw-IP link. MTK reports the local IPv4 address as
        # the gateway for some networks; it is not a routable nexthop.
        if gateway and any(gateway == a.ip for a in addresses):
            gateway = None
        if gateway:
            route += ["via", str(gateway)]
        route += ["dev", interface]
        if gateway:
            route += ["onlink"]
        # The source is this context's address. The link can still carry an address of an earlier context (release
        # keeps the link's addresses: the vendor owns state there), which source selection would otherwise prefer.
        source = next((a.ip for a in addresses if a.version == version), None)
        if source is not None:
            route += ["src", str(source)]
        run_ip(*route)
        # The oif selector applies to SO_BINDTODEVICE sockets only; Wi-Fi's
        # default route and every ordinary application stay untouched.
        run_ip(*prefix, "rule", "del", "pref", priority, "oif", interface, "lookup", table, check=False)
        run_ip(*prefix, "rule", "add", "pref", priority, "oif", interface, "lookup", table)
        if main:
            run_ip(*route[:4], *route[6:], "metric", MAIN_METRIC)        # same nexthop, main table
    reverse_filter = Path(f"/proc/sys/net/ipv4/conf/{interface}/rp_filter")
    if 4 in families and reverse_filter.exists():
        reverse_filter.write_text("0\n")
    if main:
        result = dict(result, main_metric=MAIN_METRIC)
    return dict(result, table=table, priority=priority,
                families=[f"ipv{v}" for v in sorted(families)],
                addresses=[str(a) for a in addresses],
                dns=[x for x in words(result.get("dns")) if not ipaddress.ip_address(x).is_unspecified])


def configure(result, main=False, shared=False):
    """shared: another role uses the same context; a failure here undoes only this role's part."""
    try:
        return _configure(result, main)
    except Exception:
        interface = result.get("interface", "")
        if re.fullmatch(r"ccmni\d{1,2}", interface):
            try:
                index = socket.if_nametoindex(interface)
                clear_routes(dict(interface=interface, table=30000 + index, priority=20000 + index,
                                  **({"main_metric": MAIN_METRIC} if main else {})), shared)
            except OSError:
                pass
        raise


SETTINGS = Path(os.environ.get("FLIP_ETC", "/etc/flip"))


def data_roaming():
    """Settings > Network > Mobile network > Roaming (stock data_roaming, default off)."""
    try:
        return int((SETTINGS / "data_roaming").read_text().strip()) == 1
    except (OSError, ValueError):
        return False


def sync_data_settings():
    """Use the stock cached-setting path when the native adapter advertises it.

    The old/bootstrap frontend keeps the existing AT path. Once a native
    operation is advertised, its failure is final for this attempt.
    User data stays on for the modem: MMS must work with Mobile data off, and the internet context is
    only requested while the switch is on (flip-mobiled). Roaming is the user's switch, as stock sends it.
    """
    roaming = int(data_roaming())
    try:
        native=request("AT+FLIPDATASETTINGS=?")==[{"version":1}]
    except RuntimeError:
        native=False
    if native:
        request(f"AT+FLIPDATASETTINGS=1,{roaming},0")
    else:
        for command in ("AT+EDALLOW=2,1", f"AT+ECNCFG=1,{roaming},,0", "AT+EDALLOW=1"):
            request(command)


def state_path(role):
    return Path(f"/run/flip-data-{role}.json")


def reset_modem_retry(apn):
    """Stock MtkRetryManager.configureRetry -> MtkRIL.resetMdDataRetryCount -> RFX 53015 -> AT+EDRETRY=1,"<apn>":
    clears the modem's own per-APN retry count and back-off (the "CAUSE: FFFF" refusals that never reach the
    network) at the start of each fresh setup sequence, through the adapter's typed request (rild-data-retry.h;
    raw AT is refused). Stock logs the outcome and goes on; so does this (stderr: flip-mobiled's log)."""
    if not apn or any(c in apn for c in '"\\ '):
        return False
    try:
        request(f'AT+FLIPDATARESET="{apn}"')
        print(f"flip-data: modem retry count reset for {apn}", file=sys.stderr)
        return True
    except (OSError, RuntimeError) as error:
        print(f"flip-data: modem retry count reset for {apn} refused: {error}", file=sys.stderr)
        return False


def apn_setting(profile, role):
    """What stock compares when a request may share a connection (DcTracker.checkForCompatibleDataConnection): the
    types of the APN setting the connection was set up with (ApnSetting.canHandleType) and, for tethering, the
    setting itself (ApnSetting.equals; kept as a digest, the state file never holds the password)."""
    types = profile_type_mask(profile, role)
    digest = hashlib.sha256("\n".join(profile_fields(profile) + [str(types)]).encode()).hexdigest()
    return {"types": types, "setting": digest[:32]}


def _live():
    """The modem's active contexts by CID."""
    return {a.get("cid"): a for a in request("AT+FLIPDATALIST") or []
            if a.get("status") == 0 and a.get("active") in (1, 2)}


def _others(role):
    """The readable state files of the other roles."""
    for other in ROLES:
        if other != role:
            try:
                value = json.loads(state_path(other).read_text())
            except (OSError, ValueError):
                continue
            if isinstance(value, dict):
                yield value


def _sharing(role, result):
    """The other roles whose state names the same context of the same radio adapter."""
    return [v for v in _others(role) if v.get("owner") == result.get("owner") and v.get("cid") == result.get("cid")]


def compatible(role, setting, owner):
    """DcTracker.checkForCompatibleDataConnection: an active connection of another role whose APN setting can handle
    the requested type serves the request ("dun": the same APN setting). The modem refuses a second activation of an
    APN that is already active (4058W, AT&T MVNO: default and mms share one APN; "AT+EAPNACT CAUSE: FFFF")."""
    wanted = APN_TYPE_BITS[role]
    candidates = [v for v in _others(role) if v.get("owner") == owner and isinstance(v.get("types"), int) and
                  (v.get("setting") == setting["setting"] if role == "dun" else v["types"] & wanted == wanted)]
    live = _live() if candidates else {}
    for value in candidates:
        active = live.get(value.get("cid"))
        if active and active.get("interface") == value.get("interface"):
            return active, value
    return None


# Kept across reboots (/var/lib, not /run): the modem's own refusal survives them (seen on the phone:
# three reboots and airplane cycles, CAUSE FFFF throughout), so "no data plan" stays true after one; an accepted
# connection or another SIM selection ends it. Not fsynced: a write lost to power loss reads as no verdict.
VERDICT = Path(os.environ.get("FLIP_DATA_VERDICT", "/var/lib/flip/data-verdict.json"))


def _selection():
    """The SIM and carrier selection a refusal belongs to: carrier.json's content (as flip-mobiled's verdict)."""
    try:
        return hashlib.sha256((SETTINGS / "carrier.json").read_bytes()).hexdigest()
    except OSError:
        return ""


def note_refusal(role, cause):
    """Keep the network's last refusal of ROLE (an ESM cause, 1-255) for this selection; an accepted call (cause 0)
    forgets it; a local refusal (the modem's own throttle "CAUSE: FFFF", or no cause) leaves it. Every caller of
    flip-data shares it: after airplane mode the modem refuses locally, and the hotspot must still say "no data
    plan" when the network said so. Best effort: never fails the data call."""
    try:
        try:
            kept = json.loads(VERDICT.read_text())
        except (OSError, ValueError):
            kept = {}
        kept = kept if isinstance(kept, dict) else {}
        if cause == 0:
            if kept.pop(role, None) is None:
                return
        elif type(cause) is int and 0 < cause < 256:
            kept[role] = {"selection": _selection(), "cause": cause}
        else:
            return
        atomic_json(VERDICT, kept)
    except OSError:
        pass


def refused_for_plan(role, failure=None):
    """The line has no data for ROLE: the network said ESM #33 now, or said it last for this same selection and the
    modem has only refused locally since (FAILURE without a network cause, or no DataCallFailure at all)."""
    cause = getattr(failure, "cause", None)
    if cause == NOT_SUBSCRIBED:
        return True
    if type(cause) is int and 0 < cause < 256:
        return False
    try:
        entry = json.loads(VERDICT.read_text()).get(role)
    except (OSError, ValueError, AttributeError):
        return False
    return isinstance(entry, dict) and entry.get("cause") == NOT_SUBSCRIBED and entry.get("selection") == _selection()


def up(role, profile=None, fresh=False):
    """profile: only for "dun" (the hotspot's chosen tethering APN); the other roles use the carrier's own.
    fresh: the first attempt of a new setup sequence (stock configureRetry): the modem's retry count is reset."""
    if role not in ROLES or (profile is None) != (role != "dun"):
        raise ValueError("Invalid data profile")
    os.makedirs("/run/lock", exist_ok=True)
    with open("/run/lock/flip-data.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        owner = identity()
        state = state_path(role)
        try:
            previous = json.loads(state.read_text())
            if previous.get("owner") == owner:
                active = _live().get(previous["cid"])
                if active:
                    kept = {k: previous[k] for k in ("types", "setting") if k in previous}
                    result = dict(configure(active, role == "default", bool(_sharing(role, previous))),
                                  owner=owner, role=role, **kept)
                    atomic_json(state, result)
                    if role == "default":
                        publish_dns(result)
                    return result
        except (OSError, ValueError, KeyError):
            pass
        if profile is None:
            carrier = json.loads(Path("/etc/flip/carrier.json").read_text())
            profile = carrier["profiles"].get(role)
        if not profile or not isinstance(profile, dict):
            raise NoProfile("The inserted carrier has no MMS profile" if role == "mms" else "No mobile data profile")
        values = profile_arguments(profile, role)
        setting = apn_setting(profile, role)
        reuse = compatible(role, setting, owner)
        if reuse:
            # Served by the other role's connection: no activation, no release of it on failure (the other role
            # still uses it). The connection's own setting goes with this role, which may outlive the other one.
            active, other = reuse
            result = dict(configure(active, role == "default", shared=True), owner=owner, role=role,
                          types=other["types"], setting=other["setting"])
            try:
                atomic_json(state, result)
            except Exception:
                release_main(result)                    # nothing of this role's may stay without its file
                raise
            if role == "default":
                publish_dns(result)
            return result
        radio_readable(Path(f"/run/flip-data-{role}.args"), "\n".join(values) + "\n")
        # Match Android's data-SIM and user-data preference before setup.
        sync_data_settings()
        if fresh:
            reset_modem_retry(profile.get("apn", ""))
        try:
            results = request("AT+FLIPDATA=" + role)
        except DataCallFailure as failure:
            note_refusal(role, failure.cause)
            raise
        note_refusal(role, 0)
        if len(results) != 1:
            raise RuntimeError("Unexpected cellular connection result")
        active = results[0]
        try:
            result = dict(configure(active, role == "default"), owner=owner, role=role, **setting)
            atomic_json(state, result)
        except Exception:
            # Setup has already allocated a modem context. Do not leak a
            # bearer if Linux routing or publishing the lease fails.
            try:
                request("AT+FLIPDATAOFF=" + str(int(active["cid"])))
            except Exception:
                # Preserve its identity for explicit cleanup instead of
                # silently allocating a second context on the next attempt.
                atomic_json(state, dict(active, owner=owner, role=role))
            raise
        if role == "default":
            publish_dns(result)          # after the lease is published: a resolver failure never drops the context
        return result


def down(role):
    if role not in ROLES:
        raise ValueError("Invalid data profile")
    os.makedirs("/run/lock", exist_ok=True)
    with open("/run/lock/flip-data.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = state_path(role)
        if not state.exists():
            return
        result = json.loads(state.read_text())
        if result.get("owner") != identity():
            state.unlink(missing_ok=True)
            return
        if _sharing(role, result):
            # Reference counting: another role still uses the context. Only this role's own part goes (the internet
            # role's main route and name servers); the connection, its table and its addresses stay.
            release_main(result)
            state.unlink(); return
        request("AT+FLIPDATAOFF=" + str(int(result["cid"])))
        if "table" in result:
            clear_routes(result)
        # IMSM owns addresses/routes on CCMNI outside the AP data-call list.
        # Lowering the whole link can erase IMS IPv6 state and lose service.
        # The RIL owns physical-link lifecycle; release only our CID/policy here.
        state.unlink(missing_ok=True)


PUBLISHED = ("interface", "table", "priority", "families", "addresses", "dns", "main_metric")


def reconcile():
    """The modem's context list changed (URC 1010: flip-rild runs `flip-data reconcile`). Afterwards every state
    file describes a live context of the running radio adapter, or is gone; a context whose addresses or interface
    changed is configured again and its file rewritten. Files are only touched when something changed (readers such
    as flip-hotspotd watch them). Returns the roles whose file changed."""
    os.makedirs("/run/lock", exist_ok=True)
    with open("/run/lock/flip-data.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        states = {}
        for role in ROLES:
            try:
                value = json.loads(state_path(role).read_text())
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                value = None
            states[role] = value if isinstance(value, dict) else {}   # unreadable: no context anyone can use
        if not states:
            return []
        owner = identity()
        live = _live()
        changed, cleared = [], set()
        for role, previous in states.items():
            active = live.get(previous.get("cid")) if previous.get("owner") == owner else None
            if active is None:
                if previous.get("owner") == owner and "table" in previous:
                    # ours; the table once, even when two roles shared the context; each role's own part
                    clear_routes(previous, shared=previous.get("cid") in cleared)
                    cleared.add(previous.get("cid"))
                state_path(role).unlink(missing_ok=True)
                changed.append(role)
                continue
            kept = {k: previous[k] for k in ("types", "setting") if k in previous}
            shared = any(r != role and v.get("cid") == previous.get("cid") for r, v in states.items())
            try:
                current = dict(configure(active, role == "default", shared), owner=owner, role=role, **kept)
            except Exception:
                # Live but unusable (no address): no interface for readers, the identity kept for `down`.
                current = dict(cid=previous.get("cid"), owner=owner, role=role, **kept)
            if any(current.get(key) != previous.get(key) for key in PUBLISHED):
                atomic_json(state_path(role), current)
                changed.append(role)
                if role == "default" and current.get("dns"):
                    try:
                        publish_dns(current)
                    except OSError:
                        pass                     # the supervisor's next attempt writes them again
        return changed


# ---------------------------------------------------------------------------------------------------------------
# Retry after a failed or dropped internet context, as stock (DcTracker / RetryManager / DataFailCause, Android 11,
# read from this firmware's framework), with the values of the SIM's carrier bundle (flip-carrier publishes it).
CARRIER_SETTINGS = Path(os.environ.get("FLIP_CARRIER_CONFIG", "/run/flip/carrier-config.json"))
NEVER_RETRY = 2147483647                       # the modem's "do not retry" (SetupDataCallResult.suggestedRetryTime)
NOT_SUBSCRIBED = 33        # ESM #33 "requested service option not subscribed": the line has no data (24.301)
# DataFailCause constants for the names carrier bundles list (stock framework.jar)
FAIL_CAUSES = {"OPERATOR_BARRED": 8, "MISSING_UNKNOWN_APN": 27, "UNKNOWN_PDP_ADDRESS_TYPE": 28,
               "USER_AUTHENTICATION": 29, "ACTIVATION_REJECT_GGSN": 30, "SERVICE_OPTION_NOT_SUPPORTED": 32,
               "SERVICE_OPTION_NOT_SUBSCRIBED": 33, "NSAPI_IN_USE": 35, "ONLY_IPV4_ALLOWED": 50,
               "ONLY_IPV6_ALLOWED": 51, "MULTI_CONN_TO_SAME_PDN_NOT_ALLOWED": 55, "PROTOCOL_ERRORS": 111,
               "SIGNAL_LOST": -3, "RADIO_POWER_OFF": -5, "TETHERED_CALL_ACTIVE": -6,
               "RADIO_NOT_AVAILABLE": 0x10001, "UNACCEPTABLE_NETWORK_PARAMETER": 0x10002}
# DataFailCause.isPermanentFailure's built-in set, used when the bundle has no list (DataFailCause$1)
BUILTIN_PERMANENT = {8, 27, 28, 29, 30, 32, 33, 35, 50, 51, 111, -5, -6, 0x10001, 0x10002, -3}
# CarrierConfigManager default for carrier_data_call_retry_config_strings, and RetryManager.configureRetry's last resort
DEFAULT_RETRY = ["default:default_randomization=2000,5000,10000,20000,40000,80000:5000,160000:5000,320000:5000,"
                 "640000:5000,1280000:5000,1800000:5000", "mms:default_randomization=2000,5000,10000,20000,40000,"
                 "80000:5000,160000:5000,320000:5000,640000:5000,1280000:5000,1800000:5000",
                 "others:max_retries=3, 5000, 5000, 5000"]
LAST_RESORT_RETRY = "max_retries=3, 5000, 5000, 5000"


def carrier_settings():
    try:
        value = json.loads(CARRIER_SETTINGS.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def retry_config(settings, role):
    """RetryManager.configure for one APN type: ([(delay_ms, randomization_ms)], max_retries, forever)."""
    entries = settings.get("carrier_data_call_retry_config_strings")
    if not isinstance(entries, list):
        entries = DEFAULT_RETRY
    chosen = None
    for wanted in (role, "others"):
        for entry in entries:
            if isinstance(entry, str) and entry.startswith(wanted + ":"):
                chosen = entry.split(":", 1)[1]
                break
        if chosen is not None:
            break
    for text in (chosen, LAST_RESORT_RETRY):
        if text is None:
            continue
        try:
            delays, maximum, forever, randomization = [], 0, False, 0
            for item in text.split(","):
                item = item.strip()
                if "=" in item:
                    name, value = (x.strip() for x in item.split("=", 1))
                    if name == "default_randomization":
                        randomization = int(value)
                    elif name == "max_retries" and value == "infinite":
                        forever = True
                    elif name == "max_retries":
                        maximum = int(value)
                    else:
                        raise ValueError(name)
                    if randomization < 0 or maximum < 0:
                        raise ValueError(item)
                else:
                    parts = item.split(":")
                    delay = int(parts[0])
                    spread = int(parts[1]) if len(parts) > 1 else randomization
                    if delay < 0 or spread < 0 or len(parts) > 2:
                        raise ValueError(item)
                    delays.append((delay, spread))
            return delays, max(maximum, len(delays)), forever
        except ValueError:
            continue                       # stock: an invalid configuration falls back to the last resort
    return [], 0, False


def permanent_causes(settings):
    names = settings.get("carrier_data_call_permanent_failure_strings")
    if not isinstance(names, list):
        return BUILTIN_PERMANENT
    return {FAIL_CAUSES[name] for name in names if name in FAIL_CAUSES}


def next_retry(retries, failure, settings, role="default", randomize=None):
    """Milliseconds until the next attempt after `retries` failed ones, or None: no attempt until the SIM, the
    carrier selection or the registration changes. failure: a DataCallFailure, or None for a local failure."""
    import random
    randomize = randomize or random.randrange
    if failure is not None:
        if failure.retry_ms == NEVER_RETRY:
            return None                                  # DataConnection: modem said do not retry
        if failure.cause is not None and failure.cause in permanent_causes(settings):
            return None                                  # markApnPermanentFailed; the only APN of its type
        if failure.retry_ms is not None and failure.retry_ms >= 0:
            return failure.retry_ms                      # setModemSuggestedDelay wins over the schedule
    delays, maximum, forever = retry_config(settings, role)
    if not delays or (not forever and retries + 1 > maximum):
        return None                                      # "Reached maximum retry count"
    delay, spread = delays[min(retries, len(delays) - 1)]
    return delay + (randomize(spread) if spread > 0 else 0)


def connect(retries):
    """One attempt by the mobile-data supervisor (flip-mobiled). The answer is one line it parses:
    "ok MS" (MS: wait after a later drop), "retry MS [CAUSE]", or "block [CAUSE]" (CAUSE: the modem's, when known)."""
    settings = carrier_settings()
    cause = None
    try:
        up("default", fresh=retries == 0)
        after = settings.get("carrier_data_call_apn_retry_after_disconnect_long", 10000)
        return "ok %d" % (after if isinstance(after, int) and 0 <= after <= 86400000 else 10000)
    except NoProfile:
        delay = None
    # CAUSE is the effective one: the network's own answer, or (a local refusal: the modem's FFFF, no cause, the
    # adapter not answering) its last answer for this SIM selection, kept by note_refusal for every caller.
    except DataCallFailure as failure:
        delay = next_retry(retries, failure, settings)
        cause = NOT_SUBSCRIBED if refused_for_plan("default", failure) else failure.cause
    except Exception:
        delay = next_retry(retries, None, settings)
        cause = NOT_SUBSCRIBED if refused_for_plan("default") else None
    answer = "block" if delay is None else "retry %d" % delay
    return answer + (" %d" % cause if cause is not None else "")
