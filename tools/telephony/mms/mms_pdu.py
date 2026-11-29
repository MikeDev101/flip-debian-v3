"""MMS PDU codec: OMA-MMS-ENC 1.3 headers/bodies + the WSP push that carries
M-Notification.ind over SMS (WAP-230 WSP, WAP-209 MMS encapsulation).

Bounded: every length is checked against the remaining buffer and hard caps.
Decoders raise PduError on malformed input; they never read past the buffer.
Text keeps its charset (UTF-8/UCS-2/Latin-1/US-ASCII) and is returned as str.
"""

MAX_PDU = 2 * 1024 * 1024   # sanity cap for a WSP push
MAX_PARTS = 64
MAX_HEADERS = 128

# X-Mms-Message-Type values
SEND_REQ, SEND_CONF, NOTIFICATION_IND, NOTIFYRESP_IND = 128, 129, 130, 131
RETRIEVE_CONF, ACKNOWLEDGE_IND, DELIVERY_IND = 132, 133, 134
READ_REC_IND, READ_ORIG_IND = 135, 136
MESSAGE_TYPES = {SEND_REQ: "m-send-req", SEND_CONF: "m-send-conf",
                 NOTIFICATION_IND: "m-notification-ind", NOTIFYRESP_IND: "m-notifyresp-ind",
                 RETRIEVE_CONF: "m-retrieve-conf", ACKNOWLEDGE_IND: "m-acknowledge-ind",
                 DELIVERY_IND: "m-delivery-ind", READ_REC_IND: "m-read-rec-ind",
                 READ_ORIG_IND: "m-read-orig-ind"}

# X-Mms-Status (M-NotifyResp.ind / M-Delivery.ind)
STATUS = {128: "expired", 129: "retrieved", 130: "rejected", 131: "deferred",
          132: "unrecognised", 133: "indeterminate", 134: "forwarded", 135: "unreachable"}
STATUS_RETRIEVED, STATUS_REJECTED, STATUS_DEFERRED = 129, 130, 131
RESPONSE_STATUS = {128: "ok", 129: "error-unspecified", 130: "error-service-denied",
                   131: "error-message-format-corrupt", 132: "error-sending-address-unresolved",
                   133: "error-message-not-found", 134: "error-network-problem",
                   135: "error-content-not-accepted", 136: "error-unsupported-message"}

# header field codes (OMA-MMS-ENC Table 12)
F = dict(bcc=0x01, cc=0x02, content_location=0x03, content_type=0x04, date=0x05,
         delivery_report=0x06, delivery_time=0x07, expiry=0x08, from_=0x09,
         message_class=0x0A, message_id=0x0B, message_type=0x0C, mms_version=0x0D,
         message_size=0x0E, priority=0x0F, read_report=0x10, report_allowed=0x11,
         response_status=0x12, response_text=0x13, sender_visibility=0x14, status=0x15,
         subject=0x16, to=0x17, transaction_id=0x18, retrieve_status=0x19,
         retrieve_text=0x1A, read_status=0x1B, reply_charging=0x1C,
         reply_charging_deadline=0x1D, reply_charging_id=0x1E, reply_charging_size=0x1F,
         previously_sent_by=0x20, previously_sent_date=0x21, content_class=0x3A,
         drm_content=0x3B, applic_id=0x37, reply_applic_id=0x38, aux_applic_info=0x39)
NAME = {v: k.rstrip("_") for k, v in F.items()}
ADDRESS_FIELDS = {F["bcc"], F["cc"], F["to"]}
ENCODED_STRING_FIELDS = {F["subject"], F["response_text"], F["retrieve_text"]}
TEXT_FIELDS = {F["content_location"], F["message_id"], F["transaction_id"],
               F["reply_charging_id"], F["applic_id"], F["reply_applic_id"], F["aux_applic_info"]}
LONG_FIELDS = {F["date"], F["message_size"], F["reply_charging_size"]}
SHORT_FIELDS = {F["delivery_report"], F["message_type"], F["mms_version"], F["priority"],
                F["read_report"], F["report_allowed"], F["response_status"],
                F["sender_visibility"], F["status"], F["retrieve_status"], F["read_status"],
                F["reply_charging"], F["content_class"], F["drm_content"]}

