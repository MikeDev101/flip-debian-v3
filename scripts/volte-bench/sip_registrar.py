#!/usr/bin/env python3
"""Stand-in P-CSCF and registrar for volte-bench: answers REGISTER and records every byte it gets.

  sip_registrar.py RECORD_FILE ALG/EALG ADDRESS...    listens on UDP and TCP port 5060 of each address, and on the
                                                      protected ports 5062 and 5064

The first REGISTER gets 401 with an AKA challenge, one with an Authorization response gets 200. The response itself is
only recorded, never checked, so a 200 here says nothing about the AKA result. SUBSCRIBE gets 200 and one NOTIFY that
reports the registration as active. INVITE gets 100, 180 and 200 if it offers AMR-WB or AMR audio on a real port, else 488;
CALL_SECONDS after the ACK the call ends with BYE. The audio and RTCP ports send every packet straight back. PRACK, UPDATE, CANCEL and BYE get a plain
200, other requests 501.

A client that offers Security-Client (RFC 3329, 3GPP TS 33.203) gets ALG/EALG if that is in its offer, e.g.
hmac-sha-1-96/aes-cbc, and this end's four IPsec SAs are set up with the keys of the test SIM before the 401 goes out.
From then on the kernel drops what the client sends to the protected ports without IPsec or with other keys, and the
REGISTER with the response must come over them and repeat Security-Server in Security-Verify, else it gets 494.
"""
import base64, itertools, re, selectors, socket, subprocess, sys, time

RAND, AUTN = bytes(range(16)), bytes(range(16, 32))   # arbitrary test values, not from any SIM
CALL_SECONDS = 5
RTP_PORT = 40000
CK, IK = bytes(range(32, 48)), bytes(range(48, 64))  # what the test SIM answers to that challenge
PORT_C, PORT_S = 5062, 5064
NONCE = base64.b64encode(RAND + AUTN).decode()


def header(msg, *names):
    m = re.search(r'^(?:%s)[ \t]*:[ \t]*(.*)$' % '|'.join(names), msg, re.M | re.I)
    return m.group(1).strip() if m else ''


AUTH = {'hmac-md5-96': ('hmac(md5)', IK), 'hmac-sha-1-96': ('hmac(sha1)', IK + bytes(4))}  # TS 33.203 annex I
ENC = {'null': ('ecb(cipher_null)', b''), 'aes-cbc': ('cbc(aes)', CK), 'des-ede3-cbc': ('cbc(des3_ede)', CK + CK[:8])}
spis = itertools.count(0x1001)
agreed = {}  # Security-Server by client address


def agree(offers, choice, here, client):
    """Set up this end of the SAs for the offer that matches choice; the Security-Server value, or None."""
    for offer in offers.split(','):
        o = dict(p.strip().split('=', 1) for p in offer.split(';')[1:])
        if f"{o.get('alg')}/{o.get('ealg', 'null')}" == choice:
            break
    else:
        return None
    auth, enc = AUTH[o['alg']], ENC[o.get('ealg', 'null')]
    spi_c, spi_s = next(spis), next(spis)
    bits = 128 if ':' in here else 32
    for ours, theirs, spi_in, spi_out in ((PORT_S, o['port-c'], spi_s, o['spi-c']), (PORT_C, o['port-s'], spi_c, o['spi-s'])):
        for way, src, sport, dst, dport, spi in (('in', client, theirs, here, ours, spi_in),
                                                 ('out', here, ours, client, theirs, spi_out)):
            subprocess.run(['ip', 'xfrm', 'state', 'add', 'src', src, 'dst', dst, 'proto', 'esp', 'spi', str(spi),
                            'reqid', str(spi_in), 'mode', 'transport', 'auth', auth[0], '0x' + auth[1].hex(),
                            'enc', enc[0], '0x' + enc[1].hex() if enc[1] else ''], check=True)
            for proto in ('tcp', 'udp'):
                subprocess.run(['ip', 'xfrm', 'policy', 'update', 'src', f'{src}/{bits}', 'dst', f'{dst}/{bits}',
                                'proto', proto, 'sport', str(sport), 'dport', str(dport), 'dir', way, 'tmpl', 'src', src,
                                'dst', dst, 'proto', 'esp', 'reqid', str(spi_in), 'mode', 'transport'], check=True)
    agreed[client] = (f"ipsec-3gpp;q=0.1;prot=esp;mod=trans;spi-c={spi_c};spi-s={spi_s};port-c={PORT_C};port-s={PORT_S};"
                      f"alg={o['alg']};ealg={o.get('ealg', 'null')}")
    return agreed[client]


def parts(value):
    return {p.strip() for p in value.split(';')}


