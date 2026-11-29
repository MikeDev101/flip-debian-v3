"""MMS network I/O pinned to the cellular MMS bearer.

Every socket (DNS and HTTP) is bound to the bearer interface with SO_BINDTODEVICE
and DNS goes only to the bearer's DNS servers, so nothing leaks over Wi-Fi or the
default route. IPv6-only bearers get RFC 7050 DNS64/NAT64 prefix discovery
(ipv4only.arpa) for literal IPv4 URLs/proxies and A-only hosts; no prefix is assumed.

ctx = data_connection.up("mms") -> {interface, dns, addresses, families, ...}
"""
import http.client
import ipaddress
import os
import random
import socket
import ssl
import stat
import struct
import urllib.parse

SO_BINDTODEVICE = getattr(socket, "SO_BINDTODEVICE", 25)
DNS_TIMEOUT = 3.0
HTTP_TIMEOUT = 60.0
MAX_REDIRECTS = 3
# A journey's one-shot (phone-journey/journeys/mms_resend.py): the next MMS submission fails to connect, before any
# byte of it leaves, as when the MMSC is unreachable; so the message is definitely Failed, never ambiguous.
REFUSE_NEXT = os.environ.get("FLIP_MMS_REFUSE_NEXT", "/run/flip-test/mms-refuse-next")


def refused_for_test():
    """True once per marker: a regular file owned by this process's user (root on the phone) in a folder only that
    user can write; consumed. Anything else (absent, another owner, a link, a shared folder) is no marker."""
    try:
        folder = os.lstat(os.path.dirname(REFUSE_NEXT))
        marker = os.lstat(REFUSE_NEXT)
    except OSError:
        return False
    me = os.geteuid()
    if not (stat.S_ISDIR(folder.st_mode) and folder.st_uid == me and not folder.st_mode & 0o022 and
            stat.S_ISREG(marker.st_mode) and marker.st_uid == me):
        return False
    try:
        os.unlink(REFUSE_NEXT)
    except OSError:
        return False
    return True
WELL_KNOWN_V4 = (ipaddress.IPv4Address("192.0.0.170"), ipaddress.IPv4Address("192.0.0.171"))


# Per-carrier MMS HTTP headers for ALL carriers (mms_carrier_params.json, generated from AOSP CarrierConfig
# httpParams + this phone's stock FPMessaging rules). Without them Verizon-family MMSCs answer
# "error-sending-address-unresolved / Originator Address Not Found". Lookup like Android: carrier id, then
# operator (the MNO's entry covers its MVNOs). Macros as AOSP MmsHttpClient.


def line1_no_country(line1):
    import re
    digits = re.sub(r"\D", "", line1 or "")
    if len(digits) == 11 and digits.startswith("1"):
        return digits[1:]
    return digits if len(digits) == 10 else ""


def mdn(line1):
    """Stock HttpUtils.getSimMdn: ^(\\+?)(1?)(\\d{10})$ -> "1" + 10 digits, else "" ."""
    n = line1_no_country(line1)
    return "1" + n if n else ""


def load_params(path=None):
    import json
    from pathlib import Path
    for p in ([path] if path else []) + [Path(__file__).with_name("mms_carrier_params.json"),
                                         Path("/usr/local/lib/flip/mms/mms_carrier_params.json")]:
        try:
            return json.loads(Path(p).read_text())
        except (OSError, ValueError):
            continue
    return {"by_carrier_id": {}, "by_mccmnc": {}}


def http_params(table, carrier_id, operator, line1, nai=""):
    """-> {header: value}; a header whose macro has no value is omitted (no empty MDN/auth headers)."""
    import base64
    spec = (table.get("by_carrier_id", {}).get(str(carrier_id or "")) or
            table.get("by_mccmnc", {}).get(str(operator or "")) or "")
    out = {}
    for item in spec.split("|"):
        if ":" not in item:
            continue
        name, value = (x.strip() for x in item.split(":", 1))
        macros = {"##LINE1##": "".join(c for c in (line1 or "") if c.isdigit() or c == "+"),
                  "##LINE1NOCOUNTRYCODE##": line1_no_country(line1),
                  "##NAI##": base64.b64encode(nai.encode()).decode() if nai else ""}
        missing = False
        for k, v in macros.items():
            if k in value:
                if not v:
                    missing = True
                value = value.replace(k, v)
        if not missing:
            out[name] = value
    return out


