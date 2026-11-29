"""MMS storage and transactions on top of the MessageStore database.

Additive only: tables `mms` and `mms_parts` keyed by messages.id; private files in
/var/lib/flip/mms/<id>/ (dirs 0700, files 0600, atomic write + fsync). The parent
message's body/status change only after durable retrieval/submission. The
notification itself (raw push) is never modified or deleted.
"""
from functools import partial
import hashlib
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

import mms_pdu as pdu
from flip_atomic import write_bytes, MAX_EXPLICIT_BYTES
import sqlite_durable   # rootfs-overlay/usr/local/lib/flip: every commit durable or CommitUncertain

SCHEMA = """
CREATE TABLE IF NOT EXISTS mms (
    message TEXT PRIMARY KEY, direction TEXT, transaction_id TEXT, mms_message_id TEXT,
    sender TEXT, recipients TEXT, subject TEXT, message_class TEXT, size INTEGER,
    expiry REAL, state TEXT, response TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS mms_parts (
    message TEXT, sequence INTEGER, content_type TEXT, name TEXT, content_id TEXT,
    charset INTEGER, path TEXT, size INTEGER, sha256 TEXT,
    PRIMARY KEY(message, sequence));
CREATE TABLE IF NOT EXISTS mms_part_roles (
    message TEXT, sequence INTEGER, role TEXT, PRIMARY KEY(message,sequence));
"""
EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/bmp": ".bmp",
       "image/vnd.wap.wbmp": ".wbmp", "text/plain": ".txt", "application/smil": ".smil",
       "text/x-vcard": ".vcf", "text/x-vcalendar": ".vcs", "audio/amr": ".amr",
       "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "video/3gpp": ".3gp", "video/mp4": ".mp4"}


def content_type_for(path):
    """An outgoing attachment's type from its name. A contact card goes as stock Messaging sends it, text/x-vcard
    (WSP well-known 0x07, which receivers know; the host's mimetypes says text/vcard)."""
    import mimetypes
    if str(path).lower().endswith(".vcf"):
        return "text/x-vcard"
    return mimetypes.guess_type(str(path))[0] or "application/octet-stream"


# One shared writer; larger MMS payloads opt in without changing legacy callers'1MiB contract.
atomic_write = partial(write_bytes, max_bytes=MAX_EXPLICIT_BYTES)

