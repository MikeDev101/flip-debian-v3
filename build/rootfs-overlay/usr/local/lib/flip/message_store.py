"""Durable SMS history and multipart reassembly, independent of AT text mode."""
import contextlib
import dataclasses
import fcntl
import hashlib
import heapq
import os
import re
from pathlib import Path
import sqlite3
import stat
import tempfile
import time
import uuid

import flip_journal
import person
import sms_pdu
import sqlite_durable

RADIO_UID = 1001       # the radio user: the RIL's bridge's files (docs/platform/privileges.md)

# The SMS spool: the radio adapter writes each received PDU, then links it as "<time>-<ms>-n<admission>.r<token>.pdu"
# (flip-rild.c save_incoming: a per-backend number and the backend's 16-hex token, so it never uses a name twice);
# before that "<time>-<ms>-<i>.pdu", which could repeat once the earlier file was gone. A name says nothing else: no
# SIM, no session. What the ingest reads and may remove: one name, no path, no leading dot (the adapter's temporaries).
SPOOL_READ = 8195            # the adapter writes at most 8192 hex digits and a newline (flip-rild.c save_incoming)
SPOOL_ENTRY = re.compile(r"[0-9A-Za-z][0-9A-Za-z_-]{0,63}(?:\.r[0-9a-f]{16})?\.pdu")

# Texts between the carrier's visual voicemail and the phone (OMTP and its relatives, and the one iPhones use): never
# shown, as stock's visual voicemail filter. One of them names the mailbox and its password.
# T-Mobile sends them to an application port (1808), others as ordinary texts.
VOICEMAIL_TEXT = re.compile(r"//[A-Z]{0,8}VVM:(?:STATUS|SYNC):|STATE\?state=|MBOXUPDATE\?m=")


def application_text(alphabet, payload):
    """The text of a message for an application port, which may be plain bytes."""
    return bytes(payload).decode("ascii", "replace") if alphabet == "binary" else sms_pdu.text(alphabet, payload)


# Unsent drafts (flip-message): one row per conversation key, and a head per key whose revision (the interface's
# monotonic clock, per boot) orders saves; cleared=1 marks a tombstone that an older autosave cannot pass.
DRAFT_SCHEMA = """CREATE TABLE IF NOT EXISTS message_drafts
        (key TEXT PRIMARY KEY, recipient TEXT, body TEXT, paths TEXT, updated REAL);
    CREATE TABLE IF NOT EXISTS message_draft_heads
        (key TEXT PRIMARY KEY, boot TEXT, revision INTEGER, cleared INTEGER);
    CREATE TABLE IF NOT EXISTS message_draft_deletions
        (key TEXT PRIMARY KEY, boot TEXT, revision INTEGER);"""


@dataclasses.dataclass(frozen=True)
class IngestSummary:
    """What one MessageStore.ingest() call did, as counts: the messages are in the store and their notices in the
    outbox, so nothing returned grows with the spool's backlog."""
    messages: int   # complete messages this call stored, each with its notification outbox row in the same transaction
    consumed: int   # spool entries whose removal this call confirmed (recorded now or by an earlier ingest)
    unread: int     # spool entries this call visited and did not read: gone since its listing, not a regular file of
                    # the spool's owner, or a failed read. Left as they are; every later ingest looks again.


def spool_names(directory, after, limit):
    """One pass over the spool (DIRECTORY, a descriptor), memory O(LIMIT): the LIMIT smallest spool names (SPOOL_ENTRY)
    greater than AFTER (None: from the first), in order, and how many spool names the pass saw. A spool that cannot be
    listed raises, as os.listdir did."""
    seen = [0]

    def names():
        with os.scandir(directory) as entries:
            for entry in entries:
                name = entry.name
                if not SPOOL_ENTRY.fullmatch(name):
                    continue
                seen[0] += 1
                if after is None or name > after:
                    yield name
    return heapq.nsmallest(limit, names()), seen[0]


class Busy(Exception):
    """An MMS transfer holds the message store's file operations; nothing was changed."""


class SpoolSyncUncertain(sqlite_durable.CommitUncertain):
    """The spool is not settled: the directory sync after its removals failed (a power cut may bring a removed file
    back), the store could not clear their record afterwards, an entry was kept (a marked name that no longer holds the
    recorded file, or whose unlink failed; a confirmed name whose row has no PDU to compare), or the spool path is a
    link or not a directory. Each consumed file's raw row keeps its name, the witness of its bytes and removal_pending=1 (a
    deleted message's row keeps only these), so a returned file is recognised and only removed; every later ingest
    retries, syncs the directory, then clears the marks. What was stored is committed and confirmed."""


# Stock's duplicate rule for an incoming SMS (tools/platform/sqlite-durability/inbound-dedup/STOCK-RULE.md):
# InboundSmsHandler.checkAndHandleDuplicate drops a PDU whose originator, concatenation (reference, count, sequence),
# service-centre timestamp and body match a raw row still kept, and SmsProvider keeps a delivered raw row for one hour
# by that timestamp (purgeDeletedMessagesInRawTable, 0x36ee80 ms). Neither the service centre's address nor the SIM is
# part of it: a network that delivers a text again after a reset before its acknowledgement (through another centre)
# is the case it answers. The window is MessageStore.DUPLICATE_WINDOW.


def duplicate_key(decoded):
    """The stock duplicate key of a decoded text or WAP push with a service-centre timestamp, as a digest (the user
    data's bytes stand for the body; stock compares the PDU when there is no body); None for anything else."""
    if decoded.get("kind") not in ("message", "wap") or decoded.get("timestamp") is None:
        return None
    concat = decoded.get("concat") or {}
    fields = (decoded.get("peer"), decoded["timestamp"], concat.get("reference"), concat.get("total"),
              concat.get("sequence"), decoded.get("ports"), decoded.get("alphabet"), bytes(decoded["payload"]).hex())
    return hashlib.sha256(repr(fields).encode()).hexdigest()


