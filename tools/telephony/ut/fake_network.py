"""A SIM, a modem socket, a key server (BSF) and a settings server (XCAP over TLS) for test_flip_ut.py, on this machine.

Written from the standards apart from the client (nothing is imported from it), so a mistake in the client's formulas does
not agree with itself here. Identities are the test network's (001/01); numbers are fictional (555-01xx)."""
import base64
import hashlib
import hmac
import os
import re
import socketserver
import ssl
import subprocess
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

IMSI, IMEI = "001010123456789", "490154203237518"                 # the IMEI: 3GPP's example (TS 23.003 annex B)
K, OPC = bytes.fromhex("465b5ce8b199b49faa5f0a2ee238a6bc"), bytes.fromhex("cd63cb71954a9f4e48a5994e37a02baf")   # 35.208 set 1


def aes(block):
    e = Cipher(algorithms.AES(K), modes.ECB()).encryptor()
    return e.update(block)


def xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def rot(b, n):
    return b[n:] + b[:n]


def milenage(rand, sqn, amf):
    """TS 35.206: MAC-A, RES, CK, IK, AK, AK*, MAC-S"""
    temp = aes(xor(rand, OPC))
    in1 = (sqn + amf) * 2
    out1 = xor(aes(xor(temp, rot(xor(in1, OPC), 8))), OPC)
    out = [xor(aes(xor(rot(xor(temp, OPC), r), bytes(15) + bytes((c,)))), OPC) for r, c in ((0, 1), (4, 2), (8, 4), (12, 8))]
    return out1[:8], out[0][8:], out[1], out[2], out[0][:6], out[3][:6], out1[8:]


class Card:
    """USIM, and ISIM when asked, behind AT+CCHO / +CGLA / +CCHC."""
    def __init__(self, isim=True):
        self.isim, self.sqn, self.open, self.selected, self.pending = isim, 32, {}, {}, {}
        self.imsi = IMSI
        self.commands, self.authentications = [], 0
        self.domain = "ims.example.net"
        tlv = lambda s: b"\x80" + bytes((len(s),)) + s.encode()
        self.files = {("isim", "6F02"): [tlv(f"{IMSI}@{self.domain}")], ("isim", "6F03"): [tlv(self.domain)],
                      ("isim", "6F04"): [tlv(f"sip:+15555550100@{self.domain}") + b"\xff" * 20, tlv("tel:+15555550100")],
                      ("usim", "6FAD"): [bytes.fromhex("00000002")]}

    def run(self, line):
        self.commands.append(line)
        if line == "AT+CIMI":
            return [self.imsi, "OK"]
        if line == "AT+CGSN":
            return [IMEI, "OK"]
        if m := re.fullmatch(r'AT\+CCHO="(\w+)"', line):
            app = {"A0000000871004": "isim", "A0000000871002": "usim"}[m[1]]
            if app == "isim" and not self.isim or len(self.open) > 2:
                return ["+CME ERROR: 22"]
            channel = min(set((1, 2, 3)) - set(self.open))
            self.open[channel] = app
            return [f"+CCHO: {channel}", "OK"]
        if m := re.fullmatch(r"AT\+CCHC=(\d)", line):
            del self.open[int(m[1])]
            return ["+CCHC", "OK"]
        if m := re.fullmatch(r'AT\+CGLA=(\d),(\d+),"([0-9A-F]+)"', line):
            assert int(m[2]) == len(m[3])
            answer = self.apdu(int(m[1]), bytes.fromhex(m[3])).hex().upper()
            return [f'+CGLA: {len(answer)},"{answer}"', "OK"]
        return ["ERROR"]

    def apdu(self, channel, a):
        assert a[0] & 3 == channel
        app, ins = self.open[channel], a[1]
        if ins == 0xA4:
            self.selected[channel] = self.files.get((app, a[5:7].hex().upper()))
            self.pending[channel] = b"\x62\x02\x82\x00"
            return bytes((0x61, 4)) if self.selected[channel] else b"\x6a\x82"
        if ins == 0xC0:
            return self.pending[channel][:a[4]] + b"\x90\x00"
        if ins in (0xB0, 0xB2):
            records = self.selected[channel]
            index = 0 if ins == 0xB0 else a[2] - 1
            if index >= len(records):
                return b"\x6a\x83"
            data = records[index]
            return data + b"\x90\x00" if a[4] == len(data) else bytes((0x6C, len(data)))
        if ins == 0x88:
            self.pending[channel] = answer = self.authenticate(a[6:22], a[23:39])
            return bytes((0x61, len(answer))) if answer else b"\x98\x62"
        return b"\x6d\x00"

    def authenticate(self, rand, autn):
        self.authentications += 1
        ak = milenage(rand, bytes(6), b"\0\0")[4]
        sqn, amf = xor(autn[:6], ak), autn[6:8]
        mac, res, ck, ik, _, _, _ = milenage(rand, sqn, amf)
        if mac != autn[8:]:
            return b""
        if int.from_bytes(sqn, "big") <= self.sqn:
            mine = self.sqn.to_bytes(6, "big")
            star = milenage(rand, mine, b"\0\0")
            return b"\xdc\x0e" + xor(mine, star[5]) + star[6]
        self.sqn = int.from_bytes(sqn, "big")
        return b"\xdb\x08" + res + b"\x10" + ck + b"\x10" + ik + b"\x08" + bytes(8)