def answer(raw, choice, here, port, client):
    """What to send for one request: the responses, then any request of ours. Nothing for what is not a request."""
    msg, _, body = raw.decode('utf-8', 'replace').replace('\r\n', '\n').partition('\n\n')
    start = re.match(r'([A-Z]+) (\S+) SIP/2\.0$', msg.split('\n')[0])
    if not start or start[1] == 'ACK':
        return []
    vias = re.findall(r'^(?:Via|v)[ \t]*:.*$', msg, re.M | re.I)
    to = header(msg, 'To', 't')
    extra, sdp = [], None
    if start[1] == 'SUBSCRIBE':
        status = '200 OK'
        extra = ['Contact: <sip:bench@10.45.0.2:5060>', 'Expires: 3600']
    elif start[1] == 'INVITE':
        sdp = sdp_answer(body)
        status = '200 OK' if sdp else '488 Not Acceptable Here'
        extra = ['Contact: <sip:bench@10.45.0.2:5060>', 'Content-Type: application/sdp'] if sdp else []
    elif start[1] in ('PRACK', 'UPDATE', 'CANCEL', 'BYE'):
        status = '200 OK'
    elif start[1] != 'REGISTER':
        status = '501 Not Implemented'
    elif re.search(r'\bresponse="[^"]+"', header(msg, 'Authorization')):
        status = '200 OK'
        if client in agreed and (port == 5060 or parts(header(msg, 'Security-Verify')) != parts(agreed[client])):
            status = '494 Security Agreement Required'
        uri = re.search(r'<([^>]+)>', to)
        extra = [f"Contact: {header(msg, 'Contact', 'm')}", 'Expires: 3600',
                 f"P-Associated-URI: <{uri[1] if uri else start[2]}>"]
    else:
        status = '401 Unauthorized'
        realm = start[2].split(':', 1)[-1].split(';')[0]
        extra = [f'WWW-Authenticate: Digest realm="{realm}",nonce="{NONCE}",algorithm=AKAv1-MD5,qop="auth"']
        if offers := header(msg, 'Security-Client'):
            if server := agree(offers, choice, here, client):
                extra.append(f'Security-Server: {server}')
            else:
                status, extra = '494 Security Agreement Required', []
    if ';tag=' not in to:
        to += ';tag=bench'

    def response(status, extra=(), body=''):
        lines = [f'SIP/2.0 {status}', *vias, f"From: {header(msg, 'From', 'f')}", f'To: {to}',
                 f"Call-ID: {header(msg, 'Call-ID', 'i')}", f"CSeq: {header(msg, 'CSeq')}", *extra,
                 f'Content-Length: {len(body)}']
        return ('\r\n'.join(lines) + '\r\n\r\n' + body).encode()

    out = [response(status, extra, sdp or '')]
    if sdp:
        out = [response('100 Trying'), response('180 Ringing', extra[:1])] + out
    if start[1] == 'SUBSCRIBE':
        out.append(reg_notify(msg, to))
    return out


def sdp_answer(offer):
    """An answer to an audio offer, with the offered payload types, or None if it has no port or no AMR codec."""
    audio = re.search(r'^m=audio (\d+) RTP/AVP((?: \d+)+)', offer, re.M)
    codec = audio and int(audio[1]) and (re.search(r'^a=rtpmap:(\d+) (AMR-WB/16000)', offer, re.M)
                                         or re.search(r'^a=rtpmap:(\d+) (AMR/8000)', offer, re.M))
    if not codec:
        return None
    use = [codec[0]] + re.findall(r'^a=rtpmap:\d+ telephone-event/%s.*$' % codec[2].split('/')[1], offer, re.M)[:1]
    use += [m[0] for u in list(use) for m in re.finditer(r'^a=fmtp:%s .*$' % re.match(r'a=rtpmap:(\d+)', u)[1], offer, re.M)]
    types = [re.match(r'a=rtpmap:(\d+)', u)[1] for u in use if u.startswith('a=rtpmap')]
    return '\r\n'.join(['v=0', 'o=- 1 1 IN IP4 10.45.0.2', 's=-', 'c=IN IP4 10.45.0.2', 't=0 0',
                        f"m=audio {RTP_PORT} RTP/AVP {' '.join(types)}", 'b=AS:41', *use, 'a=ptime:20', 'a=sendrecv', ''])


def bye(invite, ok):
    """The request that ends a call, from its INVITE and our 200 response."""
    contact = re.search(r'<([^>]+)>', header(invite, 'Contact', 'm'))[1]
    lines = [f'BYE {contact} SIP/2.0', 'Via: SIP/2.0/TCP 10.45.0.2:5060;branch=z9hG4bKbenchbye', 'Max-Forwards: 70',
             f"From: {header(ok, 'To')}", f"To: {header(ok, 'From')}", f"Call-ID: {header(ok, 'Call-ID')}", 'CSeq: 1 BYE',
             'Content-Length: 0']
    return ('\r\n'.join(lines) + '\r\n\r\n').encode()


