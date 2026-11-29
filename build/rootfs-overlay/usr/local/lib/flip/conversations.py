"""Indexed SMS/MMS conversations; message content remains in its original tables."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from message_store import DRAFT_SCHEMA
from phone_numbers import address_key, region, regions_path


def own_addresses(root):
    values = [os.environ.get("FLIP_LINE1", "")]
    for path in (Path("/etc/flip/line1"), root / "line1"):
        try:
            values.append(path.read_text().strip())
        except OSError:
            pass
    return {address_key(v) for v in values if v}


def sync_inputs(store):
    """What the index depends on besides the messages, raw: each source of the own numbers and of the region, present
    ("+" and its bytes) or absent ("-"), then the own addresses the store keeps, joined by RS (0x1E). sync records it;
    flip-message-read reads only while it is the same (and hands over to this program when it is not)."""
    def part(value):
        return b"-" if value is None else b"+" + value

    def file(path):
        try:
            return Path(path).read_bytes()
        except OSError:
            return None
    parts = [b"v1", part(os.environb.get(b"FLIP_LINE1")), part(file("/etc/flip/line1")), part(file(store.root / "line1")),
             part(os.environb.get(b"FLIP_REGION")),
             part(file(os.environ.get("FLIP_CARRIER_JSON") or "/etc/flip/carrier.json")), part(file(regions_path()))]
    parts += [part(r[0].encode()) for r in store.db.execute("SELECT address FROM message_own_addresses ORDER BY address")]
    return b"\x1e".join(parts)


# The index: derived from the messages, never their only copy.
INDEX_TABLES = {
    "message_conversations": """(message TEXT PRIMARY KEY, thread TEXT NOT NULL, participants TEXT NOT NULL,
        source_peer TEXT, source_updated REAL, own_key TEXT, source_region TEXT)""",
    "message_read_state": "(message TEXT PRIMARY KEY, seen INTEGER)",
    "message_own_addresses": "(address TEXT PRIMARY KEY)",
    "message_sync_inputs": "(inputs BLOB NOT NULL)",
}


def disk_full(error):
    """SQLite could not write for lack of space (SQLITE_FULL), as on a phone whose storage is exhausted."""
    return getattr(error, "sqlite_errorcode", None) == 13 or "database or disk is full" in str(error)


def shadow_index(db):
    """The index as it is, copied into memory: TEMP tables of the same names, which SQLite reads before the stored
    ones. The listing then works from an index brought up to date in memory while nothing can be written (storage
    exhausted: otherwise the list would say "Messages unavailable" until space came back). Nothing is lost: the
    stored index is brought up to date by the next sync that can write."""
    db.execute("PRAGMA temp_store=MEMORY")
    for name, columns in INDEX_TABLES.items():
        db.execute(f"CREATE TEMP TABLE IF NOT EXISTS {name} {columns}")
        if db.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name=?", (name,)).fetchone():
            db.execute(f"INSERT OR IGNORE INTO temp.{name} SELECT * FROM main.{name}")
    db.execute("CREATE INDEX IF NOT EXISTS temp.conversation_messages ON message_conversations(thread,message)")


def sync(store):
    """Bring the index up to date with the messages; with no space to write it, in memory (shadow_index)."""
    try:
        update_index(store)
    except sqlite3.OperationalError as error:
        if not disk_full(error) or store.db.execute(
                "SELECT 1 FROM temp.sqlite_master WHERE name='message_conversations'").fetchone():
            raise
        shadow_index(store.db)
        update_index(store)


def update_index(store):
    db = store.db
    db.executescript("".join(f"CREATE TABLE IF NOT EXISTS {name} {columns};" for name, columns in INDEX_TABLES.items())
                     + "CREATE INDEX IF NOT EXISTS conversation_messages ON message_conversations(thread,message);")
    own = own_addresses(store.root)
    country = region()
    with db:
        db.executemany("INSERT OR IGNORE INTO message_own_addresses VALUES(?)", [(v,) for v in own])
    own.update(r[0] for r in db.execute("SELECT address FROM message_own_addresses"))
    inputs = sync_inputs(store)                          # before they are used: a change meanwhile shows next time
    # the rule's version joins the own numbers: a changed rule re-threads every message once (as when the
    # rule that a single recipient of an incoming MMS is this phone came in)
    own_key = json.dumps(sorted(own)) + ";single-to"
    has_mms = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mms'").fetchone()
    mms_join = "LEFT JOIN mms m ON m.message=a.id" if has_mms else ""
    fields = "m.recipients,m.sender,coalesce(m.updated,0) AS updated" if has_mms else "NULL AS recipients,NULL AS sender,0 AS updated"
    query = f"""SELECT a.id,a.direction,a.peer,c.source_region,{fields} FROM messages a
        {mms_join} LEFT JOIN message_conversations c ON c.message=a.id
        WHERE a.kind NOT IN ('service','wap') AND (c.message IS NULL OR
        c.source_peer!=a.peer OR c.source_updated!=updated OR c.own_key!=? OR
        (coalesce(c.source_region,'')='' AND ?!=''))"""
    with db:
        for row in db.execute(query, (own_key, country)).fetchall():
            peers = row["peer"].split(",")
            recipients = []
            if row["recipients"]:
                try:
                    recipients = [r for r in json.loads(row["recipients"]) if isinstance(r, str)]
                except (ValueError, TypeError):
                    pass
            peers += recipients
            # AOSP PduPersister.loadRecipients: an incoming MMS whose To (and Cc) hold one address was sent to that
            # address alone, this phone's own, whether or not the phone knows its number (US prepaid SIMs often
            # carry none): never a group "the sender and this phone"
            mine = set()
            if row["direction"] == "incoming" and len(recipients) == 1:
                mine = {address_key(recipients[0].split("/TYPE=", 1)[0].strip(), row["source_region"] or country)}
            if row["sender"]:
                peers.append(row["sender"])
            members = {}
            for peer in peers:
                if not isinstance(peer, str):
                    continue
                peer = peer.split("/TYPE=", 1)[0].strip()
                key = address_key(peer, row["source_region"] or country)
                if key:
                    members.setdefault(key, peer)
            others = {k: v for k, v in members.items() if k not in own and k not in mine}
            if others:
                members = others
            # Unknown MMS senders must not share a thread simply because the
            # carrier's WAP transport address or an empty From was identical.
            if not members or set(members) <= {"unknown sender"}:
                members = {"unknown:" + row["id"]: "Unknown sender"}
            keys = sorted(members)
            thread = thread_id(keys)
            participants = json.dumps([members[k] for k in keys], ensure_ascii=False)
            db.execute("INSERT OR REPLACE INTO message_conversations VALUES(?,?,?,?,?,?,?)",
                       (row["id"], thread, participants, row["peer"], row["updated"], own_key,
                        row["source_region"] or country))
        db.execute("""INSERT OR IGNORE INTO message_read_state
            SELECT id, direction!='incoming' OR status='Read' FROM messages""")
        db.execute("DELETE FROM message_conversations WHERE message NOT IN (SELECT id FROM messages)")
        recorded = db.execute("SELECT inputs FROM message_sync_inputs").fetchone()
        if not recorded or recorded[0] != inputs:
            db.execute("DELETE FROM message_sync_inputs")
            db.execute("INSERT INTO message_sync_inputs VALUES(?)", (inputs,))


def threads(store, limit=50, offset=0):
    sync(store)
    return [dict(r) for r in store.db.execute("""
        WITH ranked AS (
            SELECT a.id,a.created,c.thread,c.participants,
                row_number() OVER (PARTITION BY c.thread ORDER BY a.created DESC,a.id DESC) AS rank,
                first_value(a.id) OVER (PARTITION BY c.thread ORDER BY a.rowid DESC) AS arrived,
                count(*) OVER (PARTITION BY c.thread) AS count,
                sum(coalesce(r.seen,0)=0) OVER (PARTITION BY c.thread) AS unread
            FROM messages a JOIN message_conversations c ON c.message=a.id
            LEFT JOIN message_read_state r ON r.message=a.id
            WHERE a.kind NOT IN ('service','wap'))
        SELECT a.id,a.direction,a.peer,a.created,substr(a.body,1,120) AS body,a.status,a.kind,
            n.thread,n.participants,n.count,n.unread,n.arrived FROM ranked n JOIN messages a ON a.id=n.id
        WHERE rank=1 ORDER BY a.created DESC,a.id DESC LIMIT ? OFFSET ?
        """, (max(1, min(int(limit), 100)), max(0, int(offset))))]


def messages(store, thread, limit=50, before=None, preview=False):
    sync(store)
    args = [thread]
    condition = ""
    if before:
        row = store.db.execute("SELECT created,id FROM messages WHERE id=?", (before,)).fetchone()
        if not row:
            raise ValueError("Message no longer exists")
        condition = "AND (a.created,a.id)<(?,?)"
        args += [row["created"], row["id"]]
    args.append(max(1, min(int(limit), 100)))
    columns = "a.id,a.direction,a.peer,a.created,substr(a.body,1,240) AS body,a.status,a.kind" if preview else "a.*"
    result = store.db.execute(f"""SELECT {columns} FROM messages a
        JOIN message_conversations c ON c.message=a.id WHERE c.thread=? {condition}
        ORDER BY a.created DESC,a.id DESC LIMIT ?""", args).fetchall()
    return [dict(r) for r in reversed(result)]


def mark_read(store, thread):
    sync(store)
    with store.db:
        store.db.execute("UPDATE message_read_state SET seen=1 WHERE message IN "
                         "(SELECT message FROM message_conversations WHERE thread=?)", (thread,))
        store.db.execute("""UPDATE messages SET status='Read' WHERE status='Unread'
            AND id IN (SELECT message FROM message_conversations WHERE thread=?)""", (thread,))


def mark_all_read(store):
    """Stock's "Mark all messages as read": every conversation, in one transaction."""
    sync(store)
    with store.db:
        store.db.execute("UPDATE message_read_state SET seen=1 WHERE seen=0")
        store.db.execute("UPDATE messages SET status='Read' WHERE status='Unread'")