def mdn_headers(sim_operator, line1, carrier_id=None):
    """Backward-compatible wrapper: headers for this SIM from the all-carrier table."""
    return http_params(load_params(), carrier_id, sim_operator, line1)


class NetError(OSError):
    pass


class Ambiguous(NetError):
    """The request may have reached the MMSC (sent, then lost). Never auto-retry."""


def families(ctx):
    fam = set(f.lower() for f in ctx.get("families") or [])
    if not fam:
        for a in ctx.get("addresses") or []:
            fam.add("ipv6" if ":" in a else "ipv4")
    return {"ipv4" if "4" in f else "ipv6" for f in fam}


def bound_socket(ctx, family, kind=socket.SOCK_STREAM):
    s = socket.socket(family, kind)
    try:
        s.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, ctx["interface"].encode() + b"\0")
    except OSError:
        s.close()
        raise
    return s


# ------------------------------------------------------------------ DNS
def _qname(name):
    out = b""
    for label in name.rstrip(".").split("."):
        raw = label.encode("idna") if label else b""
        if not 0 < len(raw) < 64:
            raise NetError("bad DNS name")
        out += bytes([len(raw)]) + raw
    return out + b"\0"


def _skip_name(msg, i):
    for _ in range(128):
        if i >= len(msg):
            raise NetError("truncated DNS name")
        n = msg[i]
        if n == 0:
            return i + 1
        if n & 0xC0 == 0xC0:
            return i + 2
        i += 1 + n
    raise NetError("DNS name loop")


def parse_dns_answer(msg, qid, qtype):
    if len(msg) < 12:
        raise NetError("short DNS reply")
    rid, flags, qd, an = struct.unpack(">HHHH", msg[:8])
    if rid != qid or not flags & 0x8000:
        raise NetError("unexpected DNS reply")
    if flags & 0x000F not in (0, 3):           # NOERROR / NXDOMAIN
        raise NetError("DNS error rcode %d" % (flags & 0xF))
    i = 12
    for _ in range(qd):
        i = _skip_name(msg, i) + 4
    out = []
    for _ in range(min(an, 64)):
        i = _skip_name(msg, i)
        if i + 10 > len(msg):
            raise NetError("truncated DNS answer")
        rtype, _cls, _ttl, rdlen = struct.unpack(">HHIH", msg[i:i + 10])
        i += 10
        rdata = msg[i:i + rdlen]
        i += rdlen
        if rtype == qtype == 1 and rdlen == 4:
            out.append(str(ipaddress.IPv4Address(rdata)))
        elif rtype == qtype == 28 and rdlen == 16:
            out.append(str(ipaddress.IPv6Address(rdata)))
    return out


def dns_query(ctx, name, qtype, sender=None):
    """qtype 1 = A, 28 = AAAA. sender(server, packet) -> reply (tests inject one)."""
    servers = [s for s in ctx.get("dns") or [] if s]
    if not servers:
        raise NetError("bearer has no DNS servers")
    qid = random.randrange(65536)
    packet = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + _qname(name) + struct.pack(">HH", qtype, 1)
    last = None
    for server in servers:
        try:
            reply = sender(server, packet) if sender else _udp(ctx, server, packet)
            return parse_dns_answer(reply, qid, qtype)
        except (OSError, NetError) as e:
            last = e
    raise NetError("DNS failed for %s: %s" % (name, last))


def _udp(ctx, server, packet):
    fam = socket.AF_INET6 if ":" in server else socket.AF_INET
    s = bound_socket(ctx, fam, socket.SOCK_DGRAM)
    try:
        s.settimeout(DNS_TIMEOUT)
        s.sendto(packet, (server, 53))
        return s.recv(4096)
    finally:
        s.close()


