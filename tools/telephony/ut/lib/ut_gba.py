"""GBA (3GPP TS 33.220, 24.109) and HTTP Digest (RFC 2617, RFC 3310) for the call settings kept in the network.

The SIM and the carrier's bootstrapping server agree on a key (Ks); each application server then gets a key of its own
derived from it (Ks_NAF), which is the password of an ordinary Digest login."""
import base64
import hashlib
import hmac
import os
import re
import struct
import time
import xml.dom.minidom
from datetime import datetime


class GbaError(Exception):
    pass


def md5(*parts):
    return hashlib.md5(b":".join(p if isinstance(p, bytes) else p.encode() for p in parts)).hexdigest()


def challenge(header):
    """The parameters of a Digest challenge, names in lower case; {} when it is something else."""
    scheme, _, rest = (header or "").partition(" ")
    if scheme.lower() != "digest":
        return {}
    return {name.lower(): quoted if quoted or not plain else plain for name, quoted, plain in
            re.findall(r'([A-Za-z0-9_-]+)\s*=\s*(?:"([^"]*)"|([^\s,"]+))', rest)}


def digest(asked, user, password, method, uri, body=b"", cnonce=None, extra=""):
    """The Authorization value for a challenge, and the rspauth that the server's own proof must have."""
    offered = [q.strip() for q in asked.get("qop", "").split(",") if q.strip()]
    qop = "auth-int" if "auth-int" in offered else "auth" if "auth" in offered else ""   # stock's preference
    if offered and not qop:
        raise GbaError("login method not known")
    if asked.get("algorithm", "MD5").upper() not in ("MD5", "AKAV1-MD5"):
        raise GbaError("login method not known")
    ha1 = md5(user, asked["realm"], password)
    bodies = lambda content: [hashlib.md5(content).hexdigest()] if qop == "auth-int" else []
    cnonce, nc = cnonce or os.urandom(8).hex(), "00000001"
    middle = [asked["nonce"], nc, cnonce, qop] if qop else [asked["nonce"]]
    response = md5(ha1, *middle, md5(method, uri, *bodies(body)))
    fields = [f'username="{user}"', f'realm="{asked["realm"]}"', f'nonce="{asked["nonce"]}"', f'uri="{uri}"',
              f'response="{response}"', f'algorithm={asked.get("algorithm", "MD5")}']
    if qop:
        fields += [f"qop={qop}", f"nc={nc}", f'cnonce="{cnonce}"']
    if "opaque" in asked:
        fields.append(f'opaque="{asked["opaque"]}"')
    return "Digest " + ", ".join(fields) + extra, lambda content: md5(ha1, *middle, md5("", uri, *bodies(content)))


def ks_naf(ks, rand, impi, naf, security):
    """TS 33.220 Annex B.3 (GBA_ME): KDF = HMAC-SHA-256 over FC 01 and the length-tagged parameters."""
    data = b"\x01"
    for part in (b"gba-me", rand, impi.encode(), naf.encode() + security):
        data += part + struct.pack(">H", len(part))
    return hmac.new(ks, data, hashlib.sha256).digest()


def bsf_name(identity):
    """TS 23.003 16.2."""
    if identity.mnc:
        return f"bsf.mnc{identity.mnc}.mcc{identity.imsi[:3]}.pub.3gppnetwork.org"
    return "bsf." + public(identity.domain)


def public(domain):
    """Names under 3gppnetwork.org are on the internet's DNS under pub. only."""
    end = ".3gppnetwork.org"
    return domain[:-len(end)] + ".pub" + end if domain.endswith(end) and not domain.endswith(".pub" + end) else domain


def aka_challenge(nonce):
    try:
        raw = base64.b64decode(nonce, validate=True)
    except ValueError as e:
        raise GbaError("network challenge not understood") from e
    if len(raw) < 32:
        raise GbaError("network challenge not understood")
    return raw[:16], raw[16:32]


def answer_aka(asked, identity, method, uri, body=b""):
    """RFC 3310: a challenge whose password is the SIM's RES. (Authorization, rspauth, RAND, Ks)"""
    from ut_sim import Resync
    rand, autn = aka_challenge(asked.get("nonce", ""))
    try:
        res, ck, ik = identity.authenticate(rand, autn)
    except Resync as e:
        auts = base64.b64encode(e.auts).decode()
        return *digest(asked, identity.impi, b"", method, uri, body, extra=f', auts="{auts}"'), None, None
    return *digest(asked, identity.impi, res, method, uri, body), rand, ck + ik


def proved(header, expected, content):
    """The server's own proof, when it sends one."""
    given = challenge("Digest " + (header or "")).get("rspauth")
    return given is None or hmac.compare_digest(given, expected(content))


def bootstrap(fetch, identity, now=time.time):
    """Runs the Ub exchange. fetch(headers) -> (status, headers, body) of GET / at the BSF. {ks, rand, btid, until}"""
    name = bsf_name(identity)
    login = f'Digest username="{identity.impi}", realm="{name}", nonce="", uri="/", response=""'
    ks = None
    for _ in range(3):                                  # asked, perhaps asked again after a resynchronisation, done
        status, headers, body = fetch({"Authorization": login})
        if status == 200 and ks:
            break
        asked = challenge(headers.get("WWW-Authenticate"))
        if status != 401 or ks or not asked.get("nonce") or not asked.get("realm"):
            raise GbaError(f"key server answered {status}")
        login, expected, rand, ks = answer_aka(asked, identity, "GET", "/")
    else:
        raise GbaError("SIM and key server do not agree")
    if not proved(headers.get("Authentication-Info"), expected, body):
        raise GbaError("key server not proved")
    if b"<!DOCTYPE" in body or b"<!ENTITY" in body or len(body) > 1 << 16:
        raise GbaError("key server answer not understood")
    try:
        document = xml.dom.minidom.parseString(body)
        found = {tag: document.getElementsByTagNameNS("*", tag)[0].firstChild.data.strip() for tag in ("btid", "lifetime")}
        until = datetime.fromisoformat(found["lifetime"].replace("Z", "+00:00")).timestamp()
    except Exception as e:
        raise GbaError("key server answer not understood") from e
    return {"ks": ks.hex(), "rand": rand.hex(), "btid": found["btid"], "until": max(until, now() + 60)}