def unsent(store):
    """Conversations with nothing but unsent work: a draft or an editing session ("THREAD~id") whose thread has no
    message left (its messages were deleted while the draft was kept). Each: thread, recipient, body, updated; the
    newest piece of work per thread. They are the route back to that work from the Messages list."""
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='message_drafts'").fetchone():
        return []
    rows = store.db.execute("""SELECT substr(d.key,1,64) AS thread,d.recipient,d.body,d.updated FROM message_drafts d
        WHERE length(d.key) >= 64 AND substr(d.key,1,64) NOT GLOB '*[^0-9a-f]*' AND (length(d.key)=64 OR substr(d.key,65,1)='~')
        AND NOT EXISTS (SELECT 1 FROM message_conversations c WHERE c.thread=substr(d.key,1,64))
        ORDER BY d.updated DESC""").fetchall()
    seen, found = set(), []
    for row in rows:
        if row["thread"] not in seen:
            seen.add(row["thread"]); found.append(dict(row))
    return found


def drafted(store):
    """Threads with unsent work: a draft or an editing session ("THREAD~id") holding text or attachments (the
    recipient alone is not work: every conversation's composer has it). The Messages list marks them as stock
    ConversationListItem does (", Draft")."""
    if not store.db.execute("SELECT 1 FROM sqlite_master WHERE name='message_drafts'").fetchone():
        return set()
    return {row[0] for row in store.db.execute("""SELECT DISTINCT substr(key,1,64) FROM message_drafts
        WHERE length(key) >= 64 AND substr(key,1,64) NOT GLOB '*[^0-9a-f]*' AND (length(key)=64 OR substr(key,65,1)='~')
        AND (coalesce(body,'') <> '' OR coalesce(paths,'[]') NOT IN ('', '[]'))""")}