# WSP well-known content types (WAP-230 Table 40) and charsets (IANA MIBenum)
CONTENT_TYPES = {0x00: "*/*", 0x01: "text/*", 0x02: "text/html", 0x03: "text/plain",
                 0x06: "text/x-vcalendar", 0x07: "text/x-vcard", 0x08: "text/vnd.wap.wml",
                 0x0E: "application/vnd.wap.wmlc", 0x12: "application/x-www-form-urlencoded",
                 0x1C: "image/*", 0x1D: "image/gif", 0x1E: "image/jpeg", 0x1F: "image/tiff",
                 0x20: "image/png", 0x21: "image/vnd.wap.wbmp",
                 0x22: "application/vnd.wap.multipart.*",
                 0x23: "application/vnd.wap.multipart.mixed",
                 0x24: "application/vnd.wap.multipart.form-data",
                 0x25: "application/vnd.wap.multipart.byteranges",
                 0x26: "application/vnd.wap.multipart.alternative", 0x27: "application/xml",
                 0x28: "text/xml", 0x2E: "application/vnd.wap.sic",
                 0x30: "application/vnd.wap.slc", 0x33: "application/vnd.wap.multipart.related",
                 0x3E: "application/vnd.wap.mms-message", 0x44: "application/vnd.syncml.notification"}
CONTENT_TYPE_CODES = {v: k for k, v in CONTENT_TYPES.items()}
CHARSETS = {3: "ascii", 4: "latin-1", 106: "utf-8", 1000: "utf-16-be", 1015: "utf-16", 2026: "big5",
            17: "shift_jis", 2025: "gb2312", 39: "iso-2022-jp", 36: "euc-kr", 0: "utf-8"}
UTF8 = 106

# WSP parameter tokens (1.4 encodings)
P_CHARSET, P_TYPE, P_NAME_OLD, P_FILENAME_OLD, P_START, P_START_INFO = 0x01, 0x09, 0x05, 0x06, 0x0A, 0x0B
P_NAME, P_FILENAME = 0x17, 0x18
# WSP part header codes
H_CONTENT_LOCATION, H_CONTENT_ID, H_CONTENT_DISPOSITION, H_CONTENT_DISPOSITION_14 = 0x0E, 0x40, 0x2E, 0x45
H_APPLICATION_ID = 0x2F


class PduError(ValueError):
    pass


# ---------------------------------------------------------------- reading
class Reader:
    def __init__(self, data, start=0, end=None):
        self.d = bytes(data)
        self.i = start
        self.end = len(self.d) if end is None else end
        if self.end > len(self.d):
            raise PduError("length beyond buffer")

    def left(self):
        return self.end - self.i

    def peek(self):
        if self.i >= self.end:
            raise PduError("truncated")
        return self.d[self.i]

    def byte(self):
        b = self.peek()
        self.i += 1
        return b

    def take(self, n):
        if n < 0 or n > self.left():
            raise PduError("truncated")
        v = self.d[self.i:self.i + n]
        self.i += n
        return v

    def uintvar(self):
        v = 0
        for _ in range(5):
            b = self.byte()
            v = (v << 7) | (b & 0x7F)
            if not b & 0x80:
                return v
        raise PduError("uintvar too long")

    def value_length(self):
        b = self.byte()
        if b <= 30:
            return b
        if b == 31:
            n = self.uintvar()
            if n > self.left():
                raise PduError("value-length beyond buffer")
            return n
        raise PduError("expected value-length")

    def text(self):
        j = self.d.find(b"\0", self.i, self.end)
        if j < 0:
            raise PduError("unterminated text")
        raw = self.d[self.i:j]
        self.i = j + 1
        if raw[:1] in (b"\x7f", b'"'):
            raw = raw[1:]          # quote / quoted-string marker
        return raw

    def long_integer(self):
        n = self.byte()
        if not 1 <= n <= 30:
            raise PduError("bad long-integer")
        return int.from_bytes(self.take(n), "big")

    def integer(self):
        b = self.peek()
        if b & 0x80:
            self.i += 1
            return b & 0x7F
        return self.long_integer()