class Modem(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path, card):
        self.card = card
        super().__init__(path, ModemLine)


class ModemLine(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline().decode().rstrip("\n")
        self.wfile.write(("\n".join(self.server.card.run(line)) + "\n").encode())


def fields(header):
    return {k: a or b for k, a, b in re.findall(r'(\w+)=(?:"([^"]*)"|([^,\s]+))', header or "")}


def h(*parts):
    return hashlib.md5(b":".join(p if isinstance(p, bytes) else p.encode() for p in parts)).hexdigest()


def digest_right(f, password, method, body):
    tail = [hashlib.md5(body).hexdigest()] if f["qop"] == "auth-int" else []
    ha1 = h(f["username"], f["realm"], password)
    good = h(ha1, f["nonce"], f["nc"], f["cnonce"], f["qop"], h(method, f["uri"], *tail)) == f["response"]
    return good, lambda content: h(ha1, f["nonce"], f["nc"], f["cnonce"], f["qop"],
                                   h("", f["uri"], *([hashlib.md5(content).hexdigest()] if tail else [])))


class Carrier:
    """What the servers know. The switches make them behave as real ones may."""
    def __init__(self):
        self.sqn, self.sessions, self.nonces, self.log = 64, {}, {}, []
        self.elements, self.etag = {}, 1
        self.naf = "localhost"
        self.lifetime, self.lie, self.forget_keys, self.status, self.conflict = "2099-01-01T00:00:00Z", False, False, None, None
        self.login, self.suite, self.close_each, self.realm = "gba", None, False, None
        self.key_refusal, self.coding = None, None
        self.tag, self.unmatched, self.deaf = '"%d"', False, False   # deaf: 200 to a change that is not made

    def vector(self):
        self.sqn += 1
        rand, sqn, amf = os.urandom(16), self.sqn.to_bytes(6, "big"), b"\x80\0"
        mac, res, ck, ik, ak, _, _ = milenage(rand, sqn, amf)
        nonce = base64.b64encode(rand + xor(sqn, ak) + amf + mac).decode()
        self.nonces[nonce] = rand, res, ck + ik
        return nonce


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    @property
    def carrier(self):
        return self.server.carrier

    def reply(self, status, body=b"", **headers):
        self.send_response(status)
        for name, text in headers.items():
            self.send_header(name.replace("_", "-"), text)
        self.send_header("Content-Length", str(len(body)))
        if self.carrier.close_each:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))


class KeyServer(Handler):
    def do_GET(self):
        c, f = self.carrier, fields(self.headers["Authorization"])
        c.log.append(("bsf", self.headers["User-Agent"], self.headers["Host"], self.path, self.headers["X-TMUS-IMEI"]))
        if c.key_refusal:
            return self.reply(403, c.key_refusal, X_Reason="42")
        realm = "bsf.ims.example.net"
        ask = lambda: self.reply(401, WWW_Authenticate=f'Digest realm="{realm}", nonce="{c.vector()}", algorithm=AKAv1-MD5, '
                                                        'qop="auth-int", opaque="abc"')
        if not f.get("nonce"):
            assert f["username"].startswith(IMSI + "@") and f["uri"] == "/"
            return ask()
        rand, res, ks = c.nonces.pop(f["nonce"])
        if f.get("auts"):                                       # RFC 3310 3.4: answered with an empty password
            auts = base64.b64decode(f["auts"])
            assert digest_right(f, b"", "GET", b"")[0] and len(auts) == 14
            c.sqn = int.from_bytes(xor(auts[:6], milenage(rand, bytes(6), b"\0\0")[5]), "big")
            return ask()
        good, proof = digest_right(f, res, "GET", b"")
        assert f["opaque"] == "abc"
        if not good:
            return self.reply(403)
        btid = base64.b64encode(rand).decode() + "@" + realm
        c.sessions[btid] = ks, rand, f["username"]
        body = (f'<?xml version="1.0"?><BootstrappingInfo xmlns="uri:3gpp-gba"><btid>{btid}</btid>'
                f"<lifetime>{c.lifetime}</lifetime></BootstrappingInfo>").encode()
        self.reply(200, body, Authentication_Info=f'rspauth="{"0" * 32 if c.lie else proof(body)}", qop=auth-int')


