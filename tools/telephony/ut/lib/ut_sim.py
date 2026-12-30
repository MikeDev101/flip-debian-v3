"""The SIM, for the call settings kept in the network (flip-ut): who the subscriber is to IMS, and the AKA answer.

Every command goes through the modem's one socket (/run/flip-modem.sock, the protocol of flip-modemd), so nothing here
opens the modem's port beside ModemManager. The card is used on a logical channel of its own (3GPP 27.007 +CCHO, +CGLA,
+CCHC), which leaves the modem's own channel as it was. Files and AUTHENTICATE: 3GPP 31.102 and 31.103.
Nothing read here is logged: callers get values, errors name the step only."""
import os
import re
import socket
from contextlib import contextmanager

ISIM, USIM = "A0000000871004", "A0000000871002"          # the start of an application's name selects it


class SimError(Exception):
    pass


class NoApplication(SimError):
    """The card has no such application, or no channel for it."""


class Resync(SimError):
    """The card's sequence number is ahead; AUTS tells the network."""
    def __init__(self, auts):
        super().__init__("SIM wants resynchronisation")
        self.auts = auts


def modem(command, timeout=60):
    """One command; its answer's lines, the last of which is final."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        try:
            s.connect(os.environ.get("FLIP_MODEM_SOCK", "/run/flip-modem.sock"))
            s.sendall(command.encode("ascii") + b"\n")
            s.shutdown(socket.SHUT_WR)
            data = b""
            while part := s.recv(4096):
                data += part
                if len(data) > 1 << 16:
                    raise SimError("modem answer too long")
        except OSError as e:
            raise SimError("modem not available") from e
    return [line for line in data.decode("ascii", "replace").splitlines() if line.strip()]


def value(command, pattern):
    lines = modem(command)
    if lines and lines[-1].strip() == "OK":
        for line in lines[:-1]:
            if match := re.search(pattern, line.strip(), re.ASCII):
                return match
    raise SimError(command[:7] + " refused")


def imei():
    return value("AT+CGSN", r"^(?:\+CGSN:\s*)?\"?(\d{15})\"?$")[1]


def tlvs(data):
    """BER-TLV with one-byte tags, as 31.102 uses here; a cut or odd one ends the list."""
    at = 0
    while at + 2 <= len(data) and data[at] not in (0x00, 0xFF):
        tag, length, at = data[at], data[at + 1], at + 2
        if length == 0x81 and at < len(data):
            length, at = data[at], at + 1
        if at + length > len(data):
            return
        yield tag, data[at:at + length]
        at += length


class Application:
    def __init__(self, channel):
        self.channel = channel

    def send(self, instruction, p1, p2, data=b"", expect=None):
        """An APDU on this channel (CLA carries the channel: ETSI 102.221 10.1.1). (answer, SW1, SW2)"""
        cla = self.channel if self.channel < 4 else 0x40 | (self.channel - 4)
        apdu = bytes((cla, instruction, p1, p2)) + (bytes((len(data),)) + data if data else b"")
        apdu += b"" if expect is None else bytes((expect,))
        text = apdu.hex().upper()
        match = value(f'AT+CGLA={self.channel},{len(text)},"{text}"', r'^\+CGLA:\s*\d+\s*,\s*"?([0-9A-Fa-f]{4,})"?$')
        try:
            answer = bytes.fromhex(match[1])
        except ValueError as e:
            raise SimError("SIM answer cut short") from e
        return answer[:-2], answer[-2], answer[-1]

    def ask(self, instruction, p1, p2, data=b"", expect=None):
        """send(), following 61xx (more to fetch) and 6Cxx (the right length)."""
        answer, sw1, sw2 = self.send(instruction, p1, p2, data, expect)
        if sw1 == 0x6C:
            answer, sw1, sw2 = self.send(instruction, p1, p2, data, sw2)
        for _ in range(16):
            if sw1 != 0x61:
                break
            more, sw1, sw2 = self.send(0xC0, 0, 0, expect=sw2)
            answer += more
        return answer, sw1 << 8 | sw2

    def select(self, file):
        return self.ask(0xA4, 0x00, 0x04, bytes.fromhex(file), 0)[1] == 0x9000

    def read(self, file):
        answer, sw = self.ask(0xB0, 0, 0, expect=0) if self.select(file) else (b"", 0)
        return answer if sw == 0x9000 else b""

    def records(self, file, most=10):
        for record in range(1, most + 1) if self.select(file) else ():
            answer, sw = self.ask(0xB2, record, 0x04, expect=0)
            if sw != 0x9000:
                return
            yield answer

    def authenticate(self, rand, autn):
        """RES, CK, IK of the 3G context (31.102 7.1.2.1)."""
        answer, sw = self.ask(0x88, 0x00, 0x81, b"\x10" + rand + b"\x10" + autn, 0)
        if sw == 0x9862:
            raise SimError("SIM refused the network's key (MAC)")
        if sw != 0x9000 or not answer:
            raise SimError(f"SIM authentication refused ({sw:04X})")
        parts, at = [], 1
        while at < len(answer):
            length = answer[at]
            parts.append(answer[at + 1:at + 1 + length])
            at += 1 + length
        if answer[0] == 0xDC and parts and len(parts[0]) == 14:
            raise Resync(parts[0])
        if answer[0] != 0xDB or len(parts) < 3 or not 4 <= len(parts[0]) <= 16 or len(parts[1]) != 16 or len(parts[2]) != 16:
            raise SimError("SIM authentication answer not understood")
        return parts[0], parts[1], parts[2]


@contextmanager
def application(name):
    try:
        match = value(f'AT+CCHO="{name}"', r"^(?:\+CCHO:\s*)?(\d{1,2})$")
    except SimError as e:
        raise NoApplication("no such SIM application") from e
    channel = int(match[1])
    if not 1 <= channel <= 19:
        raise NoApplication("no SIM channel")
    try:
        yield Application(channel)
    finally:
        modem(f"AT+CCHC={channel}")


def text(data):
    """The text of an ISIM file: one TLV 80 (31.103)."""
    for tag, content in tlvs(data):
        if tag == 0x80:
            try:
                return content.decode("ascii").strip("\0")
            except UnicodeDecodeError:
                return ""
    return ""


class Identity:
    """imsi; application the keys come from; impi (private name), domain and impu (public names)."""
    def __init__(self):
        self.imsi = value("AT+CIMI", r"^(?:\+CIMI:\s*)?\"?(\d{14,15})\"?$")[1]
        self.application, self.impus = ISIM, []
        try:
            with application(ISIM) as card:
                self.impi = text(card.read("6F02"))
                self.domain = text(card.read("6F03"))
                self.impus = [name for record in card.records("6F04") if (name := text(record)).startswith("sip:")]
            if self.impi and self.impus:
                self.domain = self.impi.partition("@")[2] or self.domain
                self.mnc = None
                return
        except NoApplication:
            pass
        # 23.003 13: a card without ISIM (or with an empty one) is known by its IMSI
        self.application = USIM
        with application(USIM) as card:
            ad = card.read("6FAD")
        digits = ad[3] & 15 if len(ad) > 3 and ad[3] & 15 in (2, 3) else 2
        self.mnc = self.imsi[3:3 + digits].zfill(3)
        self.domain = f"ims.mnc{self.mnc}.mcc{self.imsi[:3]}.3gppnetwork.org"
        self.impi = f"{self.imsi}@{self.domain}"
        self.impus = ["sip:" + self.impi]

    def authenticate(self, rand, autn):
        with application(self.application) as card:
            return card.authenticate(rand, autn)
