#!/usr/bin/env python3
"""Stand-in ePDG for volte-bench: an IKEv2 responder that takes a Wi-Fi calling client through EAP-AKA to a tunnel.

  epdg.py RECORD_FILE ADDRESS CERT_DIR     listens on UDP ports 500 and 4500 of the address
  epdg.py --certificates CERT_DIR CA_FILE  makes the server's certificate and the CA the client has to trust

It records every datagram (hex) and every decoded step. The AKA vector is the invented one the bench's SIM answers use
(same RAND and AUTN as sip_registrar.py), and the certificates are throwaways. Here the client's response and
its AUTH are really checked. The kernel of its network namespace carries the tunnel (ESP without UDP encapsulation), so
the client reaches the addresses of that namespace, such as the P-CSCF, through it. It speaks for no real network.
AES-CBC with HMAC-SHA1/SHA2-256 only; no fragmentation, cookies, rekeying or EAP-AKA'.
"""
import datetime, hashlib, hmac, os, pathlib, selectors, socket, struct, subprocess, sys, time
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

RAND, AUTN = bytes(range(16)), bytes(range(16, 32))
RES, CK, IK = bytes(range(1, 9)), bytes(range(0x20, 0x30)), bytes(range(0x30, 0x40))
NAME = 'epdg.epc.mnc001.mcc001.pub.3gppnetwork.org'
INNER4, INNER6, PCSCF4, PCSCF6 = '10.45.1.3', 'fd45:1::3', '10.45.0.2', 'fd45::2'
# Payload types
SA, KE, IDI, IDR, CERT, AUTH, NONCE, NOTIFY, DELETE, TSI, TSR, SK, CP, EAP = 33, 34, 35, 36, 37, 39, 40, 41, 42, 44, 45, 46, 47, 48
NAMES = {33: 'SA', 34: 'KE', 35: 'IDi', 36: 'IDr', 37: 'CERT', 38: 'CERTREQ', 39: 'AUTH', 40: 'Nonce', 41: 'Notify',
         42: 'Delete', 43: 'Vendor', 44: 'TSi', 45: 'TSr', 46: 'SK', 47: 'CP', 48: 'EAP'}
PRIMES = {2: int('FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DDEF9519B3CD3A431B'
                 '302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7EDEE386BFB5A899FA5AE9F24117C4B1FE6'
                 '49286651ECE65381FFFFFFFFFFFFFFFF', 16),
          14: int('FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DDEF9519B3CD3A431B'
                  '302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7EDEE386BFB5A899FA5AE9F24117C4B1FE6'
                  '49286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F83655D23DCA3AD961C62F356208552BB9ED529077096966D'
                  '670C354E4ABC9804F1746C08CA18217C32905E462E36CE3BE39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF695581718'
                  '3995497CEA956AE515D2261898FA051015728E5A8AACAA68FFFFFFFFFFFFFFFF', 16)}
HASH = {2: hashlib.sha1, 5: hashlib.sha256}           # PRF id
MAC = {2: (hashlib.sha1, 20, 12), 12: (hashlib.sha256, 32, 16)}  # integrity id: hash, key length, tag length


