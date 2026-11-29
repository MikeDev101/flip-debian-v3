"""Cell broadcast pages (3GPP TS 23.041 / 23.038) -> alert messages. Pure, bounded, no I/O.

AOSP references followed: SmsCbHeader (format detection, DCS), GsmSmsCbMessage (page bodies), CellBroadcastHandler
(concatenation key, 24 h duplicate rules by geographical scope).

    asm = Assembler()
    msg = asm.add(pdu_bytes, plmn, lac, cid, now)   # complete message dict, or None (more pages / malformed)
    dup = Dedup()
    if not dup.seen(msg, plmn, lac, cid, now): show(msg, category(msg["msg_id"], cfg))
"""
import time

PDU_GSM = 88
PDU_ETWS_PRIMARY = 56
PAGE_UMTS = 82
MAX_PAGES = 15
MAX_PENDING = 32
CONCAT_TTL = 60 * 60          # incomplete multi-page messages are dropped after an hour
DEDUP_TTL = 24 * 60 * 60      # AOSP: same alert within 24 h is a duplicate

GSM7 = ("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
        "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà")
GSM7_EXT = {0x0A: "\f", 0x14: "^", 0x28: "{", 0x29: "}", 0x2F: "\\", 0x3C: "[", 0x3D: "~", 0x3E: "]",
            0x40: "|", 0x65: "€"}
LANG_GROUP0 = ["de", "en", "it", "fr", "es", "nl", "sv", "da", "pt", "fi", "no", "el", "tr", "hu", "pl", None]
LANG_GROUP2 = ["cs", "he", "ar", "ru", "is"]

ETWS_TYPES = {0: "earthquake", 1: "tsunami", 2: "earthquake-tsunami", 3: "test", 4: "other"}


class CbError(ValueError):
    pass


def unpack7(data, count):
    out = []
    esc = False
    for i in range(count):
        bit = i * 7
        byte, shift = divmod(bit, 8)
        if byte >= len(data):
            break
        v = data[byte] >> shift
        if shift > 1 and byte + 1 < len(data):
            v |= data[byte + 1] << (8 - shift)
        v &= 0x7F
        if esc:
            out.append(GSM7_EXT.get(v, " "))
            esc = False
        elif v == 0x1B:
            esc = True
        else:
            out.append(GSM7[v])
    return "".join(out)


def dcs_info(dcs):
    """-> (encoding 'gsm7'|'ucs2'|'8bit', language or None, language-in-body: 0 none / 3 gsm7 prefix / 2 ucs2)."""
    group = dcs >> 4
    if group == 0x0:
        return "gsm7", LANG_GROUP0[dcs & 0xF], 0
    if group == 0x1:
        return ("ucs2", None, 2) if dcs & 0xF == 1 else ("gsm7", None, 3)
    if group == 0x2:
        low = dcs & 0xF
        return "gsm7", LANG_GROUP2[low] if low < len(LANG_GROUP2) else None, 0
    if group == 0x3:
        return "gsm7", None, 0
    if group in (0x4, 0x5, 0x6, 0x7, 0x9):
        if dcs & 0x20:
            raise CbError("compressed CB not supported")
        alpha = (dcs >> 2) & 3
        return {0: "gsm7", 1: "8bit", 2: "ucs2"}.get(alpha, "gsm7"), None, 0
    if group == 0xF:
        return ("8bit" if dcs & 0x4 else "gsm7"), None, 0
    return "gsm7", None, 0