def spool_identity(name, witness=None):
    """The raw row id of the spool file NAME: SHA-256 of the name; with WITNESS (spool_read), of the name and those
    bytes, the identity of a different PDU found under a name whose row is already confirmed (a name used again)."""
    return hashlib.sha256(name.encode() + (b"\0" + witness.encode() if witness else b"")).hexdigest()


def spool_read(directory, name, owner):
    """(hex text, stat, witness) of the spool file NAME in DIRECTORY (a descriptor), or None: never through a link,
    never blocking (a FIFO), only a regular file of OWNER (the spool directory's owner: the radio user, its producer).
    The hex is the first 8194 characters as before; WITNESS is SHA-256 of the file's size and bytes, what its removal
    is later checked against."""
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
    except OSError:
        return None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner:
            return None
        data = b""
        while len(data) < SPOOL_READ and (chunk := os.read(descriptor, SPOOL_READ - len(data))):
            data += chunk
    except OSError:
        return None
    finally:
        os.close(descriptor)
    return data[:8194].decode("ascii", "replace").strip(), info, \
        hashlib.sha256(b"%d\n" % info.st_size + data).hexdigest()


def spool_remove(directory, name, witness, owner):
    """Remove the spool entry NAME (relative to DIRECTORY, a descriptor: unlinkat, nothing resolved outside it) only
    while it is still the file recorded with WITNESS (spool_read): a regular file, not a link, of OWNER, the same
    bytes, the same inode when removed. True once the name is gone (removed now, or already absent), False when the
    entry stays: another file or a link at that name, another user's, unreadable, or an unlink that failed."""
    if not SPOOL_ENTRY.fullmatch(name):
        return False
    try:
        os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    read = spool_read(directory, name, owner)
    if read is None or read[2] != witness:
        return False
    try:
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (read[1].st_dev, read[1].st_ino):
            return False
        os.unlink(name, dir_fd=directory)
    except OSError:
        return False
    return True


MMS_ATTEMPTS = 3      # automatic retrievals of one message across restarts before it is left to Download


def current_boot():
    """This boot's identity (the kernel's random boot id; FLIP_BOOT_ID for a test)."""
    try:
        return os.environ.get("FLIP_BOOT_ID") or Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return "unknown"


def mms_notification(payload):
    """Whether an MMS WAP push is a notification of a message to retrieve (M-Notification.ind), the one kind that
    becomes a message. Stock PushReceiver matches a delivery or read report to the message it was sent with and drops
    any other (never a new conversation); this system asks for no reports, so they are kept hidden, like a carrier's
    service push. Without the MMS library every MMS push counts, as before it was used."""
    try:
        from mms import reports
    except ImportError:
        return True
    return reports.classify(bytes(payload))["kind"] == "notification"


def mms_peer(payload):
    try:
        from mms.mms_pdu import parse_notification
        sender = parse_notification(bytes(payload)).get("from") or ""
        sender = sender.split("/TYPE=", 1)[0].strip()
        if re.fullmatch(r"\+?[0-9]{1,40}", sender) or ("@" in sender and len(sender) < 128):
            return sender
    except (ImportError, ValueError):
        pass
    return "Unknown sender"


def phone_key(value):
    digits = "".join(c for c in value if c.isascii() and c.isdigit())
    return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits


class MessageStore:
    def __init__(self, root=None):
        # An empty FLIP_SMS_STORE means unset: Path("") would be the caller's working directory.
        self.root = Path(root or os.environ.get("FLIP_SMS_STORE") or "/var/lib/flip")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.root / "messages.sqlite"
        self.db = sqlite_durable.connect(self.path, timeout=15)     # every commit durable or CommitUncertain
        with sqlite_durable.closed_on_failure(self.db):   # a failed open leaves nothing open
            os.chmod(self.path, 0o600)
            person.own(self.path)
            self.db.row_factory = sqlite3.Row
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY, direction TEXT, peer TEXT, created REAL,
                    body TEXT, status TEXT, kind TEXT);
                CREATE INDEX IF NOT EXISTS message_date ON messages(created DESC);
                CREATE TABLE IF NOT EXISTS message_notification_outbox(message TEXT PRIMARY KEY);
                -- automatic MMS retrievals handed on: the boot they were started in, how many times
                CREATE TABLE IF NOT EXISTS mms_auto_pending(message TEXT PRIMARY KEY, boot TEXT NOT NULL,
                    attempts INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS raw_pdus (
                    id TEXT PRIMARY KEY, hex TEXT, received REAL, kind TEXT, message TEXT);
                CREATE TABLE IF NOT EXISTS parts (
                    message TEXT, sequence INTEGER, total INTEGER, reference INTEGER,
                    alphabet TEXT, payload BLOB, received REAL,
                    PRIMARY KEY(message, sequence));
                CREATE TABLE IF NOT EXISTS outbound (
                    message TEXT, sequence INTEGER, reference INTEGER, peer TEXT,
                    created REAL, status INTEGER, PRIMARY KEY(message, sequence));
                CREATE INDEX IF NOT EXISTS report_match ON outbound(reference,peer,created);
                CREATE TABLE IF NOT EXISTS message_file_cleanup(message TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS voicemail_texts(id TEXT PRIMARY KEY, peer TEXT, body TEXT);
            """)
            if "message" not in {row[1] for row in self.db.execute("PRAGMA table_info(raw_pdus)")}:
                self.db.execute("ALTER TABLE raw_pdus ADD COLUMN message TEXT")
                self.db.commit()
            # The spool removal ledger (ingest): additive, NULL on every older row.
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(raw_pdus)")}
            for column in ("spool TEXT", "spool_digest TEXT", "removal_pending INTEGER", "duplicate_key TEXT"):
                if column.split()[0] not in columns:
                    self.db.execute(f"ALTER TABLE raw_pdus ADD COLUMN {column}")
            self.db.execute("CREATE INDEX IF NOT EXISTS raw_removal ON raw_pdus(removal_pending) WHERE removal_pending=1")
            self.db.execute("CREATE INDEX IF NOT EXISTS raw_duplicate ON raw_pdus(duplicate_key) WHERE duplicate_key IS NOT NULL")
            if self.db.execute("PRAGMA user_version").fetchone()[0] < 1:
                with self.db:
                    for row in self.db.execute("SELECT id,hex,message FROM raw_pdus WHERE kind='mms'").fetchall():
                        try:
                            decoded = sms_pdu.decode_pdu(row["hex"])
                        except ValueError:
                            continue
                        if not decoded.get("concat") and not sms_pdu.is_mms_push(decoded.get("payload", [])):
                            self.db.execute("UPDATE raw_pdus SET kind='service' WHERE id=?", (row["id"],))
                            self.db.execute("UPDATE messages SET kind='service',status='Hidden' WHERE id=? AND direction='incoming'",
                                            (row["message"],))
                    self.db.execute("PRAGMA user_version=1")
            self.update_mms_senders()

    def update_mms_senders(self):
        try:
            from mms.mms_pdu import parse_notification
        except ImportError:
            return
        # One additive migration. TP-OA is the carrier's WAP transport address,
        # not the sender of an MMS; never expose the subscriber's own number.
        if self.db.execute("PRAGMA user_version").fetchone()[0] >= 2:
            return
        with self.db:
            for row in self.db.execute("SELECT id,body FROM messages WHERE kind='mms' AND direction='incoming'").fetchall():
                parts = self.db.execute("SELECT payload FROM parts WHERE message=? ORDER BY sequence", (row["id"],)).fetchall()
                payload = b"".join(bytes(x[0]) for x in parts)
                if not payload:
                    raw = self.db.execute("SELECT hex FROM raw_pdus WHERE message=? ORDER BY received LIMIT 1", (row["id"],)).fetchone()
                    if raw:
                        try: payload = bytes(sms_pdu.decode_pdu(raw[0]).get("payload", []))
                        except ValueError: pass
                if payload:
                    self.db.execute("UPDATE messages SET peer=? WHERE id=?", (mms_peer(payload), row["id"]))
                    if row["body"] == "[MMS notification]":
                        self.db.execute("UPDATE messages SET body='Multimedia message' WHERE id=?", (row["id"],))
            self.db.execute("PRAGMA user_version=2")

    def close(self):
        self.db.close()

    def outgoing(self, peer, body, total):
        identifier = uuid.uuid4().hex
        with self.db:
            self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                (identifier, "outgoing", peer, time.time(), body, f"Sending 0/{total}", "message"))
        return identifier

    def retry(self, identifier, total):
        """Take a message that certainly did not go ("Failed": no part accepted, the failure was not ambiguous)
        back to Sending, in one statement, and return (peer, body). Anything else (sent, partly sent, unconfirmed,
        incoming, multimedia, gone, or a second Resend already under way) is refused: never send twice."""
        with self.db:
            changed = self.db.execute("""UPDATE messages SET status=?, created=? WHERE id=? AND direction='outgoing'
                AND kind='message' AND status='Failed'""", (f"Sending 0/{total}", time.time(), identifier)).rowcount
            row = self.db.execute("SELECT peer, body FROM messages WHERE id=?", (identifier,)).fetchone()
        if not changed or row is None:
            raise ValueError("Message cannot be resent")
        return row["peer"], row["body"]

    def accepted(self, identifier, sequence, total, reference):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT peer FROM messages WHERE id=?", (identifier,)).fetchone()
            if row is None:
                # A local delete does not undo the modem's acknowledgement.
                return
            self.db.execute("INSERT INTO outbound VALUES(?,?,?,?,?,NULL)",
                (identifier, sequence, reference, phone_key(row["peer"]), time.time()))
            self.db.execute("UPDATE messages SET status=? WHERE id=?",
                ("Sent" if sequence == total else f"Sending {sequence}/{total}", identifier))
            if sequence == total:
                self._delivery_status(identifier)

    # Outgoing rows a sender left behind (it died, or its first record was unconfirmed): each kind with the lock its
    # sender holds while it sends. Stock (FPMessaging handleBootCompleted) moves its outbox to Failed; a part or the
    # MMSC may already have taken it, so here such a row becomes Unconfirmed: never Failed, never resent, never deleted.
    # The SMS sender's lock is root's /run/lock/flip-modem.lock (0644: flip-sms and flip-modem create it); the MMS
    # sender's is mms-operation.lock in the store (the person's, 0600). Both are only ever OPENED READ-ONLY here: flock
    # needs no write access, so the interface's own user can take the root-owned lock without any mode change.
    MODEM_LOCK = "/run/lock/flip-modem.lock"          # the path flip-sms and flip-modem hold (tests patch this attribute)
    STALE_SENDING = ("message", "mms")

    def _settle_sms(self):
        """Inside the caller's transaction: an SMS row still "Sending k/N" becomes Unconfirmed (flip-sms's own word for
        a submission whose outcome is not known)."""
        return self.db.execute("""UPDATE messages SET status='Unconfirmed' WHERE direction='outgoing'
            AND kind='message' AND status LIKE 'Sending %'""").rowcount

    def _settle_mms(self):
        """Inside the caller's transaction: an MMS that MmsStore left sending (messages.status "Sending" AND its mms row
        "sending") becomes what mms_store.submit writes for an ambiguous submission: status "Unknown", state
        "ambiguous" (finish_outgoing); both rows in this one transaction or neither. A row whose two halves do not agree
        (no mms table, no mms row, another state) is left exactly as it is: it is not this kind of stale row."""
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mms'").fetchone():
            return 0                                        # MmsStore never created its table: no MMS it left sending
        settled, after, now = 0, None, time.time()
        while batch := self._stale_mms_batch(after):    # at most MMS_BATCH ids in memory, ascending, each once
            marks = ",".join("?" * len(batch))
            states = self.db.execute(f"UPDATE mms SET state='ambiguous', updated=? WHERE state='sending' "
                                     f"AND message IN ({marks})", (now, *batch)).rowcount
            statuses = self.db.execute(f"UPDATE messages SET status='Unknown' WHERE status='Sending' "
                                       f"AND id IN ({marks})", batch).rowcount
            if states != len(batch) or statuses != len(batch):   # never one half without the other
                raise sqlite3.IntegrityError("MMS stale settle: rows changed under the lock")
            settled, after = settled + len(batch), batch[-1]
        return settled

    MMS_BATCH = 64

    def _stale_mms_batch(self, after):
        """The next at most MMS_BATCH ids, in ascending id order after `after` (None: from the start), of outgoing MMS
        whose two halves both still say sending. Keyset paging on the primary key inside the caller's one transaction:
        each id once, none skipped. Once the first batch is written this transaction holds the write lock, so no other
        writer can commit a row and the walk ends; a row that changed before that first write fails the rowcount
        guard and the whole settle rolls back."""
        return [row[0] for row in self.db.execute("""SELECT m.id FROM messages m JOIN mms x ON x.message=m.id
            WHERE m.direction='outgoing' AND m.kind='mms' AND m.status='Sending' AND x.state='sending'
            AND (? IS NULL OR m.id > ?) ORDER BY m.id LIMIT ?""", (after, after, self.MMS_BATCH))]

    def _sender_lock(self, kind):
        return Path(self.MODEM_LOCK) if kind == "message" else self.root / "mms-operation.lock"

    def settle_stale_sending(self, held=()):
        """Settle the rows of every kind whose sender is gone: its lock taken without waiting (a killed sender's flock is
        released by the kernel), or HELD by the caller itself. Returns how many rows became Unconfirmed. A kind whose
        lock is busy (a send under way), or does not exist (no sender has created it: nothing can be held, so nothing is
        settled until one exists), is left as it is."""
        settled = 0
        for kind in self.STALE_SENDING:
            descriptor = None
            if kind not in held:
                try:
                    descriptor = os.open(self._sender_lock(kind), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:                             # busy (a sender is running), absent or unreadable
                    if descriptor is not None:
                        os.close(descriptor)
                    continue
            try:
                with self.db:
                    settled += self._settle_sms() if kind == "message" else self._settle_mms()
            finally:
                if descriptor is not None:
                    os.close(descriptor)                    # the lock is held through the commit, released here
        return settled

    def failed(self, identifier, submitted, total, uncertain=False):
        with self.db:
            self.db.execute("UPDATE messages SET status=? WHERE id=?",
                (f"Partially sent ({submitted}/{total})" if submitted else "Unconfirmed" if uncertain else "Failed", identifier))

    def _report(self, report, received):
        reference_time = report["timestamp"] or received
        row = self.db.execute("""SELECT * FROM outbound WHERE reference=? AND peer=?
            AND created BETWEEN ? AND ? ORDER BY ABS(created-?) LIMIT 1""",
            (report["reference"], phone_key(report["peer"]), reference_time - 86400,
             reference_time + 86400, reference_time)).fetchone()
        if row is None:
            return
        status = report["status"]
        self.db.execute("UPDATE outbound SET status=? WHERE message=? AND sequence=?",
                        (status, row["message"], row["sequence"]))
        self._delivery_status(row["message"])
        return row["message"]

    def _delivery_status(self, identifier):
        statuses = [r[0] for r in self.db.execute("SELECT status FROM outbound WHERE message=?", (identifier,))]
        current = self.db.execute("SELECT status FROM messages WHERE id=?", (identifier,)).fetchone()[0]
        if current.startswith(("Sending", "Partially")):
            return
        if statuses and all(s == 0 for s in statuses):
            result = "Delivered"
        elif statuses and all(s is not None and 0 <= s < 32 for s in statuses):
            result = "Completed (delivery unconfirmed)"
        elif any(s is not None and 64 <= s < 128 for s in statuses):
            result = "Delivery failed"
        elif any(s is not None for s in statuses):
            result = "Sent (delivery pending)"
        else:
            return
        self.db.execute("UPDATE messages SET status=? WHERE id=?", (result, identifier))

    def _incoming(self, identifier, decoded, received):
        created = decoded.get("timestamp") or received
        concat = decoded["concat"]
        if concat is None:
            kind = decoded["kind"]
            if kind == "wap":
                if not sms_pdu.is_mms_push(decoded["payload"]) or not mms_notification(decoded["payload"]):
                    return None, False
                kind = "mms"
            body = "Multimedia message" if kind == "mms" else application_text(decoded["alphabet"], decoded["payload"]) \
                if kind == "data" else decoded["text"]
            peer = mms_peer(decoded["payload"]) if kind == "mms" else decoded["peer"]
            if kind in ("message", "data") and VOICEMAIL_TEXT.match(body):
                return self._voicemail_text(identifier, identifier, peer, body)
            if kind == "data":
                return None, False                  # for an application this system does not have; the raw PDU is kept
            self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                (identifier, "incoming", peer, created, body, "Unread", kind))
            return identifier, True
        group = None
        candidates = self.db.execute("""SELECT DISTINCT parts.message FROM parts JOIN messages
            ON messages.id=parts.message WHERE messages.peer=? AND messages.status='Receiving'
            AND parts.reference=? AND parts.total=? AND
            (parts.alphabet=? OR (? AND (parts.alphabet='gsm7' OR parts.alphabet LIKE 'gsm7:%')))
            AND parts.received>?""",
            (decoded["peer"], concat["reference"], concat["total"], decoded["alphabet"],
             decoded["alphabet"]=='gsm7' or decoded["alphabet"].startswith('gsm7:'), received - 86400))
        payload = bytes(decoded["payload"])
        for candidate in candidates:
            part = self.db.execute("SELECT payload FROM parts WHERE message=? AND sequence=?",
                                  (candidate[0], concat["sequence"])).fetchone()
            if part is None or part[0] == payload:
                group = candidate[0]
                break
        if group is None:
            group = identifier
            self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                (group, "incoming", decoded["peer"], created, "Receiving multipart message...", "Receiving",
                 "service" if decoded["kind"] == "data" else decoded["kind"]))
        self.db.execute("INSERT OR IGNORE INTO parts VALUES(?,?,?,?,?,?,?)",
            (group, concat["sequence"], concat["total"], concat["reference"], decoded["alphabet"], payload, received))
        parts = list(self.db.execute("SELECT sequence,payload,alphabet FROM parts WHERE message=? ORDER BY sequence", (group,)))
        if len(parts) != concat["total"]:
            return group, False
        if [r["sequence"] for r in parts] != list(range(1, concat["total"] + 1)):
            return group, False
        # National-language headers belong to each segment. A sender may change
        # tables between segments; never decode every part with the last table.
        if any(r['alphabet'].startswith('gsm7:') for r in parts):
            body=''.join(sms_pdu.text(r['alphabet'],r['payload']) for r in parts)
        else:
            body = sms_pdu.text(decoded["alphabet"], b"".join(r["payload"] for r in parts))
        if decoded["kind"] == "data":
            body = application_text(decoded["alphabet"], b"".join(r["payload"] for r in parts))
            if VOICEMAIL_TEXT.match(body):
                return self._voicemail_text(identifier, group, decoded["peer"], body)
            self.db.execute("UPDATE messages SET status='Hidden' WHERE id=?", (group,))
            return group, False
        kind = self.db.execute("SELECT kind FROM messages WHERE id=?", (group,)).fetchone()[0]
        if decoded["kind"] == "wap" or kind == "wap":
            whole = b"".join(r["payload"] for r in parts)
            if not sms_pdu.is_mms_push(whole) or not mms_notification(whole):
                self.db.execute("UPDATE messages SET kind='service',status='Hidden' WHERE id=?", (group,))
                return group, False
            body, kind = "Multimedia message", "mms"
            self.db.execute("UPDATE messages SET peer=? WHERE id=?", (mms_peer(b"".join(r["payload"] for r in parts)), group))
        if kind == "message" and VOICEMAIL_TEXT.match(body):
            return self._voicemail_text(identifier, group, decoded["peer"], body)
        self.db.execute("UPDATE messages SET body=?,status='Unread',kind=? WHERE id=?", (body, kind, group))
        return group, True

    def _voicemail_text(self, identifier, group, peer, body):
        """Keep a visual voicemail text aside for flip-vvm, and nothing else of it: no message, no PDU."""
        self.db.execute("INSERT INTO voicemail_texts VALUES(?,?,?)", (identifier, peer, body))
        self.db.execute("UPDATE raw_pdus SET message=? WHERE id=?", (group, identifier))
        self._delete_rows(group)
        return None, False

    def voicemail_texts(self):
        return [tuple(row) for row in self.db.execute("SELECT id,peer,body FROM voicemail_texts ORDER BY rowid").fetchall()]

    def voicemail_text_done(self, identifier):
        with self.db:
            self.db.execute("DELETE FROM voicemail_texts WHERE id=?", (identifier,))

    def _voicemail(self, indication):
        """Persist the network's voicemail indication: count, -1 = waiting (number
        unknown), 0 = none. Survives reboot like Android's stored indicator. The file is the radio user's
        (radio/voicemail; the RIL's bridge writes it too, docs/platform/privileges.md), "voicemail" a link to it."""
        self.voicemail_indicated = True
        directory = self.root / "radio"
        directory.mkdir(mode=0o750, parents=True, exist_ok=True)
        path = directory / "voicemail"
        fd, temporary = tempfile.mkstemp(prefix=".voicemail-",dir=directory)
        try:
            os.fchmod(fd, 0o640)                                # radio's; the GUI (group radio) reads it
            if os.geteuid() == 0:
                os.fchown(fd, RADIO_UID, RADIO_UID)
            with os.fdopen(fd,"w") as output:
                output.write(f"{indication['count'] if indication['waiting'] else 0}\n")
                output.flush();os.fsync(output.fileno())
            os.replace(temporary, path)
            descriptor=os.open(directory,os.O_DIRECTORY|os.O_RDONLY|os.O_CLOEXEC)
            try:os.fsync(descriptor)
            finally:os.close(descriptor)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def voicemail(self):
        try:
            value = int((self.root / "radio" / "voicemail").read_text().strip())
        except (OSError, ValueError):
            return 0
        return value if -1 <= value <= 255 else 0

    voicemail_indicated = False     # by a text this object took in (flip-sms-event)

    DUPLICATE_WINDOW = 3600     # seconds (stock: one hour by the service-centre timestamp, duplicate_key above); 0 turns
                                # the duplicate rule off (host suites about other things). Fixed in production.
    INGEST_BATCH = 64   # spool entries per ingest transaction, and marks per removal page: bounds the names held, the
                        # dirty pages of one transaction (cache_spill is off) and the rows read at once. Fixed in
                        # production; host tests set it on an instance.

    def ingest(self):
        """Commit raw data and decoded content before removing native spool files, then confirm their removal.
        Returns an IngestSummary (counts only), or raises: see _ingest."""
        # Coordinate all ingesters; the radio never waits on this lock to ACK.
        with open(self.root / "sms-index.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                spool = os.open(self.root / "messages", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            except (FileNotFoundError, PermissionError):
                # no spool yet, or not this user's to read (the radio's, 0700: the GUI's ingests see nothing, as before)
                return IngestSummary(0, 0, 0)
            except OSError as error:                      # a link or not a directory: never read through, said
                raise SpoolSyncUncertain(f"spool not opened: {error}") from error
            try:
                return self._ingest(spool)
            finally:
                os.close(spool)

    def _ingest(self, spool):
        """SPOOL: the spool directory's descriptor. The spool is taken in batches of at most INGEST_BATCH entries in
        name order (_ingest_batch: one transaction each), then every mark is settled in pages (_remove_marked). Memory,
        the rows of one transaction and what is returned grow with the batch, not with the backlog.

        Every spool file is consumed in the transaction that records it, and its raw row keeps its name, the witness of
        the bytes read and removal_pending=1 in that same transaction. One barrier confirms the batches before any file
        goes. Then each marked name is removed if it is still that file (spool_remove), the directory is synced, and
        only the marks of names now gone are cleared. Every ingest, an empty one too, does this for every mark left by
        an earlier one: what has come back under a marked name is removed, never stored again, never a new notice; an
        entry that is not the recorded file (or whose removal failed) stays, its mark stays, and the ingest says so. A
        name whose row is confirmed is consumed only when the file holds exactly the recorded PDU; other bytes are a new
        PDU (the name used again).

        Finite under a producer that keeps writing: the call takes at most as many entries as its first pass listed
        (each batch spends its size from that budget), and a cursor (the last name of the previous batch) only moves
        forward. An entry it does not visit is one published during the call, behind the cursor or after the last name
        taken, or one listed at the start whose place an entry published during the call took (the batches take the
        smallest names after the cursor). So each entry left was saved during this call, or stands for one that was;
        flip-rild asks flip-hookd for flip-sms-event after every PDU it saves (spawn_hook), and that run takes
        sms-index.lock after this one. A backlog left from before the producer starts (flip-stock-radio) is taken in
        one call.

        A batch's failure (CommitUncertain, poisoned or not, or a plain error) stops the call and raises as before:
        the batches before it are committed and their files are still in the spool under their marks (the next ingest
        removes them and stores nothing again); that batch's files and later ones stay unrecorded for the next
        ingest."""
        owner = os.fstat(spool).st_uid
        messages = unread = unproven = 0
        batch, budget = spool_names(spool, None, self.INGEST_BATCH)
        while batch:
            stored, skipped, kept = self._ingest_batch(spool, owner, batch)
            messages, unread, unproven = messages + stored, unread + skipped, unproven + kept
            budget -= len(batch)
            if budget <= 0:
                break
            batch = spool_names(spool, batch[-1], min(self.INGEST_BATCH, budget))[0]
        consumed, kept = self._remove_marked(spool, owner)
        if kept or unproven:
            raise SpoolSyncUncertain(f"{kept + unproven} spool entries kept: not the recorded file, its removal "
                                     "failed, or a confirmed name without a recorded PDU to compare; retried by the "
                                     "next ingest")
        return IngestSummary(messages, consumed, unread)

    def _ingest_batch(self, spool, owner, names):
        """One transaction for the spool entries NAMES (one batch of _ingest): (complete messages stored, entries not
        read, confirmed names kept because their row has no PDU to compare)."""
        completed, unread, unproven = [], 0, 0
        with self.db:
            # Keys kept for a deleted message (_delete_rows) once no redelivery can match them any more.
            self.db.execute("""DELETE FROM raw_pdus WHERE kind='removed' AND hex IS NULL AND removal_pending IS NULL
                AND duplicate_key IS NOT NULL AND received<?""", (time.time() - 2 * self.DUPLICATE_WINDOW,))
            for name in names:                          # spool names only (spool_names)
                identifier = spool_identity(name)
                recorded = self.db.execute("SELECT removal_pending, hex FROM raw_pdus WHERE id=?",
                                           (identifier,)).fetchone()
                if recorded and recorded[0] == 1:
                    continue                    # marked already: removed below only if it is still that file
                read = spool_read(spool, name, owner)
                if read is None:
                    unread += 1
                    continue
                hexadecimal, info, witness = read
                received = info.st_mtime
                if recorded:
                    if recorded[1] is None:
                        # a confirmed row without its PDU to compare: whether this is that file cannot be shown,
                        # so it is neither stored nor removed, and the ingest says so
                        unproven += 1
                        continue
                    if recorded[1] == hexadecimal:
                        # the recorded file itself (recorded before this ledger, or come back): consumed, never
                        # stored again, its removal tracked from now on
                        self.db.execute("UPDATE raw_pdus SET removal_pending=1, spool=?, spool_digest=? WHERE id=?",
                                        (name, witness, identifier))
                        continue
                    # Different bytes under a confirmed name: a new PDU whose producer used the name again after the
                    # earlier file was consumed. Its identity is the name with these bytes.
                    identifier = spool_identity(name, witness)
                    again = self.db.execute("SELECT removal_pending FROM raw_pdus WHERE id=?", (identifier,)).fetchone()
                    if again:
                        if again[0] != 1:       # these very bytes recorded under it before: consumed, never again
                            self.db.execute("""UPDATE raw_pdus SET removal_pending=1, spool=?, spool_digest=?
                                WHERE id=?""", (name, witness, identifier))
                        continue
                try:
                    decoded = sms_pdu.decode_pdu(hexadecimal)
                except ValueError:
                    decoded = dict(kind="unsupported")
                key = duplicate_key(decoded) if self.DUPLICATE_WINDOW else None
                earlier = None
                if key and self.DUPLICATE_WINDOW and decoded["timestamp"] >= time.time() - self.DUPLICATE_WINDOW:
                    earlier = self.db.execute("""SELECT r.message, m.status FROM raw_pdus r LEFT JOIN messages m
                        ON m.id=r.message WHERE r.duplicate_key=? ORDER BY r.rowid LIMIT 1""", (key,)).fetchone()
                self.db.execute("""INSERT INTO raw_pdus(id,hex,received,kind,spool,spool_digest,removal_pending,
                    duplicate_key) VALUES(?,?,?,?,?,?,1,?)""",
                    (identifier, hexadecimal, received, decoded["kind"], name, witness, key))
                if decoded.get("mwi"):
                    self._voicemail(decoded["mwi"])
                if decoded["kind"] == "report":
                    message = self._report(decoded, received)
                elif decoded["kind"] in ("type0", "indicator"):
                    message = None   # stock never shows these; the raw PDU is kept
                elif decoded["kind"] == "unsupported":
                    self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                        (identifier, "incoming", "Unknown sender", received,
                         "[Unsupported or damaged SMS]", "Unread", "unsupported"))
                    completed.append(identifier)
                    message = identifier
                elif earlier and earlier[1] != "Receiving":
                    # Delivered already (or deleted by the person since): stock discards it. Its raw row points at the
                    # first copy's message; no second message, no second notice. A segment of a multipart still being
                    # received goes on below, where an equal part is the same part (stock replaces a pending one).
                    message = earlier[0]
                    if message is None:     # the first copy's message is gone: keep no text, only the key
                        self.db.execute("UPDATE raw_pdus SET hex=NULL, kind='removed' WHERE id=?", (identifier,))
                else:
                    message, ready = self._incoming(identifier, decoded, received)
                    if ready:
                        completed.append(message)
                self.db.execute("UPDATE raw_pdus SET message=? WHERE id=?", (message, identifier))
                if decoded["kind"] == "wap":
                    kind = self.db.execute("SELECT kind FROM messages WHERE id=?", (message,)).fetchone() if message else None
                    if kind:
                        self.db.execute("UPDATE raw_pdus SET kind=? WHERE message=?", (kind[0], message))
                    else:
                        self.db.execute("UPDATE raw_pdus SET kind='service' WHERE id=?", (identifier,))
            self.db.executemany("""INSERT OR IGNORE INTO message_notification_outbox
                SELECT id FROM messages WHERE id=? AND direction='incoming' AND kind NOT IN ('service','wap')""",
                [(message,) for message in completed])
        return len(completed), unread, unproven

    def _remove_marked(self, spool, owner):
        """Settle every mark (removal_pending=1: this call's and earlier ones'), in pages of INGEST_BATCH by rowid:
        (names confirmed gone, marks kept). Raises SpoolSyncUncertain at once when a page's directory sync or its clear
        fails, CommitUncertain when the barrier does; what is not settled keeps its mark for the next ingest."""
        after, consumed, kept, confirmed = 0, 0, 0, False
        while marked := self.db.execute("""SELECT rowid, id, spool, spool_digest FROM raw_pdus
                WHERE removal_pending=1 AND rowid>? ORDER BY rowid LIMIT ?""", (after, self.INGEST_BATCH)).fetchall():
            after = marked[-1][0]
            # A spool file goes only once what records it is confirmed on flash, also one recorded by an earlier
            # ingest whose commit was uncertain (nothing new was written now): this barrier confirms it, or raises
            # CommitUncertain and every file stays for the next ingest. One barrier before the first page covers all.
            if not confirmed:
                self.db.barrier()
                confirmed = True
            # A marked name is removed only while it still holds the recorded file, and only a name that gives its
            # row's id (one of this spool's names); the mark of a name that is not gone stays.
            gone = [(identifier,) for _, identifier, name, witness in marked
                    if name and witness and identifier in (spool_identity(name), spool_identity(name, witness))
                    and spool_remove(spool, name, witness, owner)]
            kept += len(marked) - len(gone)
            # The removals reach flash too: a removed file that came back after a power cut would be a new arrival
            # once its records are gone (its message deleted). Only then are the marks cleared.
            if gone:
                try:
                    os.fsync(spool)
                except OSError as error:
                    raise SpoolSyncUncertain(f"spool removal unconfirmed: {error}") from error
                try:
                    with self.db:
                        self.db.executemany("""DELETE FROM raw_pdus WHERE id=? AND removal_pending=1 AND hex IS NULL
                            AND duplicate_key IS NULL""", gone)     # a deleted message's key stays its hour
                        self.db.executemany("""UPDATE raw_pdus SET removal_pending=NULL, spool=NULL, spool_digest=NULL
                            WHERE id=?""", gone)
                except sqlite3.Error as error:
                    raise SpoolSyncUncertain(f"spool removal confirmed, its record not cleared: {error}") from error
                consumed += len(gone)
        return consumed, kept

    def notify_pending(self, events=None, arrived_mms=None):
        """Whichever ingester wins leaves a durable event for the hook or UI to drain.

        ARRIVED_MMS, a list: the batch's new incoming multimedia messages are added to it and left out of the hint.
        The caller retrieves them at once and the retrieval announces each when it ends, retrieved or not: stock with
        auto-retrieval on (DownloadManager, pref_key_mms_auto_retrieval, on by default) notifies after it, with the
        message's content. Without the list every message is announced here, as before.

        A private store never writes the real phone's event file without an
        explicit event path. One aggregate hint covers a batch; duplicate hints
        after an interrupted commit are harmless to the UI's message-ID guard.
        """
        events = events or self.events_path()
        if not events:
            return False
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            pending = [row[0] for row in self.db.execute('SELECT message FROM message_notification_outbox')]
            if not pending:
                return False
            retrieving = [] if arrived_mms is None else [row[0] for row in self.db.execute(
                """SELECT m.id FROM message_notification_outbox o JOIN messages m ON m.id=o.message
                   WHERE m.kind='mms' AND m.direction='incoming' ORDER BY m.rowid""")]
            announced = len(pending) > len(retrieving)
            boot = current_boot()
            self.db.executemany("INSERT OR REPLACE INTO mms_auto_pending VALUES(?,?,1)", [(m, boot) for m in retrieving])
            # Bounded and rotated like every journal writer (flip_journal.py). The leading newline also ends a
            # hint a failed writer left incomplete.
            if announced:
                flip_journal.append(events, '+FLIPSMS: received', separate=True)
            self.db.execute('DELETE FROM message_notification_outbox')
        if arrived_mms is not None:
            arrived_mms.extend(retrieving)          # after the commit: only a drained batch is handed on
        return announced

    def resume_pending(self, automatic=True):
        """The automatic retrievals an earlier boot handed on and never finished (a power cut, a reboot, a
        crash), as stock's TransactionService resumes its pending ones. Returns (to retrieve again now, to announce
        without retrieving): one already retrieved, gone or given up (MMS_ATTEMPTS, or automatic retrieval turned off
        since) leaves the list; one given up is announced, with Download. This boot's own are never touched."""
        boot, again, announce = current_boot(), [], []
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            has_mms = self.db.execute("SELECT 1 FROM sqlite_master WHERE name='mms'").fetchone()
            for message, attempts in self.db.execute(
                    "SELECT message, attempts FROM mms_auto_pending WHERE boot<>? ORDER BY rowid", (boot,)).fetchall():
                row = self.db.execute("SELECT 1 FROM messages WHERE id=? AND kind='mms'", (message,)).fetchone()
                state = has_mms and self.db.execute("SELECT state FROM mms WHERE message=?", (message,)).fetchone()
                if not row or (state and state[0] in ("retrieved", "acknowledged", "expired", "retrieve-error")):
                    self.db.execute("DELETE FROM mms_auto_pending WHERE message=?", (message,))
                elif attempts >= MMS_ATTEMPTS or not automatic:
                    self.db.execute("DELETE FROM mms_auto_pending WHERE message=?", (message,))
                    announce.append(message)
                else:
                    self.db.execute("UPDATE mms_auto_pending SET boot=?, attempts=attempts+1 WHERE message=?",
                                    (boot, message))
                    again.append(message)
        return again, announce

    def events_path(self):
        """The events journal of this store's notices: FLIP_SMS_EVENTS, else the real phone's for the real store
        only (a private store never writes it)."""
        events = os.environ.get('FLIP_SMS_EVENTS')
        if not events and self.root.resolve() == Path('/var/lib/flip'):
            events = '/run/flip-modem.events'
        return events

    def list(self, limit=200):
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM messages WHERE kind NOT IN ('service','wap') ORDER BY created DESC,id DESC LIMIT ?", (limit,))]

    def mark_read(self, identifier):
        with self.db:
            self.db.execute("UPDATE messages SET status='Read' WHERE id=? AND status='Unread'", (identifier,))
            if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='message_read_state'").fetchone():
                self.db.execute("UPDATE message_read_state SET seen=1 WHERE message=?", (identifier,))

    def get(self, identifier):
        row = self.db.execute("SELECT * FROM messages WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise ValueError("Message no longer exists")
        return dict(row)

    @contextlib.contextmanager
    def mms_operation(self, wait=None):
        """Serialize with the entire MMS bearer/download/store transaction. wait: seconds at most, then Busy (an MMS
        transfer can hold the lock for minutes; a person waiting on a key must not)."""
        with open(self.root / "mms-operation.lock", "a") as lock:
            person.own(lock.fileno())
            deadline = None if wait is None else time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | (0 if deadline is None else fcntl.LOCK_NB))
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise Busy() from None
                    time.sleep(0.1)
            yield

    def delete(self, identifier):
        if not re.fullmatch(r"[a-f0-9]{32,64}", identifier):
            raise ValueError("Invalid message identifier")
        self.delete_snapshot(lambda db: (None, [identifier]), wait=None)

    def delete_snapshot(self, select, wait=10, refresh=None):
        """Delete, in one transaction, the messages select(db) names; select runs inside that transaction (it may
        change other rows there too) and returns (result, identifiers). The messages' attachment directories are
        recorded for removal in the same transaction and removed after the commit: a removal that fails stays
        recorded and is retried (sweep), so a committed delete is never reported as a failure. refresh() runs once the
        MMS lock is held, before the transaction (it may write: the conversation index)."""
        with self.mms_operation(wait):
            if refresh:
                refresh()
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                result, identifiers = select(self.db)
                for identifier in identifiers:
                    self._delete_rows(identifier)
                self.db.executemany("INSERT OR IGNORE INTO message_file_cleanup VALUES(?)", [(i,) for i in identifiers])
            self._remove_recorded_files()
        return result

    def sweep(self):
        """Retry attachment removals left by an earlier delete; skipped while an MMS transfer runs."""
        try:
            if not self.db.execute("SELECT 1 FROM message_file_cleanup LIMIT 1").fetchone():
                return
            with self.mms_operation(wait=0):
                self._remove_recorded_files()
        except Busy:
            pass

    def _remove_recorded_files(self):
        """Never raises: whatever cannot be removed now stays recorded."""
        import shutil
        try:
            pending = [row[0] for row in self.db.execute("SELECT message FROM message_file_cleanup").fetchall()]
            if pending:
                self.db.barrier()           # the deletes that recorded them are on flash before any file goes
        except sqlite3.Error:
            return
        for identifier in pending:
            directory = self.root / "mms" / identifier
            try:
                if directory.is_symlink():
                    directory.unlink()
                elif directory.exists():
                    shutil.rmtree(directory)
                if (self.root / "mms").is_dir():                # the removal is durable before its record goes
                    descriptor = os.open(self.root / "mms", os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
                with self.db:
                    self.db.execute("DELETE FROM message_file_cleanup WHERE message=?", (identifier,))
            except (OSError, sqlite3.Error):
                continue

    @staticmethod
    def _within(hexadecimal, horizon):
        """Whether a raw PDU's service-centre timestamp is at HORIZON or later (a redelivery could still match it)."""
        try:
            stamp = sms_pdu.decode_pdu(hexadecimal).get("timestamp")
        except ValueError:
            return False
        return stamp is not None and stamp >= horizon

    def _delete_rows(self, identifier):
        # A raw row whose spool file's removal is not confirmed yet keeps only its id, name, witness and mark (ingest);
        # one whose service-centre timestamp is still inside the duplicate window keeps only its duplicate key (stock
        # keeps the raw row for that hour), until an ingest after its window purges it.
        horizon = time.time() - self.DUPLICATE_WINDOW
        keyed = [row[0] for row in self.db.execute("""SELECT id, hex FROM raw_pdus WHERE message=? AND hex IS NOT NULL
            AND duplicate_key IS NOT NULL""", (identifier,)).fetchall() if self._within(row[1], horizon)]
        self.db.executemany("UPDATE raw_pdus SET hex=NULL, message=NULL, kind='removed' WHERE id=?",
                            [(raw,) for raw in keyed])
        self.db.execute("""UPDATE raw_pdus SET hex=NULL, message=NULL, kind='removed' WHERE message=?
            AND removal_pending=1""", (identifier,))
        for table in ("mms_parts", "mms_part_roles", "mms", "message_conversations", "message_read_state", "message_notification_outbox", "message_notification_dismissed"):
            if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                self.db.execute(f"DELETE FROM {table} WHERE message=?", (identifier,))
        for table, column in (("raw_pdus", "message"), ("parts", "message"), ("outbound", "message"), ("messages", "id")):
            self.db.execute(f"DELETE FROM {table} WHERE {column}=?", (identifier,))