# ------------------------------------------------------------------ DNS64 (RFC 7050 / 6052)
def nat64_prefix_from(addresses):
    """Find the RFC 6052 prefix that embeds 192.0.0.170/171 in AAAA answers."""
    for a in addresses:
        b = ipaddress.IPv6Address(a).packed
        for plen in (96, 64, 56, 48, 40, 32):
            if extract_v4(b, plen) in WELL_KNOWN_V4:
                return plen, b[:plen // 8]
    return None


def extract_v4(b, plen):
    if plen == 96:
        v = b[12:16]
    else:
        start = plen // 8
        octets = [b[k] for k in range(start, 16) if k != 8][:4]   # RFC 6052: skip bits 64-71
        v = bytes(octets)
    return ipaddress.IPv4Address(v)


def synthesize(prefix, v4):
    plen, head = prefix
    v4 = ipaddress.IPv4Address(v4).packed
    b = bytearray(16)
    b[:len(head)] = head
    if plen == 96:
        b[12:16] = v4
    else:
        pos = [k for k in range(plen // 8, 16) if k != 8][:4]
        for k, octet in zip(pos, v4):
            b[k] = octet
    return str(ipaddress.IPv6Address(bytes(b)))


def discover_nat64(ctx, sender=None):
    found = nat64_prefix_from(dns_query(ctx, "ipv4only.arpa", 28, sender))
    if not found:
        raise NetError("IPv6-only bearer without DNS64/NAT64; cannot reach IPv4 MMSC")
    return found


def resolve(ctx, host, sender=None):
    """-> list of (family, address) usable on this bearer, preferred first."""
    fams = families(ctx)
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip = None
    if ip is not None:
        if ip.version == 4:
            if "ipv4" in fams:
                return [(socket.AF_INET, str(ip))]
            return [(socket.AF_INET6, synthesize(discover_nat64(ctx, sender), ip))]
        if "ipv6" not in fams:
            raise NetError("IPv6 literal on an IPv4-only bearer")
        return [(socket.AF_INET6, str(ip))]
    out = []
    if "ipv6" in fams:
        out += [(socket.AF_INET6, a) for a in dns_query(ctx, host, 28, sender)]
    if "ipv4" in fams:
        out += [(socket.AF_INET, a) for a in dns_query(ctx, host, 1, sender)]
    if not out and "ipv6" in fams and "ipv4" not in fams:
        prefix = discover_nat64(ctx, sender)
        out = [(socket.AF_INET6, synthesize(prefix, a)) for a in dns_query(ctx, host, 1, sender)]
    if not out:
        raise NetError("no address for %s on the MMS bearer" % host)
    return out


# ------------------------------------------------------------------ HTTP
class _Bound(http.client.HTTPConnection):
    def __init__(self, ctx, addrs, port, timeout):
        super().__init__(addrs[0][1], port, timeout=timeout)
        self._ctx, self._addrs = ctx, addrs

    def _open(self):
        last = None
        for fam, addr in self._addrs:
            s = bound_socket(self._ctx, fam)
            s.settimeout(self.timeout)
            try:
                s.connect((addr, self.port))
                return s
            except OSError as e:
                s.close()
                last = e
        raise NetError("connect failed: %s" % last)

    def connect(self):
        self.sock = self._open()
        if self._tunnel_host:
            self._tunnel()


class _BoundTLS(_Bound):
    def __init__(self, ctx, addrs, port, timeout, server_hostname):
        super().__init__(ctx, addrs, port, timeout)
        self._sni = server_hostname

    def connect(self):
        super().connect()
        tls = ssl.create_default_context()
        self.sock = tls.wrap_socket(self.sock, server_hostname=self._tunnel_host or self._sni)


def exchange(ctx, cfg, method, url, body=None, max_bytes=None, resolver=None, connection=None):
    """One MMSC exchange on the bearer. cfg: mmsproxy, mmsport, userAgent, uaProfUrl,
    uaProfTagName, maxMessageSize. Redirects are followed only for GET (bounded).
    A POST is Ambiguous (never auto-retry) on every failure from the moment its request may have left: once connected,
    any write, read, size, HTTP status or parse failure; only a failure to connect is a definite NetError."""
    max_bytes = max_bytes or int(cfg.get("maxMessageSize") or 1048576) + 65536
    resolver = resolver or (lambda host: resolve(ctx, host))
    for _hop in range(MAX_REDIRECTS + 1):
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise NetError("unsupported MMS URL scheme")
        proxy = (cfg.get("mmsproxy") or "").strip()
        tls = u.scheme == "https"
        port = u.port or (443 if tls else 80)
        if proxy:
            pport = int(cfg.get("mmsport") or 80)
            addrs = resolver(proxy)
            conn = connection or (_BoundTLS(ctx, addrs, pport, HTTP_TIMEOUT, u.hostname) if tls
                                  else _Bound(ctx, addrs, pport, HTTP_TIMEOUT))
            if tls:
                conn.set_tunnel(u.hostname, port)
                target = urllib.parse.urlunsplit(("", "", u.path or "/", u.query, ""))
            else:
                target = url                       # absolute-form through an HTTP proxy
        else:
            addrs = resolver(u.hostname)
            conn = connection or (_BoundTLS(ctx, addrs, port, HTTP_TIMEOUT, u.hostname) if tls
                                  else _Bound(ctx, addrs, port, HTTP_TIMEOUT))
            target = urllib.parse.urlunsplit(("", "", u.path or "/", u.query, ""))
        headers = {"Host": u.netloc, "Accept": "*/*, application/vnd.wap.mms-message, application/vnd.wap.sic",
                   "Accept-Language": "en-US"}
        if cfg.get("userAgent"):
            headers["User-Agent"] = cfg["userAgent"]
        if cfg.get("uaProfUrl"):
            headers[cfg.get("uaProfTagName") or "x-wap-profile"] = cfg["uaProfUrl"]
        # stock FPMessaging HttpUtils identity for this 4058G (UA, Profile/x-wap-profile, X-VzW-MDN, X-MDN, ...),
        # same on GET and POST; carrier httpParams below may override a value, never duplicate it
        for k, v in cfg.get("stockHeaders") or ():
            for old in [h for h in headers if h.lower() == k.lower()]:
                del headers[old]
            headers[k] = v
        for k, v in (cfg.get("extraHeaders") or {}).items():
            for old in [h for h in headers if h.lower() == k.lower() and h != k]:
                del headers[old]
            headers[k] = v                      # e.g. X-VzW-MDN (stock FPMessaging HttpUtils)
        if cfg.get("closeConnection"):
            headers["Connection"] = "close"     # carrier config mmsCloseConnection (Verizon family)
        if body is not None:
            headers["Content-Type"] = "application/vnd.wap.mms-message"
        sent = False
        if method == "POST" and refused_for_test():
            raise NetError("the MMSC refused the connection (test)")
        try:
            if method == "POST" and getattr(conn, "sock", False) is None:
                conn.connect()                  # proxy tunnel and TLS included: no byte of the request yet
            sent = method == "POST"             # from here, part of the request may have reached the MMSC
            conn.request(method, target, body=body, headers=headers)
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308) and method == "GET":
                loc = resp.getheader("Location")
                resp.read(65536)
                conn.close()
                if not loc:
                    raise NetError("redirect without Location")
                url = urllib.parse.urljoin(url, loc)
                connection = None
                continue
            declared = resp.getheader("Content-Length")
            if declared and int(declared) > max_bytes:
                raise NetError("MMS response larger than allowed")
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise NetError("MMS response larger than allowed")
            if not 200 <= resp.status < 300:
                raise NetError("MMSC HTTP %d" % resp.status)
            return data
        except (OSError, http.client.HTTPException, ValueError) as e:
            if sent and not isinstance(e, Ambiguous):
                raise Ambiguous("MMS submission outcome unknown: %s" % e) from e
            raise NetError(str(e)) if not isinstance(e, NetError) else e
        finally:
            try:
                conn.close()                    # never replaces a response already read, nor the failure above
            except (OSError, http.client.HTTPException):
                pass
    raise NetError("too many redirects")
