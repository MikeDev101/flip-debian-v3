"""SIM identity shared by the carrier bundle and its consumers."""
import hashlib
import re


def crsm(query, file, size):
    reply = query(f"AT+CRSM=176,{file},0,0,{size}")
    match = re.search(r'\+CRSM:\s*(\d+),\s*(\d+),\s*"([0-9A-Fa-f]*)"', reply)
    if not match or int(match[1]) not in (144, 145):
        return b""
    return bytes.fromhex(match[3])


def read_identity(query):
    if "+CPIN: READY" not in query("AT+CPIN?").splitlines():
        raise RuntimeError("SIM is not ready")
    match = re.search(r"(?m)^\d{14,16}\s*$", query("AT+CIMI"), re.ASCII)
    if not match:
        raise RuntimeError("SIM identity could not be read")
    bcd = crsm(query, 12258, 10)
    iccid = "".join(f"{value & 15:X}{value >> 4:X}" for value in bcd).rstrip("F")
    return match[0].strip(), iccid


def fingerprint(imsi, iccid):
    return hashlib.sha256((imsi + iccid).encode()).hexdigest()
