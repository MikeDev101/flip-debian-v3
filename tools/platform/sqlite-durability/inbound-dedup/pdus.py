"""Synthetic SMS-DELIVER PDUs for the inbound-dedup tests (fictional 555-01xx sender, made-up text, no real data)."""
import time

SENDER = "+15555550123"
FINGERPRINT_A = "a" * 64          # stand-ins for carrier_sim.fingerprint() of two different SIMs
FINGERPRINT_B = "b" * 64


def address(number):
    digits = number.lstrip("+")
    padded = digits + ("F" if len(digits) % 2 else "")
    swapped = "".join(padded[i + 1] + padded[i] for i in range(0, len(padded), 2))
    return f"{len(digits):02X}{0x91 if number.startswith('+') else 0x81:02X}{swapped}"


def scts(when):
    """The service centre time stamp (TS 23.040 9.2.3.11) of WHEN, in UTC."""
    t = time.gmtime(int(when))
    return "".join(f"{v % 10}{v // 10}" for v in (t.tm_year % 100, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min,
                                                     t.tm_sec, 0))


def pack7(septets):
    out, bits, count = bytearray(), 0, 0
    for septet in septets:
        bits |= septet << count
        count += 7
        while count >= 8:
            out.append(bits & 0xFF)
            bits >>= 8
            count -= 8
    if count:
        out.append(bits & 0xFF)
    return bytes(out)


def deliver(text="Synthetic test text", when=None, sender=SENDER, pid=0, binary=None, ucs2=False, concat=None,
            port=None, dcs=0x00):
    """One SMS-DELIVER PDU (hex). TEXT is GSM 7-bit (letters, digits, space; DCS: a 7-bit coding group, such as a
    message waiting one) unless UCS2; BINARY: 8-bit user data. CONCAT: (reference, total, sequence) in a user data
    header (then UCS-2 text); PORT: a 16-bit destination port."""
    when = time.time() if when is None else when
    header = b""
    if concat:
        header += bytes([0, 3, *concat])
    if port is not None:
        header += bytes([5, 4]) + port.to_bytes(2, "big") + (9200).to_bytes(2, "big")
    udh = bytes([len(header)]) + header if header else b""
    if binary is not None:
        dcs, data = 0x04, udh + binary
        length = len(data)
    elif ucs2 or concat:
        dcs, data = 0x08, udh + text.encode("utf-16-be")
        length = len(data)
    else:
        skip = -(-len(udh) * 8 // 7)                    # the text starts on a whole septet after the header
        data = udh + pack7([0] * skip + [ord(c) for c in text])[len(udh):]
        length = skip + len(text)
    first = 0x44 if header else 0x04
    return (f"00{first:02X}{address(sender)}{pid:02X}{dcs:02X}{scts(when)}{length:02X}" + data.hex()).upper()


def spool_name(serial, tag=FINGERPRINT_A, second=1795469823):
    """The radio adapter's spool name: "<time>-<ms>-<i>.<tag>.pdu"; TAG None: the name before receipt tags."""
    return f"{second}-{48211 + serial}-0.pdu" if tag is None else f"{second}-{48211 + serial}-0.{tag}.pdu"