def decode_text(raw, charset=UTF8):
    name = CHARSETS.get(charset)
    if name is None:
        name = "utf-8"
    try:
        return raw.decode(name)
    except (UnicodeDecodeError, LookupError):
        return raw.decode("utf-8", "replace")


def read_encoded_string(r):
    b = r.peek()
    if b > 31 or b == 0:           # plain Text-string (incl. 0x7F quote); no charset given
        return decode_text(r.text())
    n = r.value_length()
    sub = Reader(r.d, r.i, r.i + n)
    r.i += n
    charset = sub.integer()
    return decode_text(sub.text(), charset)


def read_media(r):
    """Content-type value -> (media, params)."""
    b = r.peek()
    if b & 0x80:
        r.i += 1
        return CONTENT_TYPES.get(b & 0x7F, "application/octet-stream"), {}
    if b > 31:
        return r.text().decode("ascii", "replace"), {}
    n = r.value_length()
    sub = Reader(r.d, r.i, r.i + n)
    r.i += n
    m = sub.peek()
    if m & 0x80:
        sub.i += 1
        media = CONTENT_TYPES.get(m & 0x7F, "application/octet-stream")
    elif m > 31:
        media = sub.text().decode("ascii", "replace")
    else:
        media = CONTENT_TYPES.get(sub.long_integer(), "application/octet-stream")
    params = {}
    while sub.left() > 0:
        t = sub.peek()
        if t & 0x80:
            sub.i += 1
            t &= 0x7F
            if t == P_CHARSET:
                c = sub.peek()
                if c == 0x80:        # Any-charset
                    sub.i += 1
                    params["charset"] = 0
                else:
                    params["charset"] = sub.integer()
            elif t == P_TYPE:
                c = sub.peek()
                params["type"] = sub.text().decode("ascii", "replace") if c > 31 and not c & 0x80 \
                    else CONTENT_TYPES.get(sub.integer(), "")
            elif t in (P_START, P_START_INFO, P_NAME, P_FILENAME, P_NAME_OLD, P_FILENAME_OLD):
                key = {P_START: "start", P_START_INFO: "start-info", P_NAME: "name",
                       P_FILENAME: "filename", P_NAME_OLD: "name", P_FILENAME_OLD: "filename"}[t]
                params[key] = decode_text(sub.text())
            else:
                skip_value(sub)
        else:
            key = sub.text().decode("ascii", "replace").lower()
            c = sub.peek()
            params[key] = decode_text(sub.text()) if c > 31 and not c & 0x80 else sub.integer()
    return media, params


def skip_value(r):
    b = r.peek()
    if b & 0x80:
        r.i += 1
    elif b <= 31:
        r.take(r.value_length())
    else:
        r.text()


def read_address(r):
    return read_encoded_string(r)