def reg_notify(msg, to):
    """The registration state (RFC 3680) that follows a SUBSCRIBE, in the same dialog."""
    contact = re.search(r'<([^>]+)>', header(msg, 'Contact', 'm'))[1]
    aor = re.search(r'<([^>]+)>', to)[1]
    body = ('<?xml version="1.0"?>\r\n<reginfo xmlns="urn:ietf:params:xml:ns:reginfo" version="0" state="full">'
            f'<registration aor="{aor}" id="a1" state="active"><contact id="c1" state="active" event="registered">'
            f'<uri>{contact}</uri></contact></registration></reginfo>\r\n')
    lines = [f'NOTIFY {contact} SIP/2.0', 'Via: SIP/2.0/TCP 10.45.0.2:5060;branch=z9hG4bKbenchnotify', 'Max-Forwards: 70',
             f'From: {to}', f"To: {header(msg, 'From', 'f')}", f"Call-ID: {header(msg, 'Call-ID', 'i')}", 'CSeq: 1 NOTIFY',
             'Contact: <sip:bench@10.45.0.2:5060>', 'Event: reg', 'Subscription-State: active;expires=3600',
             'Content-Type: application/reginfo+xml', f'Content-Length: {len(body)}']
    return ('\r\n'.join(lines) + '\r\n\r\n' + body).encode()


def take_requests(buf):
    """Remove the complete messages from a TCP receive buffer and return them."""
    out = []
    while (end := buf.find(b'\r\n\r\n')) >= 0:
        size = header(buf[:end].decode('utf-8', 'replace').replace('\r\n', '\n'), 'Content-Length', 'l')
        total = end + 4 + (int(size) if size.isdigit() else 0)
        if len(buf) < total:
            break
        out.append(bytes(buf[:total])); del buf[:total]
    return out


def serve(record, choice, addresses):
    sel = selectors.DefaultSelector()
    for a, port in itertools.product(addresses, (5060, PORT_C, PORT_S)):
        family = socket.AF_INET6 if ':' in a else socket.AF_INET
        for kind in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
            s = socket.socket(family, kind); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((a, port))
            if kind == socket.SOCK_STREAM:
                s.listen(8)
            sel.register(s, selectors.EVENT_READ, 'udp' if kind == socket.SOCK_DGRAM else 'listen')
    for a, port in itertools.product(addresses, (RTP_PORT, RTP_PORT + 1)):
        s = socket.socket(socket.AF_INET6 if ':' in a else socket.AF_INET, socket.SOCK_DGRAM)
        s.bind((a, port)); sel.register(s, selectors.EVENT_READ, 'echo')

    def note(direction, peer, data):
        record.write(f'--- {time.monotonic():.3f} {direction} {peer}\n'.encode() + data + b'\n'); record.flush()

    calls, due = {}, []  # BYE by Call-ID, until the ACK; then (time, peer, send, BYE)
    while True:
        while due and due[0][0] <= time.monotonic():
            _, peer, send, request = due.pop(0)
            try:
                send(request); note('out', peer, request)
            except OSError as e:
                note('send-failed', peer, str(e).encode())
        for key, _ in sel.select(max(0, due[0][0] - time.monotonic()) if due else None):
            s = key.fileobj
            if key.data == 'listen':
                conn, peer = s.accept(); note('tcp-open', peer, b'')
                sel.register(conn, selectors.EVENT_READ, bytearray()); continue
            if key.data == 'echo':
                data, peer = s.recvfrom(65535); s.sendto(data, peer)
                note(f'audio:{s.getsockname()[1]}', peer, data.hex().encode()); continue
            if key.data == 'udp':
                data, peer = s.recvfrom(65535); msgs = [data]; send = lambda r, s=s, p=peer: s.sendto(r, p)
            else:
                try:
                    data = s.recv(65535); peer = s.getpeername()
                except OSError:
                    data = b''
                if not data:
                    note('tcp-close', '', b''); sel.unregister(s); s.close(); continue
                key.data.extend(data); msgs = take_requests(key.data); send = s.sendall
            note(f'in:{s.getsockname()[1]}', peer, data)
            for m in msgs:
                text = m.decode('utf-8', 'replace').replace('\r\n', '\n')
                if text.startswith(('ACK ', 'BYE ')):
                    if (end := calls.pop(header(text, 'Call-ID', 'i'), None)) and text[0] == 'A':
                        due.append((time.monotonic() + CALL_SECONDS, peer, send, end))
                here, port = s.getsockname()[:2]
                for r in answer(m, choice, here, port, peer[0]):
                    note('out', peer, r); send(r)
                    if text.startswith('INVITE ') and r.startswith(b'SIP/2.0 200'):
                        ok = r.decode().replace('\r\n', '\n')
                        calls[header(ok, 'Call-ID')] = bye(text, ok)


if __name__ == '__main__':
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    with open(sys.argv[1], 'ab') as f:
        serve(f, sys.argv[2], sys.argv[3:])