class MmsStore:
    def __init__(self, root=None):
        self.root = Path(root or os.environ.get("FLIP_SMS_STORE", "/var/lib/flip"))
        self.db = sqlite_durable.connect(self.root / "messages.sqlite", timeout=15)
        with sqlite_durable.closed_on_failure(self.db):   # a failed open leaves nothing open
            self.db.row_factory = sqlite3.Row
            self.db.executescript(SCHEMA)         # additive; never touches user_version
            self.files = self.root / "mms"
            self.files.mkdir(mode=0o700, exist_ok=True)

    # ------------------------------------------------ notification lookup
    def push_payload(self, message):
        """WSP push bytes for an incoming MMS notification (the storage contract)."""
        rows = self.db.execute("SELECT payload FROM parts WHERE message=? ORDER BY sequence",
                               (message,)).fetchall()
        if rows:
            return b"".join(bytes(r["payload"]) for r in rows)
        import sms_pdu   # the PDU decoder (rootfs-overlay/usr/local/lib/flip)
        for r in self.db.execute("SELECT hex FROM raw_pdus WHERE message=? ORDER BY received", (message,)):
            try:
                d = sms_pdu.decode_pdu(r["hex"])
            except ValueError:
                continue
            if d.get("payload"):
                return bytes(d["payload"])
        raise LookupError("no MMS notification stored for this message")

    def notification(self, message):
        return pdu.parse_notification(self.push_payload(message))

    def describe(self, message, private=False):
        row = self.db.execute("SELECT * FROM messages WHERE id=?", (message,)).fetchone()
        if not row:
            raise LookupError("unknown message")
        out = dict(id=message, direction=row["direction"], peer=row["peer"],
                   created=row["created"], status=row["status"])
        m = self.db.execute("SELECT * FROM mms WHERE message=?", (message,)).fetchone()
        if m:
            out.update(state=m["state"], sender=m["sender"], recipients=json.loads(m["recipients"] or "[]"),
                       subject=m["subject"], size=m["size"], message_class=m["message_class"])
        if row["direction"] == "incoming":
            try:
                n = self.notification(message)
                exp = n.get("expiry") or {}
                out.setdefault("state", "notified")
                out.update(sender=n.get("from"), subject=n.get("subject"), size=n.get("message_size"),
                           message_class=n.get("message_class"),
                           expiry=exp.get("absolute") or (row["created"] + exp["relative"] if "relative" in exp else None),
                           mms_version=n.get("mms_version"))
                if private:
                    out["content_location"] = n.get("content_location")
            except (LookupError, pdu.PduError) as e:
                out["notification_error"] = str(e)
        out["parts"] = [dict(sequence=p["sequence"], content_type=p["content_type"], name=p["name"],
                             path=p["path"], size=p["size"])
                        for p in self.db.execute("SELECT * FROM mms_parts WHERE message=? ORDER BY sequence",
                                                 (message,))]
        return out

    # ------------------------------------------------ durable retrieval
    def store_retrieved(self, message, raw, conf):
        d = self.files / message
        d.mkdir(mode=0o700, exist_ok=True)
        sqlite_durable.sync_directory(self.files)  # confirm new or previously uncertain incoming directory entry
        os.chmod(d, 0o700)
        atomic_write(d / "retrieve.pdu", raw)                  # raw data preserved
        parts, texts, roles = [], [], []
        for i, p in enumerate(conf.get("parts") or []):
            ext = EXT.get(p["content_type"], ".bin")
            path = d / ("part-%02d%s" % (i, ext))
            atomic_write(path, p["data"])
            charset = p["params"].get("charset")
            role = "attachment" if p["headers"].get("disposition") == "attachment" or p["content_type"] not in ("text/plain", "application/smil") else "inline"
            roles.append((message, i, role))
            if p["content_type"] == "text/plain" and role == "inline":
                texts.append(pdu.decode_text(p["data"], charset or pdu.UTF8))
            parts.append((message, i, p["content_type"], p["name"], p["headers"].get("content_id"),
                          charset, str(path), len(p["data"]), hashlib.sha256(p["data"]).hexdigest()))
        body = "\n".join(t for t in texts if t) or ("[%s]" % conf.get("subject") if conf.get("subject") else "[MMS]")
        recipients = (conf.get("to") or []) + (conf.get("cc") or [])
        with self.db:
            self.db.execute("DELETE FROM mms_parts WHERE message=?", (message,))
            self.db.executemany("INSERT INTO mms_parts VALUES (?,?,?,?,?,?,?,?,?)", parts)
            self.db.execute("DELETE FROM mms_part_roles WHERE message=?", (message,))
            self.db.executemany("INSERT INTO mms_part_roles VALUES(?,?,?)", roles)
            self.db.execute("INSERT OR REPLACE INTO mms VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (message, "incoming", conf.get("transaction_id"), conf.get("message_id"),
                             conf.get("from"), json.dumps(recipients), conf.get("subject"),
                             conf.get("message_class"), sum(x[7] for x in parts), None,
                             "retrieved", None, time.time()))
            self.db.execute("UPDATE messages SET body=?, status=? WHERE id=?", (body, "Received", message))
        return body

    def set_state(self, message, state, response=None):
        with self.db:
            self.db.execute("UPDATE mms SET state=?, response=?, updated=? WHERE message=?",
                            (state, response, time.time(), message))

    # ------------------------------------------------ outgoing
    def create_outgoing(self, recipients, text, attachments, subject=None):
        message = secrets.token_hex(16)
        body = text or ("[%d attachment%s]" % (len(attachments), "s" if len(attachments) != 1 else ""))
        d = self.files / message
        d.mkdir(mode=0o700)
        sqlite_durable.sync_directory(self.files)  # publish this message's directory before parts/DB acknowledgment
        stored = []
        for i, (ct, name, data) in enumerate(attachments):
            path = d / ("part-%02d%s" % (i, EXT.get(ct, ".bin")))
            atomic_write(path, data)
            stored.append((message, i, ct, name, None, None, str(path), len(data), hashlib.sha256(data).hexdigest()))
        with self.db:
            self.db.execute("INSERT INTO messages(id,direction,peer,created,body,status,kind) VALUES (?,?,?,?,?,?,?)",
                            (message, "outgoing", ",".join(recipients), time.time(), body, "Sending", "mms"))
            self.db.executemany("INSERT INTO mms_parts VALUES (?,?,?,?,?,?,?,?,?)", stored)
            self.db.executemany("INSERT INTO mms_part_roles VALUES(?,?,?)", [(message, i, "attachment") for i in range(len(stored))])
            self.db.execute("INSERT INTO mms VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (message, "outgoing", None, None, None, json.dumps(recipients), subject,
                             "personal", sum(x[7] for x in stored) + len((text or "").encode()), None,
                             "sending", None, time.time()))
        return message

    def retry_outgoing(self, message):
        """Resend (stock menu_resend) a multimedia message that certainly did not go: the MMSC refused it or the
        submission failed before it was sent ("Failed": state failed or rejected; never an ambiguous one, never one
        too large). Its parts are read back (each against its stored hash) before the row moves, then the row is
        taken back to Sending in one statement, so a second Resend or one already under way is refused.
        Returns (recipients, text, attachments, subject) for the submission."""
        row = self.db.execute("SELECT m.body, x.recipients, x.subject, x.size FROM messages m JOIN mms x ON "
                              "x.message=m.id WHERE m.id=?", (message,)).fetchone()
        if row is None:
            raise ValueError("Message cannot be resent")
        attachments, total = [], 0
        for part in self.db.execute("SELECT content_type, name, path, size, sha256 FROM mms_parts WHERE message=? "
                                    "ORDER BY sequence", (message,)):
            data = Path(part["path"]).read_bytes()
            if len(data) != part["size"] or hashlib.sha256(data).hexdigest() != part["sha256"]:
                raise ValueError("Attachment unavailable")
            attachments.append((part["content_type"], part["name"], data)); total += len(data)
        body = row["body"] or ""
        # the body is the text, or a placeholder when there was none: the stored size says which
        text = body if row["size"] - total == len(body.encode()) and body else None
        with self.db:
            changed = self.db.execute(
                "UPDATE messages SET status='Sending', created=? WHERE id=? AND direction='outgoing' AND kind='mms' "
                "AND status='Failed' AND id IN (SELECT message FROM mms WHERE state IN ('failed','rejected'))",
                (time.time(), message)).rowcount
            if not changed:
                raise ValueError("Message cannot be resent")
            self.db.execute("UPDATE mms SET state='sending', updated=? WHERE message=?", (time.time(), message))
        return json.loads(row["recipients"]), text, attachments, row["subject"]

    def finish_outgoing(self, message, status, state, transaction_id=None, mms_message_id=None, response=None):
        with self.db:
            self.db.execute("UPDATE mms SET state=?, transaction_id=?, mms_message_id=?, response=?, updated=? "
                            "WHERE message=?", (state, transaction_id, mms_message_id, response, time.time(), message))
            self.db.execute("UPDATE messages SET status=? WHERE id=?", (status, message))