def sha1_block(block):
    """SHA-1's compression of one block from its initial state, without padding: G of the FIPS 186-2 generator."""
    rol = lambda x, n: ((x << n) | (x >> (32 - n))) & 0xffffffff
    w = list(struct.unpack('>16I', block))
    for i in range(16, 80):
        w.append(rol(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1))
    start = (0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476, 0xc3d2e1f0)
    a, b, c, d, e = start
    for i, x in enumerate(w):
        f, k = [((b & c) | (~b & d), 0x5a827999), (b ^ c ^ d, 0x6ed9eba1),
                ((b & c) | (b & d) | (c & d), 0x8f1bbcdc), (b ^ c ^ d, 0xca62c1d6)][i // 20]
        a, b, c, d, e = (rol(a, 5) + f + e + k + x) & 0xffffffff, a, rol(b, 30), c, d
    return struct.pack('>5I', *((s + v) & 0xffffffff for s, v in zip(start, (a, b, c, d, e))))


def aka_keys(identity):
    """K_aut and MSK of EAP-AKA (RFC 4187, section 7)."""
    xkey, out = hashlib.sha1(identity + IK + CK).digest(), b''
    for _ in range(8):
        w = sha1_block(xkey + bytes(44))
        xkey = ((1 + int.from_bytes(xkey, 'big') + int.from_bytes(w, 'big')) % (1 << 160)).to_bytes(20, 'big')
        out += w
    return out[16:32], out[32:96]


def chain(payloads):
    out = b''
    for i, (_, body) in enumerate(payloads):
        following = payloads[i + 1][0] if i + 1 < len(payloads) else 0
        out += struct.pack('>BBH', following, 0, len(body) + 4) + body
    return out


def split(kind, data):
    while kind:
        if len(data) < 4:
            raise ValueError('short payload')
        following, _, size = struct.unpack_from('>BBH', data)
        if not 4 <= size <= len(data):
            raise ValueError('bad payload length')
        yield kind, data[4:size], following
        kind, data = following, data[size:]


def choose(body, have):
    """Our answer to an SA payload: the first proposal, with its first usable transform of each type."""
    while body:
        _, _, size, number, protocol, spi_size, count = struct.unpack_from('>BBHBBBB', body)
        spi, data, picked = body[8:8 + spi_size], body[8 + spi_size:size], {}
        for _ in range(count):
            _, _, length, kind, _, ident = struct.unpack_from('>BBHBBH', data)
            attrs, data = data[8:length], data[length:]
            if ident in have[kind]:
                picked.setdefault(kind, (ident, attrs))
            else:
                picked.setdefault(('unknown', kind), ident)
        kinds = {k for k in picked if isinstance(k, int)}
        if all(k[1] in kinds for k in picked if isinstance(k, tuple)):
            return number, protocol, spi, {k: picked[k] for k in sorted(kinds)}
        body = body[size:]
    return None


def sa_body(number, protocol, spi, picked):
    data = b''
    for i, (kind, (ident, attrs)) in enumerate(picked.items()):
        data += struct.pack('>BBHBBH', 0 if i == len(picked) - 1 else 3, 0, 8 + len(attrs), kind, 0, ident) + attrs
    return struct.pack('>BBHBBBB', 0, 0, 8 + len(spi) + len(data), number, protocol, len(spi), len(picked)) + spi + data


def key_bits(attrs):
    return struct.unpack('>H', attrs[2:4])[0] if attrs[:2] == b'\x80\x0e' else 128


class Session:
    def __init__(self, server, spi_i):
        self.server, self.spi_i, self.spi_r = server, spi_i, os.urandom(8)
        self.nonce_r, self.replies, self.step = os.urandom(32), {}, 'init'

    def log(self, text):
        self.server.log('  ' + text)

    def prf(self, key, data):
        return hmac.new(key, data, self.hash).digest()

    def derive(self, key, seed, sizes):
        """Keys of these sizes from prf+ (RFC 7296, section 2.13)."""
        stream, block, count, keys = b'', b'', 1, []
        while len(stream) < sum(sizes):
            block = self.prf(key, block + seed + bytes([count]))
            stream, count = stream + block, count + 1
        for n in sizes:
            keys.append(stream[:n]); stream = stream[n:]
        return keys

    def tunnel(self, picked, spi_out, spi_in):
        """Hand the child SA to the kernel: traffic to the inner addresses goes into the tunnel."""
        enc = key_bits(picked[1][1]) // 8
        _, mac_key, tag = MAC[picked[3][0]]
        name = {2: 'hmac(sha1)', 12: 'hmac(sha256)'}[picked[3][0]]
        ei, ai, er, ar = self.derive(self.d, self.nonce_i + self.nonce_r, [enc, mac_key] * 2)
        here, there = self.local[0], self.peer[0]
        for src, dst, spi, e, a in ((there, here, spi_in, ei, ai), (here, there, spi_out, er, ar)):
            subprocess.run(['ip', 'xfrm', 'state', 'add', 'src', src, 'dst', dst, 'proto', 'esp', 'spi', '0x' + spi.hex(),
                            'reqid', '9', 'mode', 'tunnel', 'flag', 'af-unspec', 'auth-trunc', name, '0x' + a.hex(),
                            str(tag * 8), 'enc', 'cbc(aes)', '0x' + e.hex()], check=True)
        for inner, everything in ((INNER4 + '/32', '0.0.0.0/0'), (INNER6 + '/128', '::/0')):
            for way, src, dst, outer in (('in', inner, everything, (there, here)), ('out', everything, inner, (here, there))):
                subprocess.run(['ip', 'xfrm', 'policy', 'update', 'src', src, 'dst', dst, 'dir', way, 'tmpl', 'src', outer[0],
                                'dst', outer[1], 'proto', 'esp', 'reqid', '9', 'mode', 'tunnel'], check=True)

    def init(self, raw, parts, local, peer):
        self.local, self.peer = local, peer
        chosen = choose(parts[SA][0], {1: {12}, 2: HASH, 3: MAC, 4: PRIMES, 5: {0}})
        group = struct.unpack_from('>H', parts[KE][0])[0]
        if not chosen or 4 not in chosen[3]:
            self.log('no usable proposal: ' + parts[SA][0].hex())
            return [(NOTIFY, struct.pack('>BBH', 0, 0, 14))]
        self.picked = chosen[3]
        self.log('chosen ' + str({k: v[0] for k, v in self.picked.items()}))
        wanted = self.picked[4][0]
        if group != wanted:
            return [(NOTIFY, struct.pack('>BBHH', 0, 0, 17, wanted))]
        prime = PRIMES[group]
        size = (prime.bit_length() + 7) // 8
        secret = int.from_bytes(os.urandom(32), 'big')
        shared = pow(int.from_bytes(parts[KE][0][4:], 'big'), secret, prime).to_bytes(size, 'big')
        self.nonce_i, self.init_request = parts[NONCE][0], raw
        self.hash = HASH[self.picked[2][0]]
        mac_hash, mac_key, self.tag = MAC[self.picked[3][0]]
        self.mac = lambda key, data: hmac.new(key, data, mac_hash).digest()[:self.tag]
        enc = key_bits(self.picked[1][1]) // 8
        seed = self.nonce_i + self.nonce_r + self.spi_i + self.spi_r
        skeyseed = self.prf(self.nonce_i + self.nonce_r, shared)
        own = self.hash().digest_size
        keys = self.derive(skeyseed, seed, [own, mac_key, mac_key, enc, enc, own, own])
        self.d, self.ai, self.ar, self.ei, self.er, self.pi, self.pr = keys
        self.step = 'auth'
        nat = lambda a, p: hashlib.sha1(self.spi_i + self.spi_r + socket.inet_aton(a) + struct.pack('>H', p)).digest()
        return [(SA, sa_body(*chosen)),
                (KE, struct.pack('>HH', group, 0) + pow(2, secret, prime).to_bytes(size, 'big')),
                (NONCE, self.nonce_r),
                (NOTIFY, struct.pack('>BBH', 0, 0, 16388) + nat(*local)),
                (NOTIFY, struct.pack('>BBH', 0, 0, 16389) + nat(*peer))]

    def decrypt(self, raw, body):
        if not hmac.compare_digest(self.mac(self.ai, raw[:-self.tag]), raw[-self.tag:]):
            raise ValueError('bad message checksum')
        plain = Cipher(algorithms.AES(self.ei), modes.CBC(body[:16])).decryptor().update(body[16:-self.tag])
        return plain[:-1 - plain[-1]]

    def encrypt(self, exchange, message_id, payloads):
        data = chain(payloads)
        pad = -(len(data) + 1) % 16
        iv = os.urandom(16)
        data = Cipher(algorithms.AES(self.er), modes.CBC(iv)).encryptor().update(data + bytes(pad) + bytes([pad]))
        size = 4 + 16 + len(data) + self.tag
        out = (self.spi_i + self.spi_r + struct.pack('>BBBBII', SK, 0x20, exchange, 0x20, message_id, 28 + size)
               + struct.pack('>BBH', payloads[0][0] if payloads else 0, 0, size) + iv + data)
        return out + self.mac(self.ar, out)

    def eap_aka(self, code, subtype, attributes):
        """An EAP-AKA packet with its AT_MAC."""
        size = 8 + len(attributes) + 20
        packet = struct.pack('>BBHBBH', code, self.eap_id, size, 23, subtype, 0) + attributes + b'\x0b\x05\0\0'
        return packet + hmac.new(self.k_aut, packet + bytes(16), hashlib.sha1).digest()[:16]

    def auth(self, parts):
        if self.step == 'auth':
            self.id_i, self.first = parts[IDI][0], parts
            self.log(f'IDi type {self.id_i[0]} {self.id_i[4:]!r}')
            if IDR in parts:
                self.log(f'IDr asked type {parts[IDR][0][0]} {parts[IDR][0][4:]!r}')
            if CP in parts:
                self.log('CP asked ' + str(self.cp_types(parts[CP][0])))
            if AUTH in parts:
                self.log('client sent AUTH at once, so no EAP'); return [self.failed()]
            self.eap_id, self.step = 1, 'identity'
            self.id_r = b'\x02\0\0\0' + NAME.encode()
            signed = self.init_reply + self.nonce_i + self.prf(self.pr, self.id_r)
            return [(IDR, self.id_r), (CERT, b'\x04' + self.server.cert),
                    (AUTH, b'\x01\0\0\0' + self.server.key.sign(signed, padding.PKCS1v15(), hashes.SHA1())),
                    (EAP, struct.pack('>BBHB', 1, self.eap_id, 5, 1))]
        if self.step == 'final':
            octets = self.init_request + self.nonce_r + self.prf(self.pi, self.id_i)
            good = hmac.compare_digest(parts[AUTH][0], b'\x02\0\0\0' + self.keyed(octets))
            self.log('client AUTH ' + ('correct' if good else 'WRONG'))
            return self.child() if good else [self.failed()]
        eap = parts[EAP][0]
        code, ident, _, kind = struct.unpack_from('>BBHB', eap + b'\0')
        self.log(f'EAP code {code} type {kind} {eap[5:].hex()}')
        if code != 2 or ident != self.eap_id:
            return [self.failed()]
        if self.step == 'identity' and kind == 1:
            self.identity, self.step, self.eap_id = eap[5:], 'challenge', 2
            self.log(f'identity {self.identity!r}')
            self.k_aut, self.msk = aka_keys(self.identity)
            return [(EAP, self.eap_aka(1, 1, b'\x01\x05\0\0' + RAND + b'\x02\x05\0\0' + AUTN))]
        if self.step == 'challenge' and kind == 23 and eap[5] == 1:
            at = eap[8:]
            attributes, offset = {}, 8
            while at:
                size = at[1] * 4
                if not 0 < size <= len(at):
                    raise ValueError('bad EAP attribute')
                attributes[at[0]] = (at[2:size], offset)
                at, offset = at[size:], offset + size
            res, mac = attributes[3][0], attributes[11]
            bare = eap[:mac[1] + 4] + bytes(16) + eap[mac[1] + 20:]
            good_mac = hmac.compare_digest(hmac.new(self.k_aut, bare, hashlib.sha1).digest()[:16], mac[0][2:18])
            good_res = res[:2] == struct.pack('>H', len(RES) * 8) and res[2:2 + len(RES)] == RES
            self.log(f'AT_RES {"correct" if good_res else "WRONG"}, AT_MAC {"correct" if good_mac else "WRONG"}')
            if good_mac and good_res:
                self.step = 'final'
                return [(EAP, struct.pack('>BBH', 3, self.eap_id, 4))]
        return [(EAP, struct.pack('>BBH', 4, self.eap_id, 4)), self.failed()]

    def keyed(self, octets):
        return self.prf(self.prf(self.msk, b'Key Pad for IKEv2'), octets)

    def failed(self):
        self.step = 'failed'
        return (NOTIFY, struct.pack('>BBH', 0, 0, 24))

    @staticmethod
    def cp_types(body):
        out, data = [], body[4:]
        while len(data) >= 4:
            kind, size = struct.unpack_from('>HH', data)
            out.append((kind & 0x7fff, size)); data = data[4 + size:]
        return out

    def child(self):
        first, self.step = self.first, 'up'
        reply = [(AUTH, b'\x02\0\0\0' + self.keyed(self.init_reply + self.nonce_i + self.prf(self.pr, self.id_r)))]
        v4, v6 = socket.inet_aton, lambda a: socket.inet_pton(socket.AF_INET6, a)
        values = {1: v4(INNER4), 2: v4('255.255.255.0'), 3: v4(PCSCF4), 8: v6(INNER6) + b'\x40', 10: v6(PCSCF6),
                  20: v4(PCSCF4), 21: v6(PCSCF6)}
        asked = dict.fromkeys(k for k, _ in self.cp_types(first[CP][0])) if CP in first else {}
        given = [k for k in asked if k in values]
        if given:
            reply.append((CP, b'\x02\0\0\0' + b''.join(struct.pack('>HH', k, len(values[k])) + values[k] for k in given)))
        self.log(f'CP given {given}, not given {[k for k in asked if k not in values]}')
        chosen = choose(first[SA][0], {1: {12}, 3: MAC, 4: PRIMES, 5: {0}})
        if not chosen:
            self.log('no usable child proposal: ' + first[SA][0].hex())
            return reply + [(NOTIFY, struct.pack('>BBH', 0, 0, 14))]
        number, protocol, spi_out, picked = chosen
        spi_in = os.urandom(4)
        picked.pop(4, None)  # no key exchange of its own in IKE_AUTH
        self.log('child SA ' + str({k: v[0] for k, v in picked.items()}))
        self.tunnel(picked, spi_out, spi_in)
        return reply + [(SA, sa_body(number, protocol, spi_in, picked)),
                        (TSI, first[TSI][0]), (TSR, first[TSR][0])]

    def handle(self, raw, local, peer):
        kind, _, exchange, flags, message_id = struct.unpack_from('>BBBBI', raw, 16)
        if flags & 0x20 or not flags & 0x08:
            return None  # a response, or not from the initiator
        if message_id in self.replies:
            return self.replies[message_id]  # a retransmission
        parts = {}
        for part, body, following in split(kind, raw[28:]):
            if part == SK:
                self.log_parts(inner := list(split(following, self.decrypt(raw, body))))
                for p, b, _ in inner:
                    parts.setdefault(p, []).append(b)
                break
            parts.setdefault(part, []).append(body)
        if exchange == 34:
            answer = self.init(raw, parts, local, peer)
            data = chain(answer)
            reply = self.spi_i + (self.spi_r if self.step == 'auth' else bytes(8)) + struct.pack(
                '>BBBBII', answer[0][0], 0x20, 34, 0x20, message_id, 28 + len(data)) + data
            self.init_reply = reply
        else:
            answer = self.auth(parts) if exchange == 35 else []
            if exchange not in (35, 37):
                answer = [(NOTIFY, struct.pack('>BBH', 0, 0, 35))]  # NO_ADDITIONAL_SAS
            reply = self.encrypt(exchange, message_id, answer)
        self.replies[message_id] = reply
        self.log(f'answer {[NAMES.get(k, k) for k, _ in answer]}, step {self.step}')
        return reply

    def log_parts(self, inner):
        self.log('got ' + str([NAMES.get(k, k) for k, _, _ in inner]))
        for k, b, _ in inner:
            if k == NOTIFY:
                self.log(f'notify {struct.unpack_from(">H", b, 2)[0]} {b[4:].hex()}')
            elif k == DELETE:
                self.log('delete ' + b.hex())


def make_certificates(certs, ca_file):
    """A throwaway CA (ca_file) and the server certificate and key it signs, because charon checks the chain."""
    now = datetime.datetime.now(datetime.timezone.utc)
    name = lambda text: x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, text)])
    ca_key, key = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
    der = serialization.Encoding.DER
    for subject, public, extension, path in (
            ('volte-bench CA', ca_key, x509.BasicConstraints(True, None), ca_file),
            (NAME, key, x509.SubjectAlternativeName([x509.DNSName(NAME)]), certs / 'epdg.der')):
        cert = (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name('volte-bench CA'))
                .public_key(public.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30))
                .add_extension(extension, isinstance(extension, x509.BasicConstraints)).sign(ca_key, hashes.SHA256()))
        path.write_bytes(cert.public_bytes(der))
    (certs / 'epdg.key').write_bytes(key.private_bytes(der, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


class Server:
    def __init__(self, record, certs):
        self.record, self.sessions = record, {}
        self.key = serialization.load_der_private_key((certs / 'epdg.key').read_bytes(), None)
        self.cert = (certs / 'epdg.der').read_bytes()

    def log(self, text):
        self.record.write(f'{time.monotonic():.3f} {text}\n'); self.record.flush()

    def datagram(self, raw, local, peer):
        marker = b'\0\0\0\0' if local[1] == 4500 else b''
        self.log(f'{peer[0]}:{peer[1]} to {local[1]} {raw.hex()}')
        if not raw.startswith(marker) or len(raw) < 28 + len(marker):
            return None  # ESP or a keepalive
        raw = raw[len(marker):]
        spi = raw[:8]
        if spi not in self.sessions:
            if raw[18] != 34:
                return None
            self.sessions[spi] = Session(self, spi)
        try:
            reply = self.sessions[spi].handle(raw[:struct.unpack_from('>I', raw, 24)[0]], local, peer)
        except (KeyError, ValueError, IndexError, struct.error) as error:
            self.log(f'  not understood: {error!r}')
            return None
        return marker + reply if reply else None


def main():
    with open(sys.argv[1], 'a') as record:
        server, sel = Server(record, pathlib.Path(sys.argv[3])), selectors.DefaultSelector()
        for port in (500, 4500):
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind((sys.argv[2], port))
            sel.register(s, selectors.EVENT_READ)
        server.log('ready')
        while True:
            for key, _ in sel.select():
                raw, peer = key.fileobj.recvfrom(65535)
                reply = server.datagram(raw, key.fileobj.getsockname(), peer)
                if reply:
                    key.fileobj.sendto(reply, peer)


if __name__ == '__main__':
    if sys.argv[1] == '--certificates':
        make_certificates(*map(pathlib.Path, sys.argv[2:]))
    else:
        main()