def pack(text, coding):
    """The text in a Content-Encoding, by the wbits of each ("bare": deflate without zlib's frame, as some servers send it)."""
    packer = zlib.compressobj(wbits={"gzip": 31, "x-gzip": 31, "deflate": 15, "bare": -15}[coding])
    return packer.compress(text) + packer.flush()


class SettingsServer(Handler):
    def let_in(self, body):
        c, f = self.carrier, fields(self.headers["Authorization"])
        if c.login == "none":
            return True
        if c.login == "aka":
            if f.get("nonce") in c.nonces and digest_right(f, c.nonces.pop(f["nonce"])[1], self.command, body)[0]:
                return True
            self.reply(401, WWW_Authenticate=f'Digest realm="{c.naf}", nonce="{c.vector()}", algorithm=AKAv1-MD5, qop="auth"')
            return False
        if c.forget_keys:
            c.sessions.clear()
            c.forget_keys = False
        if f.get("username") in c.sessions:
            ks, rand, impi = c.sessions[f["username"]]
            suite = c.suite or bytes.fromhex(SUITES[self.connection.cipher()[0]])
            naf_id = c.naf.encode() + b"\x01\x00\x01" + suite
            s = b"\x01" + b"gba-me" + b"\x00\x06" + rand + b"\x00\x10" + impi.encode() + bytes((0, len(impi)))
            s += naf_id + bytes((0, len(naf_id)))
            key = base64.b64encode(hmac.new(ks, s, "sha256").digest())
            if digest_right(f, key, self.command, body)[0]:
                assert f["uri"] == self.path and f["opaque"] == "xyz"
                return True
        realm = c.realm or f"3GPP-bootstrapping@{c.naf};3GPP-bootstrapping-uicc@{c.naf}"
        self.reply(401, WWW_Authenticate=f'Digest realm="{realm}", nonce="{os.urandom(8).hex()}", algorithm=MD5, '
                                         'qop="auth,auth-int", opaque="xyz"')
        return False

    def serve(self):
        c, body = self.carrier, self.body()
        if not self.let_in(body):
            return
        if self.headers["Accept-Encoding"] != "*":              # as T-Mobile US answers http.client's own "identity"
            return self.reply(406, b"<h1>Not acceptable</h1>")
        user, _, node = self.path.partition("/simservs.xml/~~/simservs/")
        c.log.append((self.command, user, node, body, dict(self.headers)))
        if c.status:
            return self.reply(c.status, b"<xcap-error/>")
        name, _, attribute = node.partition("/@")
        if name not in c.elements:
            return self.reply(404)
        if self.command == "PUT":
            if c.conflict:
                c.elements[name], c.conflict = c.conflict, None
                c.etag += 1
            asked = self.headers["If-Match"]                    # a weak one matches nothing (RFC 9110 13.1.1)
            if asked and (c.unmatched or asked.startswith("W/") or asked != c.tag % c.etag):
                return self.reply(412)
            if c.deaf:
                return self.reply(200)
            if attribute:
                assert self.headers["Content-Type"] == "application/xcap-att+xml"
                c.elements[name] = re.sub(rb'active="\w+"', b'active="' + body + b'"', c.elements[name])
            else:
                assert self.headers["Content-Type"] == "application/xcap-el+xml"
                c.elements[name] = body
            c.etag += 1
            return self.reply(200, ETag=c.tag % c.etag)
        text, coding = c.elements[name], {}
        if c.coding:                                            # a name and a way to pack, or a name and the very bytes
            label, way = c.coding
            text, coding = way if isinstance(way, bytes) else pack(text, way), {"Content_Encoding": label}
        self.reply(200, text, ETag=c.tag % c.etag, Content_Type="application/xcap-el+xml", **coding)

    do_GET = do_PUT = serve


SUITES = {"ECDHE-RSA-AES256-GCM-SHA384": "c030", "ECDHE-RSA-AES128-GCM-SHA256": "c02f", "AES128-SHA": "002f"}     # IANA


def certificate(folder, name="localhost"):
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={name}",
                    "-addext", f"subjectAltName=DNS:{name}", "-keyout", f"{folder}/key", "-out", f"{folder}/cert"],
                   check=True, stderr=subprocess.DEVNULL)


def start(carrier, handler, folder=None):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.carrier = carrier
    if folder:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(f"{folder}/cert", f"{folder}/key")
        context.set_ciphers("ECDHE-RSA-AES128-GCM-SHA256")
        server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