def read_headers(r, stop_at_content_type=True):
    h = {}
    count = 0
    while r.left() > 0:
        count += 1
        if count > MAX_HEADERS:
            raise PduError("too many headers")
        b = r.byte()
        if not b & 0x80:
            r.i -= 1
            name = r.text().decode("ascii", "replace").lower()
            h.setdefault("x", {})[name] = decode_text(r.text())
            continue
        f = b & 0x7F
        name = NAME.get(f, "0x%02x" % f)
        if f == F["content_type"]:
            h["content_type"] = read_media(r)
            if stop_at_content_type:
                break
        elif f in ADDRESS_FIELDS:
            h.setdefault(name, []).append(read_address(r))
        elif f in ENCODED_STRING_FIELDS:
            h[name] = read_encoded_string(r)
        elif f in TEXT_FIELDS:
            h[name] = decode_text(r.text())
        elif f in LONG_FIELDS:
            h[name] = r.long_integer()
        elif f in SHORT_FIELDS:
            v = r.byte()
            if not v & 0x80:
                raise PduError("expected short value for " + name)
            h[name] = v & 0x7F if f == F["mms_version"] else v
        elif f == F["from_"]:
            n = r.value_length()
            sub = Reader(r.d, r.i, r.i + n)
            r.i += n
            tok = sub.byte()
            h["from"] = read_encoded_string(sub) if tok == 0x80 else None   # 0x81 insert-address
        elif f in (F["expiry"], F["delivery_time"], F["reply_charging_deadline"]):
            n = r.value_length()
            sub = Reader(r.d, r.i, r.i + n)
            r.i += n
            tok = sub.byte()
            h[name] = {"absolute" if tok == 0x80 else "relative": sub.long_integer()}
        elif f == F["message_class"]:
            v = r.peek()
            if v & 0x80:
                r.i += 1
                h[name] = {128: "personal", 129: "advertisement", 130: "informational",
                           131: "auto"}.get(v, str(v))
            else:
                h[name] = decode_text(r.text())
        else:
            skip_value(r)
    if "mms_version" in h:
        h["mms_version"] = "%d.%d" % (h["mms_version"] >> 4, h["mms_version"] & 0x0F)
    return h


def parse_multipart(data, start, end=None):
    r = Reader(data, start, end)
    n = r.uintvar()
    if n > MAX_PARTS:
        raise PduError("too many parts")
    parts = []
    for _ in range(n):
        hl = r.uintvar()
        dl = r.uintvar()
        if hl > r.left():
            raise PduError("part headers beyond buffer")
        hr = Reader(r.d, r.i, r.i + hl)
        r.i += hl
        media, params = read_media(hr)
        ph = {}
        while hr.left() > 0:
            b = hr.byte()
            if b & 0x80:
                code = b & 0x7F
                if code == H_CONTENT_LOCATION:
                    ph["content_location"] = decode_text(hr.text())
                elif code == H_CONTENT_ID:
                    ph["content_id"] = decode_text(hr.text()).strip("<>")
                elif code in (H_CONTENT_DISPOSITION, H_CONTENT_DISPOSITION_14):
                    n2 = hr.value_length()
                    sub = Reader(hr.d, hr.i, hr.i + n2)
                    hr.i += n2
                    disp = sub.byte()
                    ph["disposition"] = {0x80: "form-data", 0x81: "attachment", 0x82: "inline"}.get(disp, "")
                    while sub.left() > 0:
                        t = sub.byte()
                        if t & 0x80 and (t & 0x7F) in (P_FILENAME, P_FILENAME_OLD, P_NAME, P_NAME_OLD):
                            ph["filename"] = decode_text(sub.text())
                        else:
                            break
                else:
                    skip_value(hr)
            else:
                hr.i -= 1
                key = hr.text().decode("ascii", "replace").lower()
                ph[key] = decode_text(hr.text())
        body = r.take(dl)
        name = params.get("name") or params.get("filename") or ph.get("filename") or ph.get("content_location")
        parts.append(dict(content_type=media, params=params, headers=ph, name=name, data=body))
    return parts


def parse(data):
    """MMS PDU -> dict(type=..., headers..., parts=[...])"""
    if len(data) > 64 * 1024 * 1024:
        raise PduError("PDU too large")
    r = Reader(data)
    if r.peek() != 0x8C:
        raise PduError("not an MMS PDU (X-Mms-Message-Type must be first)")
    h = read_headers(r)
    h["type"] = MESSAGE_TYPES.get(h.get("message_type"), "unknown")
    if "content_type" in h:
        media, params = h["content_type"]
        if media.startswith("application/vnd.wap.multipart."):
            h["parts"] = parse_multipart(data, r.i)
        else:
            h["parts"] = [dict(content_type=media, params=params, headers={}, name=None, data=r.take(r.left()))]
    return h