# ---------------------------------------------------------------- transactions
def download(store, message, ctx, cfg, http, deferred=False):
    """Fetch M-Retrieve.conf, store durably, THEN report: NotifyResp(Retrieved) for an
    immediate (auto) retrieval, Acknowledge.ind for a deferred one (as Android does)."""
    state = store.db.execute("SELECT state FROM mms WHERE message=?", (message,)).fetchone()
    if state and state[0] in ("retrieved", "acknowledged"):
        # once only: a second request (Download pressed while the automatic retrieval held the operation lock) never
        # fetches again; the MMSC may have dropped it, and that failure would overwrite this state (2026-11-26)
        return store.db.execute("SELECT body FROM messages WHERE id=?", (message,)).fetchone()[0]
    n = store.notification(message)
    url = n.get("content_location")
    if not url:
        raise pdu.PduError("notification has no content location")
    exp = n.get("expiry") or {}
    created = store.db.execute("SELECT created FROM messages WHERE id=?", (message,)).fetchone()["created"]
    deadline = exp.get("absolute") or (created + exp["relative"] if "relative" in exp else None)
    conf, raw = kept_retrieval(store, message)
    if conf is None and deadline and time.time() > deadline:
        store.set_state(message, "expired")
        raise pdu.PduError("MMS expired on the server")
    rules = cfg.get("carrierRules") or {}
    import carrier_rules
    url = carrier_rules.retrieval_url(url, n.get("transaction_id"), rules)   # stock PushReceiver enabledTransID
    if conf is None:
        raw = http(ctx, cfg, "GET", url, max_bytes=int(cfg.get("maxMessageSize") or 1048576) + 65536)
        conf = pdu.parse(raw)
        if conf.get("message_type") != pdu.RETRIEVE_CONF:
            raise pdu.PduError("MMSC returned %s" % conf["type"])
        if conf.get("retrieve_status", 128) != 128:
            store.set_state(message, "retrieve-error", str(conf.get("retrieve_status")))
            raise pdu.PduError("retrieve status %s %s" % (conf.get("retrieve_status"), conf.get("retrieve_text") or ""))
    # Its files are synced first, its rows committed and confirmed after (sqlite_durable): an uncertain store raises
    # CommitUncertain here, before the MMSC is told, and keeps retrieve.pdu for the next attempt (kept_retrieval).
    body = store.store_retrieved(message, raw, conf)
    version = n.get("mms_version") or "1.2"
    tid = conf.get("transaction_id") if deferred else n.get("transaction_id")
    report = pdu.acknowledge_ind(tid, version) if deferred else pdu.notifyresp_ind(tid, pdu.STATUS_RETRIEVED, version)
    try:
        http(ctx, cfg, "POST", carrier_rules.report_url(cfg["mmsc"], url, rules), body=report)  # enabledNotifyWapMMSC
        state, response = "acknowledged", None
    except (OSError, ValueError, RuntimeError) as e: # content is already durable
        state, response = "retrieved", "report failed: %s" % e
    try:
        store.set_state(message, state, response)
    except sqlite3.Error:
        pass        # the content is confirmed on flash: only whether the report went is not recorded
    return body