def decode_body(raw, dcs):
    enc, lang, lang_in_body = dcs_info(dcs)
    if enc == "gsm7":
        text = unpack7(raw, len(raw) * 8 // 7)
        if lang_in_body == 3 and len(text) >= 3:
            lang, text = text[:2].lower(), text[3:]
        text = text.rstrip("\r\n")
    elif enc == "ucs2":
        if lang_in_body == 2 and len(raw) >= 2:
            lang, raw = unpack7(raw[:2], 2).lower(), raw[2:]
        raw = raw[: len(raw) // 2 * 2]
        text = raw.decode("utf-16-be", "replace").rstrip("\r\n\x00")
    else:
        text = raw.decode("latin-1").rstrip("\r\n\x00")
    return text, lang


def parse(pdu):
    """One RIL page -> dict. Raises CbError on malformed input."""
    pdu = bytes(pdu)
    if len(pdu) < 6:
        raise CbError("short CB pdu")
    if len(pdu) <= PDU_GSM:
        serial = pdu[0] << 8 | pdu[1]
        msg_id = pdu[2] << 8 | pdu[3]
        h = dict(format="gsm", serial=serial, msg_id=msg_id)
        if 0x1100 <= msg_id <= 0x1107 and len(pdu) <= PDU_ETWS_PRIMARY:
            wt = pdu[4] << 8 | pdu[5]
            h.update(etws_primary=True, warning_type=ETWS_TYPES.get(wt >> 9, "other"),
                     emergency_user_alert=bool(wt & 0x100), popup=bool(wt & 0x80), dcs=None, page=1, pages=1,
                     body=b"", text="", language=None)
        else:
            dcs, pp = pdu[4], pdu[5]
            page, pages = pp >> 4, pp & 0xF
            if pages == 0 or page == 0 or page > pages:
                page = pages = 1     # 23.041: 0000 -> single page
            h.update(dcs=dcs, page=page, pages=pages, bodies={page: pdu[6:]})
    else:
        if pdu[0] != 1:
            raise CbError("not a UMTS CBS message")
        msg_id = pdu[1] << 8 | pdu[2]
        serial = pdu[3] << 8 | pdu[4]
        dcs, n = pdu[5], pdu[6]
        if not 1 <= n <= MAX_PAGES or len(pdu) < 7 + n * (PAGE_UMTS + 1):
            raise CbError("bad UMTS page count")
        bodies = {}
        for i in range(n):
            o = 7 + i * (PAGE_UMTS + 1)
            used = min(pdu[o + PAGE_UMTS], PAGE_UMTS)
            bodies[i + 1] = pdu[o:o + used]
        h = dict(format="umts", serial=serial, msg_id=msg_id, dcs=dcs, page=1, pages=n, bodies=bodies)
    h["geo_scope"] = h["serial"] >> 14          # 0 cell immediate, 1 PLMN, 2 location area, 3 cell
    h["message_code"] = (h["serial"] >> 4) & 0x3FF
    h["update"] = h["serial"] & 0xF
    return h


def _finish(h, bodies):
    if h.get("etws_primary"):
        return h
    # GSM pages and UMTS pages are each packed on their own: decode page by page, then join
    parts, lang = [], None
    for i in sorted(bodies):
        t, l2 = decode_body(bodies[i], h["dcs"])
        parts.append(t)
        lang = lang or l2
    h["text"], h["language"] = "".join(parts), lang
    h.pop("bodies", None)
    return h


def _safe_finish(h, bodies):
    try:
        return _finish(h, bodies)
    except (CbError, UnicodeError, IndexError):
        return None     # undecodable alphabet (e.g. compressed): never crash on network input


class Assembler:
    """Joins GSM multi-page messages (key: serial, message id, location as the scope requires)."""

    def __init__(self):
        self.pending = {}

    def add(self, pdu, plmn="", lac=-1, cid=-1, now=None):
        now = time.time() if now is None else now
        try:
            h = parse(pdu)
        except (CbError, IndexError):
            return None
        if h.get("etws_primary") or h["format"] == "umts" or h["pages"] == 1:
            return _safe_finish(h, h.get("bodies", {}))
        for k in [k for k, v in self.pending.items() if now - v["t"] > CONCAT_TTL]:
            del self.pending[k]
        key = (h["serial"], h["msg_id"], h["dcs"], h["pages"], plmn,
               lac if h["geo_scope"] != 1 else -1, cid if h["geo_scope"] in (0, 3) else -1)
        slot = self.pending.get(key)
        if slot is None:
            if len(self.pending) >= MAX_PENDING:
                del self.pending[min(self.pending, key=lambda k: self.pending[k]["t"])]
            slot = self.pending[key] = dict(t=now, bodies={})
        slot["bodies"].setdefault(h["page"], h["bodies"][h["page"]])
        if len(slot["bodies"]) < h["pages"]:
            return None
        del self.pending[key]
        return _safe_finish(h, slot["bodies"])


class Dedup:
    """AOSP duplicate rules: same serial number + message id (+ PLMN, + LAC for scope 2, + cell for 0/3) in 24 h.
    A changed update number is a new message (an update of the alert)."""

    def __init__(self, ttl=DEDUP_TTL, max_entries=512):
        self.ttl, self.max, self.seen_at = ttl, max_entries, {}

    def seen(self, msg, plmn="", lac=-1, cid=-1, now=None):
        now = time.time() if now is None else now
        for k in [k for k, t in self.seen_at.items() if now - t > self.ttl]:
            del self.seen_at[k]
        scope = msg["geo_scope"]
        key = (msg["serial"], msg["msg_id"], plmn, lac if scope in (0, 2, 3) else -1, cid if scope in (0, 3) else -1)
        if key in self.seen_at:
            return True
        if len(self.seen_at) >= self.max:
            del self.seen_at[min(self.seen_at, key=self.seen_at.get)]
        self.seen_at[key] = now
        return False


def category(msg_id, cfg):
    """Category = the channel array (from channels.json via cell_broadcast.for_network) containing msg_id."""
    for arr, v in cfg.items():
        if isinstance(v, list) and any(e["start"] <= msg_id <= e["end"] and e.get("rat", "gsm") == "gsm" for e in v):
            return arr.replace("_channels_range_strings", "").replace("_range_strings", "")
    if 0x1100 <= msg_id <= 0x1107:
        return "etws_alerts"
    return None