def delete_thread(store, thread, arrived, boot, revision):
    """Delete a conversation as the person saw it, in one transaction:
    - its messages that had arrived up to `arrived` (the last arrival the list showed, arrival order, like
      dismiss_notifications; "-": the list showed none, only unsent work). Later arrivals are kept, also one with an
      older network time;
    - its unsent work, the draft and every editing session ("THREAD~id"), each unless it was written after the
      question was shown (head newer than `revision`, the interface's clock when it asked, this boot): that is kept.
      What goes leaves its head as a tombstone at `revision`, so a write decided before the question cannot bring it
      back later.
    Membership is re-read after the MMS lock is held (a retrieval can turn a message into a group's) and checked again
    inside the transaction: a message whose conversation changed since it was indexed makes the answer CHANGED.
    Returns (word, work kept): DELETED (nothing of the thread left), NEWER (later arrivals kept), CHANGED (`arrived`
    is gone or in another conversation now, or membership moved: nothing changed). Raises Busy when an MMS transfer
    holds the store."""
    kept = []

    def select(db):
        rows = db.execute("""SELECT a.id,a.rowid FROM messages a JOIN message_conversations c ON c.message=a.id
            WHERE c.thread=? AND a.kind NOT IN ('service','wap')""", (thread,)).fetchall()
        if arrived == "-":
            if rows:
                return "CHANGED", []
            snapshot = None
        else:
            snapshot = db.execute("""SELECT c.thread,a.rowid FROM messages a JOIN message_conversations c ON c.message=a.id
                WHERE a.id=?""", (arrived,)).fetchone()
            if (snapshot is None and rows) or (snapshot is not None and snapshot[0] != thread):
                return "CHANGED", []
        chosen = [row[0] for row in rows if snapshot and row[1] <= snapshot[1]]
        if chosen and stale(db, chosen):
            return "CHANGED", []
        for statement in DRAFT_SCHEMA.split(";"):
            if statement.strip():
                db.execute(statement)
        # A queued first save can name a session whose row does not exist yet.
        db.execute("""INSERT INTO message_draft_deletions VALUES(?,?,?)
            ON CONFLICT(key) DO UPDATE SET boot=excluded.boot,revision=excluded.revision
            WHERE boot!=excluded.boot OR revision<excluded.revision""", (thread, boot, revision))
        work = [r[0] for r in db.execute("SELECT key FROM message_drafts WHERE key=? OR substr(key,1,65)=?", (thread, thread + "~"))]
        for key in set(work) | {thread}:
            head = db.execute("SELECT boot,revision FROM message_draft_heads WHERE key=?", (key,)).fetchone()
            if head and head[0] == boot and head[1] > revision:
                kept.append(key in work)
            else:
                db.execute("DELETE FROM message_drafts WHERE key=?", (key,))
                db.execute("INSERT OR REPLACE INTO message_draft_heads VALUES(?,?,?,1)", (key, boot, revision))
        return ("NEWER" if len(chosen) < len(rows) else "DELETED"), chosen
    return store.delete_snapshot(select, refresh=lambda: sync(store)), any(kept)


