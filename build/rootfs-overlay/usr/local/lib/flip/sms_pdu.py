"""Bounded 3GPP SMS DELIVER/STATUS-REPORT decoding; no modem or filesystem I/O."""
from datetime import datetime, timedelta, timezone
import math

GSM = ("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ"
       " !\"#¤%&'()*+,-./0123456789:;<=>?¡"
       "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà")
EXT = {10: "\f", 20: "^", 40: "{", 41: "}", 47: "\\", 60: "[",
       61: "~", 62: "]", 64: "|", 101: "€"}


def septets(data, count, offset=0):
    if count < 0 or offset + count * 7 > len(data) * 8:
        raise ValueError("Truncated GSM user data")
    bits = int.from_bytes(data, "little")
    return [(bits >> (offset + i * 7)) & 127 for i in range(count)]


try:
    import gsm_national          # stock national language tables (generated data)
except ImportError:
    gsm_national = None


def gsm_text(units, locking=0, single=0):
    if gsm_national is not None and (locking or single):
        # TS 23.038 national language locking/single shift tables, as Android's
        # GsmAlphabet: a missing shift entry falls back to the locking table.
        base = gsm_national.LOCKING[locking] or GSM
        shift = gsm_national.SHIFT[single]
        result, escaped = [], False
        for unit in units:
            if escaped:
                result.append(" " if unit == 27 else base[unit] if shift[unit] == " " else shift[unit])
                escaped = False
            elif unit == 27:
                escaped = True
            else:
                result.append(base[unit])
        return "".join(result)
    result, escaped = [], False
    for unit in units:
        if escaped:
            result.append(EXT.get(unit, "�"))
            escaped = False
        elif unit == 27:
            escaped = True
        else:
            result.append(GSM[unit])
    if escaped:
        result.append("�")
    return "".join(result)


def text(alphabet, payload):
    if alphabet == "gsm7":
        return gsm_text(payload)
    if alphabet.startswith("gsm7:"):          # "gsm7:<locking>:<single>"
        _, locking, single = alphabet.split(":")
        return gsm_text(payload, int(locking), int(single))
    if alphabet == "ucs2":
        return bytes(payload).decode("utf-16-be", "replace")
    return "[Binary message]"


def wap_content_type(payload):
    """Read the bounded WSP Push content type; WAP is not synonymous with MMS."""
    reader = Reader(bytes(payload))
    try:
        reader.byte()  # transaction ID
        if reader.byte() not in (6, 7):
            return None
        length = 0
        for _ in range(5):
            value = reader.byte(); length = (length << 7) | (value & 127)
            if not value & 128:
                break
        else:
            return None
        header = Reader(reader.take(length))
        first = header.byte()
        if first <= 30:
            header = Reader(header.take(first)); first = header.byte()
        elif first == 31:
            length = 0
            for _ in range(5):
                value = header.byte(); length = (length << 7) | (value & 127)
                if not value & 128:
                    break
            else:
                return None
            header = Reader(header.take(length)); first = header.byte()
        if first & 128:
            return first & 127
        value = bytes([first]) + header.data[header.position:].split(b"\0", 1)[0]
        return value.decode("ascii", "replace").lower()
    except ValueError:
        return None


def is_mms_push(payload):
    return wap_content_type(payload) in (0x3E, "application/vnd.wap.mms-message")