def kept_retrieval(store, message):
    """(conf, raw) of a retrieval already saved for MESSAGE whose rows do not say retrieved (a failed or uncertain
    store, or a power cut that rolled them back): stored again from it, never fetched twice. (None, None) without one."""
    state = store.db.execute("SELECT state FROM mms WHERE message=?", (message,)).fetchone()
    if state and state[0] in ("retrieved", "acknowledged"):
        return None, None
    try:
        raw = (store.files / message / "retrieve.pdu").read_bytes()
        conf = pdu.parse(raw)
    except (OSError, pdu.PduError):
        return None, None
    if conf.get("message_type") != pdu.RETRIEVE_CONF or conf.get("retrieve_status", 128) != 128:
        return None, None
    return conf, raw


def unconfirmed(store, message, tid, response):
    """Record a submission whose outcome is unknown; the caller raises Ambiguous whether or not this record holds."""
    try:
        store.finish_outgoing(message, "Unknown", "ambiguous", tid, response=response)
    except sqlite3.Error:
        pass


def send(store, recipients, text, attachments, ctx, cfg, http, subject=None):
    message = store.create_outgoing(recipients, text, attachments, subject)
    return submit(store, message, recipients, text, attachments, ctx, cfg, http, subject)


def resend(store, message, ctx, cfg, http):
    """The same message again, in its own row (store.retry_outgoing says what may be resent)."""
    recipients, text, attachments, subject = store.retry_outgoing(message)
    return submit(store, message, recipients, text, attachments, ctx, cfg, http, subject)


def submit(store, message, recipients, text, attachments, ctx, cfg, http, subject=None):
    import mms_net
    tid = "T" + secrets.token_hex(8)
    req = pdu.send_req(tid, recipients, text, attachments, subject,
                       mms_version=str(cfg.get("mmsVersion") or "1.2"))
    limit = int(cfg.get("maxMessageSize") or 1048576)
    if len(req) > limit:
        store.finish_outgoing(message, "Failed", "too-large", tid)
        raise pdu.PduError("message is %d bytes; carrier limit %d" % (len(req), limit))
    try:
        raw = http(ctx, cfg, "POST", cfg["mmsc"], body=req)
    except mms_net.Ambiguous as e:
        unconfirmed(store, message, tid, str(e))   # never auto-retry
        raise
    except OSError as e:
        store.finish_outgoing(message, "Failed", "failed", tid, response=str(e))
        raise
    try:
        conf = pdu.parse(raw)
    except pdu.PduError as e:
        unconfirmed(store, message, tid, "Invalid submission confirmation")
        raise mms_net.Ambiguous("Submission outcome unknown") from e
    if conf.get("message_type") != pdu.SEND_CONF or "response_status" not in conf:
        unconfirmed(store, message, tid, "Missing submission confirmation")
        raise mms_net.Ambiguous("Submission outcome unknown")
    status = conf.get("response_status")
    text_status = pdu.RESPONSE_STATUS.get(status, str(status))
    if conf.get("message_type") == pdu.SEND_CONF and status == 128:
        try:
            store.finish_outgoing(message, "Sent", "sent", tid, conf.get("message_id"), text_status)
        except sqlite3.Error as e:
            # The MMSC took it. A record that failed or is unconfirmed never makes it unsent: the row stays Sending
            # (Resend refuses it) and the outcome is the unknown one (exit 3), never "failed".
            raise mms_net.Ambiguous("Message sent; its history is unconfirmed") from e
        return message
    store.finish_outgoing(message, "Failed", "rejected", tid, response=text_status)
    raise pdu.PduError("MMSC refused: %s %s" % (text_status, conf.get("response_text") or ""))