def parse_push(payload):
    """WSP connectionless Push PDU (as delivered on SMS port 2948)."""
    data = bytes(payload)
    if len(data) > MAX_PDU:
        raise PduError("push too large")
    r = Reader(data)
    r.byte()                     # TID
    if r.byte() not in (0x06, 0x07):
        raise PduError("not a WSP push")
    hl = r.uintvar()
    if hl > r.left():
        raise PduError("push headers beyond buffer")
    hr = Reader(r.d, r.i, r.i + hl)
    r.i += hl
    media, params = read_media(hr)
    app_id = None
    while hr.left() > 0:
        b = hr.byte()
        if b & 0x80 and (b & 0x7F) == H_APPLICATION_ID:
            v = hr.peek()
            app_id = hr.integer() if v & 0x80 or v <= 30 else decode_text(hr.text())
        elif b & 0x80:
            skip_value(hr)
        else:
            hr.i -= 1
            hr.text()
            hr.text()
    return dict(content_type=media, params=params, application_id=app_id, body=r.take(r.left()))


def parse_notification(payload):
    push = parse_push(payload)
    if push["content_type"] != "application/vnd.wap.mms-message":
        raise PduError("push is not MMS: " + push["content_type"])
    n = parse(push["body"])
    if n.get("message_type") != NOTIFICATION_IND:
        raise PduError("push carries " + n["type"])
    return n


# ---------------------------------------------------------------- writing
def uintvar(v):
    out = [v & 0x7F]
    v >>= 7
    while v:
        out.append(0x80 | (v & 0x7F))
        v >>= 7
    return bytes(reversed(out))


def value_length(n):
    return bytes([n]) if n <= 30 else b"\x1f" + uintvar(n)


def text(s):
    raw = s.encode("utf-8") if isinstance(s, str) else s
    return (b"\x7f" if raw[:1] and raw[0] >= 0x80 else b"") + raw + b"\0"