class Reader:
    def __init__(self, data):
        self.data, self.position = data, 0

    def take(self, size):
        if size < 0 or self.position + size > len(self.data):
            raise ValueError("Truncated SMS PDU")
        result = self.data[self.position:self.position + size]
        self.position += size
        return result

    def byte(self):
        return self.take(1)[0]

    def address(self):
        length, kind = self.byte(), self.byte()
        if length > 40:
            raise ValueError("Invalid SMS address length")
        data = self.take((length + 1) // 2)
        if kind & 0x70 == 0x50:
            return gsm_text(septets(data, length * 4 // 7))
        digits = "0123456789*#abcF"
        value = "".join(digits[b & 15] + digits[b >> 4] for b in data)[:length]
        if "F" in value:
            raise ValueError("Invalid SMS address")
        return ("+" if kind & 0x70 == 0x10 else "") + value

    def timestamp(self):
        raw = self.take(7)
        def bcd(value):
            if (value & 15) > 9 or (value >> 4) > 9:
                raise ValueError("Invalid BCD timestamp")
            return (value & 15) * 10 + (value >> 4)
        try:
            year, month, day, hour, minute, second = map(bcd, raw[:6])
            offset = bcd(raw[6] & ~8) * (-15 if raw[6] & 8 else 15)
            return datetime(1900 + year if year >= 90 else 2000 + year,
                            month, day, hour, minute, second,
                            tzinfo=timezone(timedelta(minutes=offset))).timestamp()
        except ValueError:
            return None


def decode_pdu(hexadecimal):
    if len(hexadecimal) > 8192:
        raise ValueError("SMS PDU is too large")
    try:
        data = bytes.fromhex(hexadecimal)
    except ValueError as error:
        raise ValueError("Invalid SMS hex") from error
    reader = Reader(data)
    reader.take(reader.byte())  # SMSC, supplied by the network/SIM
    first = reader.byte()
    if first & 3 == 2:
        reference, peer = reader.byte(), reader.address()
        submitted, delivered = reader.timestamp(), reader.timestamp()
        status = reader.byte()
        return dict(kind="report", reference=reference, peer=peer,
                    timestamp=submitted, delivered=delivered, status=status)
    if first & 3 != 0:
        raise ValueError("Expected SMS DELIVER or STATUS-REPORT")
    peer = reader.address()
    pid = reader.byte()
    dcs = reader.byte()
    timestamp = reader.timestamp()
    length = reader.byte()
    # InboundSmsHandler discards type0 before application-port or MWI work.
    # Even a non-displayable alphabet must not turn a silent ping into a text.
    if pid == 0x40:
        return dict(kind="type0",peer=peer,timestamp=timestamp,pid=pid,mwi=None,
                    alphabet="binary",payload=[],text="",concat=None,ports=None,flash=False)
    mwi = None
    if dcs & 0xC0 == 0:
        if dcs & 0x20:
            raise ValueError("Compressed SMS is unsupported")
        alphabet = {0: "gsm7", 1: "binary", 2: "ucs2"}.get((dcs >> 2) & 3)
    elif dcs & 0xF0 == 0xF0:
        alphabet = "binary" if dcs & 4 else "gsm7"
    elif dcs & 0xF0 in (0xC0, 0xD0, 0xE0):
        alphabet = "ucs2" if dcs & 0xF0 == 0xE0 else "gsm7"
        # 3GPP TS 23.038 message-waiting groups, as Android SmsMessage: only the
        # voicemail indication type is acted on; 0xC0 = "discard" (never stored).
        if dcs & 3 == 0:
            waiting = bool(dcs & 8)
            mwi = dict(waiting=waiting, count=-1 if waiting else 0, store=dcs & 0xF0 != 0xC0)
    else:
        alphabet = None
    if alphabet is None:
        raise ValueError("Unsupported SMS alphabet")
    if length > (160 if alphabet == "gsm7" else 140):
        raise ValueError("Invalid SMS user data length")
    user_data = reader.take(math.ceil(length * 7 / 8) if alphabet == "gsm7" else length)
    header_size, concat, ports = 0, None, None
    locking = single = 0
    if first & 0x40:
        if not user_data:
            raise ValueError("Missing SMS user data header")
        header_size = user_data[0] + 1
        if header_size > len(user_data):
            raise ValueError("Truncated SMS user data header")
        header = Reader(user_data[1:header_size])
        while header.position < len(header.data):
            identifier, size = header.byte(), header.byte()
            value = header.take(size)
            if identifier == 0 and size == 3:
                concat = dict(reference=value[0], total=value[1], sequence=value[2])
            elif identifier == 8 and size == 4:
                concat = dict(reference=int.from_bytes(value[:2], "big"), total=value[2], sequence=value[3])
            elif identifier == 5 and size == 4:
                ports = [int.from_bytes(value[:2], "big"), int.from_bytes(value[2:], "big")]
            elif identifier == 4 and size == 2:
                ports = list(value)
            elif identifier == 0x24 and size == 1 and value[0] <= 13:
                single = value[0]
            elif identifier == 0x25 and size == 1 and value[0] <= 13:
                locking = value[0]
            elif identifier == 1 and size == 2 and value[0] & 0x7F == 0:
                # Special SMS Message Indication, voicemail (TS 23.040 9.2.3.24.2):
                # overrides the DCS indication; bit 7 = store the text as well.
                mwi = dict(waiting=value[1] > 0, count=value[1],
                           store=bool(value[0] & 0x80) or bool(mwi and mwi["store"]))
        if concat and not 1 <= concat["sequence"] <= concat["total"] <= 255:
            raise ValueError("Invalid multipart SMS sequence")
    if alphabet == "gsm7":
        skip = math.ceil(header_size * 8 / 7)
        payload = septets(user_data, length - skip, skip * 7)
    else:
        payload = list(user_data[header_size:])
    # What Android's InboundSmsHandler does before anything reaches the inbox:
    #   type 0 (PID 0x40): acknowledge, never display or store;
    #   port-addressed: delivered to the application port only (2948 = WAP push);
    #   voicemail indication marked "discard": update the indicator only.
    if ports and ports[0] == 2948:
        kind = "wap"
    elif ports:
        kind = "data"
    elif mwi and not mwi["store"]:
        kind = "indicator"
    else:
        kind = "message"
    message_class = dcs & 3 if (dcs & 0xD0 == 0x10 or dcs & 0xF0 == 0xF0) else None
    if alphabet == "gsm7" and (locking or single) and gsm_national is not None:
        alphabet = f"gsm7:{locking}:{single}"   # kept per part, so multipart text decodes with it
    return dict(kind=kind, peer=peer,
                timestamp=timestamp, alphabet=alphabet, payload=payload,
                text=text(alphabet, payload), concat=concat, ports=ports,
                pid=pid, mwi=mwi, flash=message_class == 0)
