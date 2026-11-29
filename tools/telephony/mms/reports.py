"""MMS delivery / read reports and WAP-push reassembly: pure functions, stock FPMessaging behaviour.

Stock PushReceiver$ReceivePushTask dispatches on X-Mms-Message-Type:
  0x82 m-notification-ind -> download path (unchanged, flip-mms)
  0x86 m-delivery-ind     -> findThreadId(m_id of an OUTGOING m-send-req); not found -> silently dropped
  0x88 m-read-orig-ind    -> same
  anything else           -> "Received unrecognized PDU", dropped (never a new thread, never "Unknown sender")

Integration API (no I/O, no database: the caller owns storage):

    asm = Reassembler()                               # one per process
    payload = asm.add(sender, udh_bytes, body, now)   # -> full WSP push bytes, or None while incomplete
    ev = classify(payload)                            # -> dict(kind=..., ...) for any MMS WAP push
       kind "notification": hand payload to the existing download path
       kind "delivery":     message_id, recipient, status ("retrieved"/"rejected"/"expired"/...), date
       kind "read":         message_id, reader, read ("read"/"deleted-unread"), date
       kind "ignore":       reason (non-MMS push, unrecognised type, malformed) -> log only
    m = match(ev, outgoing)                           # outgoing: iterable of dict(id, message_id, recipients[])
       -> dict(message=id, recipient=<normalised address from outgoing>, ...) or None (= drop, as stock)
    state = recipient_state(old_state, ev)            # monotonic per-recipient state for group sends

Address comparison follows AOSP PhoneNumberUtils.compare (loose): digits only, last 7+ digits must agree,
so +1 / national / international prefixes of any carrier/country match; e-mail addresses compare
case-insensitively. Never trusts a report that names a recipient the message was not sent to.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mms_pdu as P  # noqa: E402  (read-only use)

READ_STATUS = {128: "read", 129: "deleted-unread"}
MIN_MATCH = 7                       # AOSP PhoneNumberUtils MIN_MATCH
REASSEMBLY_TTL = 3 * 24 * 3600      # stock InboundSmsHandler keeps partial concat parts for days; bound it
MAX_PENDING = 32                    # bound memory against floods of fragments
MAX_SEGMENTS = 32

# per-recipient progression: a later report may not move a recipient backwards
_RANK = {"pending": 0, "deferred": 1, "forwarded": 1, "indeterminate": 1, "unrecognised": 2,
         "unreachable": 3, "expired": 3, "rejected": 3, "retrieved": 4, "deleted-unread": 5, "read": 6}


# ------------------------------------------------------------------ WAP push reassembly (UDH concat)
def parse_udh(udh):
    """-> (ref, total, seq, dst_port) from a TP-UDH (without the UDHL byte). Unknown IEs skipped."""
    ref = total = seq = port = None
    i = 0
    while i + 2 <= len(udh):
        iei, ln = udh[i], udh[i + 1]
        v = udh[i + 2:i + 2 + ln]
        if len(v) != ln:
            break
        if iei == 0x00 and ln == 3:
            ref, total, seq = v[0], v[1], v[2]
        elif iei == 0x08 and ln == 4:
            ref, total, seq = (v[0] << 8) | v[1], v[2], v[3]
        elif iei == 0x05 and ln == 4:
            port = (v[0] << 8) | v[1]
        elif iei == 0x04 and ln == 2:
            port = v[0]
        i += 2 + ln
    return ref, total, seq, port


class Reassembler:
    def __init__(self, ttl=REASSEMBLY_TTL, max_pending=MAX_PENDING):
        self.ttl, self.max = ttl, max_pending
        self.pending = {}                 # (sender, ref, total) -> dict(first=t, parts={seq: bytes})

    def add(self, sender, udh, body, now):
        ref, total, seq, _port = parse_udh(udh or b"")
        if ref is None or total in (None, 0, 1):
            return bytes(body)
        if not (1 <= seq <= total <= MAX_SEGMENTS):
            return None                   # malformed: drop the fragment
        self._expire(now)
        key = (norm_address(sender), ref, total)
        slot = self.pending.get(key)
        if slot is None:
            if len(self.pending) >= self.max:
                oldest = min(self.pending, key=lambda k: self.pending[k]["first"])
                del self.pending[oldest]
            slot = self.pending[key] = dict(first=now, parts={})
        slot["parts"].setdefault(seq, bytes(body))     # duplicate segment: keep the first copy
        if len(slot["parts"]) < total:
            return None
        del self.pending[key]
        return b"".join(slot["parts"][i] for i in range(1, total + 1))

    def _expire(self, now):
        for k in [k for k, s in self.pending.items() if now - s["first"] > self.ttl]:
            del self.pending[k]


# ------------------------------------------------------------------ classification
def _addr(v):
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    if isinstance(v, bytes):
        v = v.decode("utf-8", "replace")
    return str(v or "")


def _text(v):
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return str(v) if v is not None else ""


def classify(payload):
    try:
        push = P.parse_push(payload)
        if push["content_type"] != "application/vnd.wap.mms-message":
            return dict(kind="ignore", reason="push is " + push["content_type"])
        pdu = P.parse(push["body"])
    except (P.PduError, IndexError, ValueError) as e:
        return dict(kind="ignore", reason="malformed: %s" % e)
    t = pdu.get("message_type")
    if t == P.NOTIFICATION_IND:
        return dict(kind="notification", pdu=pdu)
    if t == P.DELIVERY_IND:
        mid = _text(pdu.get("message_id"))
        if not mid:
            return dict(kind="ignore", reason="delivery-ind without message-id")
        return dict(kind="delivery", message_id=mid, recipient=_addr(pdu.get("to")),
                    status=P.STATUS.get(pdu.get("status"), "indeterminate"), date=pdu.get("date"))
    if t == P.READ_ORIG_IND:
        mid = _text(pdu.get("message_id"))
        if not mid:
            return dict(kind="ignore", reason="read-orig-ind without message-id")
        return dict(kind="read", message_id=mid, reader=_addr(pdu.get("from")),
                    read=READ_STATUS.get(pdu.get("read_status"), "read"), date=pdu.get("date"))
    return dict(kind="ignore", reason="unrecognized PDU type %r" % (t,))


# ------------------------------------------------------------------ matching
def norm_address(a):
    a = _addr(a).strip()
    a = re.sub(r"/TYPE=.*$", "", a, flags=re.I)
    if "@" in a:
        return a.lower()
    return re.sub(r"\D", "", a)


def same_address(a, b):
    a, b = norm_address(a), norm_address(b)
    if not a or not b:
        return False
    if "@" in a or "@" in b:
        return a == b
    if len(a) == len(b):
        return a == b                     # includes short codes
    n = min(len(a), len(b))
    return n >= MIN_MATCH and a[-n:] == b[-n:]


def match(ev, outgoing):
    if ev.get("kind") not in ("delivery", "read"):
        return None
    who = ev["recipient"] if ev["kind"] == "delivery" else ev["reader"]
    for m in outgoing:
        if _text(m.get("message_id")) != ev["message_id"]:
            continue
        recips = list(m.get("recipients") or [])
        hit = next((r for r in recips if same_address(r, who)), None)
        if hit is None and len(recips) == 1 and not norm_address(who):
            hit = recips[0]               # some MMSCs omit To on 1:1 delivery reports
        if hit is None:
            return None                   # report names someone we never sent to: drop
        state = ev["status"] if ev["kind"] == "delivery" else ev["read"]
        return dict(message=m.get("id"), recipient=hit, state=state, date=ev.get("date"), kind=ev["kind"])
    return None


def recipient_state(old, ev_state):
    """Monotonic: never downgrade (e.g. a late 'deferred' after 'retrieved', or 'retrieved' after 'read')."""
    if old is None or _RANK.get(ev_state, 0) >= _RANK.get(old, 0):
        return ev_state
    return old