def long_integer(v):
    raw = v.to_bytes(max(1, (v.bit_length() + 7) // 8), "big")
    return bytes([len(raw)]) + raw


def integer(v):
    return bytes([0x80 | v]) if v < 0x80 else long_integer(v)


def encoded_string(s):
    if all(ord(c) < 0x80 for c in s):
        return text(s)
    body = integer(UTF8) + text(s)
    return value_length(len(body)) + body


def media(content_type, params=None):
    params = params or {}
    code = CONTENT_TYPE_CODES.get(content_type)
    head = bytes([0x80 | code]) if code is not None else text(content_type)
    if not params:
        return head
    body = head
    for k, v in params.items():
        if k == "charset":
            body += bytes([0x80 | P_CHARSET]) + integer(v)
        elif k == "type":
            c = CONTENT_TYPE_CODES.get(v)
            body += bytes([0x80 | P_TYPE]) + (bytes([0x80 | c]) if c is not None else text(v))
        elif k == "start":
            body += bytes([0x80 | P_START]) + text(v)
        elif k == "name":
            body += bytes([0x80 | P_NAME_OLD]) + text(v)
        else:
            body += text(k) + text(str(v))
    return value_length(len(body)) + body


def header(field, value):
    return bytes([0x80 | F[field]]) + value


def address(addr):
    """Phone numbers get /TYPE=PLMN, e-mail addresses stay as is (OMA-MMS-ENC 8)."""
    if "@" in addr or "/TYPE=" in addr:
        return encoded_string(addr)
    digits = "".join(c for c in addr if c.isdigit() or c == "+")
    return encoded_string(digits + "/TYPE=PLMN")


def multipart(parts):
    out = uintvar(len(parts))
    for p in parts:
        hdr = media(p["content_type"], p.get("params"))
        if p.get("content_id"):
            hdr += bytes([0x80 | H_CONTENT_ID]) + b'"' + ("<%s>" % p["content_id"]).encode() + b"\0"
        if p.get("content_location"):
            hdr += bytes([0x80 | H_CONTENT_LOCATION]) + text(p["content_location"])
        if p.get("disposition") == "attachment":
            value = b"\x81" + bytes([0x80 | P_FILENAME]) + text(p.get("content_location") or "attachment")
            hdr += bytes([0x80 | H_CONTENT_DISPOSITION]) + value_length(len(value)) + value
        out += uintvar(len(hdr)) + uintvar(len(p["data"])) + hdr + p["data"]
    return out


def version(v="1.2"):
    major, minor = (int(x) for x in v.split("."))
    return bytes([0x80 | (major << 4) | minor])


def smil(parts):
    """Android-style SMIL: one region for media, one for text, one par per item."""
    body = []
    for p in parts:
        ct, loc = p["content_type"], p["content_location"]
        tag = "text" if ct.startswith("text/") else "img" if ct.startswith("image/") else \
            "video" if ct.startswith("video/") else "audio" if ct.startswith("audio/") else "ref"
        region = ' region="Text"' if tag == "text" else ' region="Image"' if tag in ("img", "video") else ""
        body.append('<par dur="5000ms"><%s src="%s"%s/></par>' % (tag, loc, region))
    return ('<smil><head><layout><root-layout/><region id="Image" fit="meet" top="0" left="0" '
            'height="80%" width="100%"/><region id="Text" top="80%" left="0" height="20%" '
            'width="100%"/></layout></head><body>' + "".join(body) + "</body></smil>")


def send_req(transaction_id, recipients, text_body=None, attachments=(), subject=None,
             mms_version="1.2", expiry_seconds=None, delivery_report=False, read_report=False):
    """attachments: [(content_type, filename, bytes)]. Group = several recipients."""
    if not recipients:
        raise PduError("no recipients")
    items = []
    if text_body:
        items.append(dict(content_type="text/plain", params={"charset": UTF8, "name": "text_0.txt"},
                          content_id="text_0", content_location="text_0.txt",
                          data=text_body.encode("utf-8")))
    for i, (ct, name, data) in enumerate(attachments):
        safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in name) or "part_%d" % i
        items.append(dict(content_type=ct, params={"name": safe}, content_id=safe,
                          content_location=safe, disposition="attachment", data=data))
    if not items:
        raise PduError("empty message")
    s = dict(content_type="application/smil", params={"name": "smil.xml"}, content_id="smil",
             content_location="smil.xml", data=smil(items).encode("utf-8"))
    out = header("message_type", bytes([0x80 | SEND_REQ]))
    out += header("transaction_id", text(transaction_id))
    out += header("mms_version", version(mms_version))
    out += header("from_", value_length(1) + b"\x81")           # insert-address-token
    for rcpt in recipients:
        out += header("to", address(rcpt))
    if subject:
        out += header("subject", encoded_string(subject))
    out += header("message_class", b"\x80")                     # personal
    if expiry_seconds:
        body = b"\x81" + long_integer(expiry_seconds)
        out += header("expiry", value_length(len(body)) + body)
    out += header("delivery_report", b"\x80" if delivery_report else b"\x81")
    out += header("read_report", b"\x80" if read_report else b"\x81")
    out += header("content_type", media("application/vnd.wap.multipart.related",
                                        {"type": "application/smil", "start": "<smil>"}))
    return out + multipart([s] + items)


def notifyresp_ind(transaction_id, status=STATUS_RETRIEVED, mms_version="1.2", report_allowed=None):
    out = header("message_type", bytes([0x80 | NOTIFYRESP_IND]))
    out += header("transaction_id", text(transaction_id))
    out += header("mms_version", version(mms_version))
    out += header("status", bytes([status]))
    if report_allowed is not None:
        out += header("report_allowed", b"\x80" if report_allowed else b"\x81")
    return out


def acknowledge_ind(transaction_id, mms_version="1.2", report_allowed=None):
    out = header("message_type", bytes([0x80 | ACKNOWLEDGE_IND]))
    out += header("transaction_id", text(transaction_id))
    out += header("mms_version", version(mms_version))
    if report_allowed is not None:
        out += header("report_allowed", b"\x80" if report_allowed else b"\x81")
    return out


def wap_push(mms_pdu, tid=1):
    """Build a WSP push (tests/synthesis): content-type mms-message, app-id mms.ua."""
    hdr = bytes([0x80 | 0x3E, 0x80 | H_APPLICATION_ID, 0x84])
    return bytes([tid, 0x06]) + uintvar(len(hdr)) + hdr + mms_pdu