def stale(db, identifiers):
    """Any of these messages indexed under a peer or MMS update that has changed since (sync would move it)."""
    has_mms = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mms'").fetchone()
    updated = "coalesce((SELECT m.updated FROM mms m WHERE m.message=a.id),0)" if has_mms else "0"
    marks = ",".join("?" * len(identifiers))
    return db.execute(f"""SELECT 1 FROM messages a JOIN message_conversations c ON c.message=a.id
        WHERE a.id IN ({marks}) AND (c.source_peer!=a.peer OR c.source_updated!={updated}) LIMIT 1""", identifiers).fetchone() is not None


def thread_id(keys):
    """A conversation's id: from its participants' sorted address keys (the same for every message they share)."""
    return hashlib.sha256(json.dumps(sorted(keys), separators=(",", ":")).encode()).hexdigest()


def thread_for(address):
    """The id of the conversation with ADDRESS alone, whether or not a message exists yet (a draft can be kept under
    it before the first one is sent); None for an address that has no key."""
    key = address_key(address, region())
    return thread_id([key]) if key else None


def notification_sync(store):
    """Dismissal is durable and independent of reading a conversation."""
    sync(store)
    try:
        with store.db:
            store.db.execute('CREATE TABLE IF NOT EXISTS message_notification_dismissed (message TEXT PRIMARY KEY)')
            store.db.execute('DELETE FROM message_notification_dismissed WHERE message NOT IN (SELECT id FROM messages)')
    except sqlite3.OperationalError as error:          # no space to write: the tidy-up waits; the list is read as is
        if not disk_full(error):
            raise
        if not store.db.execute("SELECT 1 FROM main.sqlite_master WHERE name='message_notification_dismissed'").fetchone():
            store.db.execute('CREATE TEMP TABLE IF NOT EXISTS message_notification_dismissed (message TEXT PRIMARY KEY)')


def notifications(store, limit=50, offset=0):
    notification_sync(store)
    # rowid is arrival order. Network time can move backwards while receiving;
    # an outgoing reply must never replace the unread sender/body in an alert.
    return [dict(row) for row in store.db.execute('''
        WITH eligible AS (
            SELECT a.rowid AS arrival,a.id,c.thread,c.participants,
                row_number() OVER (PARTITION BY c.thread ORDER BY a.rowid DESC) AS rank,
                count(*) OVER (PARTITION BY c.thread) AS unread
            FROM messages a JOIN message_conversations c ON c.message=a.id
            JOIN message_read_state r ON r.message=a.id
            LEFT JOIN message_notification_dismissed d ON d.message=a.id
            WHERE a.direction='incoming' AND a.kind NOT IN ('service','wap') AND r.seen=0 AND d.message IS NULL)
        SELECT a.id,a.peer,a.created,substr(a.body,1,120) AS body,a.kind,
               e.thread,e.participants,e.unread,
               COALESCE((SELECT max(p.received) FROM raw_pdus p WHERE p.message=a.id),a.created) AS received
        FROM eligible e JOIN messages a ON a.id=e.id
        WHERE e.rank=1 ORDER BY e.arrival DESC LIMIT ? OFFSET ?
        ''', (max(1, min(int(limit), 100)), max(0, int(offset))))]


def dismiss_notifications(store, message=None):
    notification_sync(store)
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        condition, arguments = '', []
        if message is not None:
            row = store.db.execute('''SELECT c.thread,a.rowid FROM messages a
                JOIN message_conversations c ON c.message=a.id WHERE a.id=?''', (message,)).fetchone()
            if row is None:
                raise ValueError('Message no longer exists')
            # Only the messages covered by this snapshot. A newer arrival,
            # including one with an earlier wall clock, stays visible.
            condition, arguments = ' AND c.thread=? AND a.rowid<=?', [row[0], row[1]]
        store.db.execute('''INSERT OR IGNORE INTO message_notification_dismissed
            SELECT a.id FROM messages a JOIN message_conversations c ON c.message=a.id
            JOIN message_read_state r ON r.message=a.id
            WHERE a.direction='incoming' AND a.kind NOT IN ('service','wap') AND r.seen=0'''
                         + condition, arguments)
