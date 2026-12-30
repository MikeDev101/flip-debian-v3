"""Durable call history from the native adapter's normalized call events."""
from contextlib import contextmanager
import hashlib
import fcntl
import os
from pathlib import Path
import re
import sqlite3
import time

import json

import flip_journal
import person
import sqlite_durable

CALL = re.compile(r'^\+FLIPCALL: ([0-5]),([01]),([0-9]+),"([^"\r\n]*)"(?:,"[^"\r\n]*")?$')     # the network's name for the caller, if any
# A call's identity, as the radio adapter gives it (rild-callctl.h): 16 hex digits drawn when the adapter starts,
# '.', the call's sequence number in that run. It comes as "+FLIPCALLID: <index>,<identity>" right before every
# +FLIPCALL line of that call, so it travels with the records through the journal's rotation. This store's call id
# is made of it; the interface passes it to flip-call; the adapter acts only on the call that has it.
INSTANCE = re.compile(r'[0-9a-f]{16}\.[0-9]{1,9}')
CALLID = re.compile(r'^\+FLIPCALLID: ([0-9]{1,2}),([0-9a-f]{16}\.[0-9]{1,9})$')
# The adapter says an emergency call before its records (flip-rild publish_calls): stock leaves it out of the call log
# unless the carrier allows it (CallLogManager.logCall, carrier config allow_emergency_numbers_in_call_log_bool,
# default false; true for a few carriers). An unreadable carrier config is the default.
EMERGENCY = re.compile(r'^\+FLIPCALLECC: ([0-9]{1,2})$')
CARRIER_CONFIG = '/run/flip/carrier-config.json'


def emergency_calls_logged(path=CARRIER_CONFIG):
    try:
        return json.loads(Path(path).read_text()).get('allow_emergency_numbers_in_call_log_bool') is True
    except (OSError, ValueError, AttributeError):
        return False
# Call audio's transition lock: flip-call-event applies the latest call list under it; flip-call holds it only
# across an answer's speech route and request.
AUDIO_LOCK = '/run/lock/flip-call-audio.lock'
# A local decline counts only once flip-call has the radio's reply. flip-call's own modem timeout is 90 s, so
# a reply still missing after this long never came: the call is missed (a dead flip-call is caught sooner).
DECLINE_LIMIT = 120


def process_start(pid):
    """The kernel's start time of PID (field 22 of /proc/PID/stat), or None when it is gone."""
    try:
        return Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()[19]
    except (OSError, IndexError):
        return None


class CallStore:
    def __init__(self, root='/var/lib/flip', boot=None, wait=15):
        self.root = Path(root); self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.path = self.root/'calls.sqlite'; self.wait = wait
        self.db = sqlite_durable.connect(self.path, timeout=wait); self.db.row_factory = sqlite3.Row
        with sqlite_durable.closed_on_failure(self.db):   # a failed open leaves nothing open
            os.chmod(self.path, 0o600); person.own(self.path)            # every commit durable or CommitUncertain
            self.db.executescript('''
                CREATE TABLE IF NOT EXISTS calls (
                    id TEXT PRIMARY KEY, boot TEXT, channel INTEGER, direction TEXT,
                    peer TEXT, started REAL, connected REAL, ended REAL,
                    status TEXT, unread INTEGER DEFAULT 0);
                CREATE INDEX IF NOT EXISTS call_date ON calls(started DESC);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
                -- A hang-up flip-call issued for a still-ringing incoming call: pending until the radio replies,
                -- then confirmed (the call is Declined) or failed (it stays Missed). pid/start/at bound the wait.
                CREATE TABLE IF NOT EXISTS declines (
                    id TEXT PRIMARY KEY, boot TEXT, state TEXT, pid INTEGER, start TEXT, at REAL);
            ''')
            self.boot = boot or Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        self.clock = lambda: time.clock_gettime(time.CLOCK_BOOTTIME)   # immune to network time changes
        self.emergency = set()
        self.emergency_logged = emergency_calls_logged()

    def close(self):
        self.db.close()

    def call_id(self, instance):
        """This store's id of the call the adapter identifies as INSTANCE."""
        return hashlib.sha256(f'{self.boot}:{instance}'.encode()).hexdigest()[:32]

    def decline(self, identifier):
        """The state of a local decline of this call: None, 'pending', 'confirmed' or 'failed', or 'blocked' (block). A pending one
        whose flip-call is gone (other boot, process ended) or overdue is failed: no confirmed reply, no decline."""
        row = self.db.execute('SELECT * FROM declines WHERE id=?', (identifier,)).fetchone()
        if row and row['state'] == 'pending' and (row['boot'] != self.boot or process_start(row['pid']) != row['start']
                                                  or not 0 <= self.clock() - row['at'] <= DECLINE_LIMIT):
            self.db.execute("UPDATE declines SET state='failed' WHERE id=?", (identifier,))
            return 'failed'
        return row and row['state']

    def outcome(self, row):
        """Status of an incoming call that ended without connecting: stock logs a confirmed local decline as
        REJECTED ("Declined call") apart from MISSED; one still waiting for the radio's reply is Declining."""
        state = self.decline(row['id'])
        return {'confirmed': 'Declined', 'pending': 'Declining', 'blocked': 'Blocked'}.get(state, 'Missed')

    def finish(self, when, interrupted=False, only=None):
        rows = self.db.execute('SELECT * FROM calls WHERE ended IS NULL' + (' AND id=?' if only else ''),
                               (only,) if only else ()).fetchall()
        for row in rows:
            unanswered = row['direction'] == 'incoming' and row['connected'] is None
            status = self.outcome(row) if unanswered else 'Interrupted' if interrupted else \
                     'Received' if row['direction'] == 'incoming' else \
                     'Outgoing' if row['connected'] is not None else 'Not answered'
            self.db.execute('UPDATE calls SET ended=?,status=?,unread=? WHERE id=?',
                            (max(row['started'], when), status, int(status == 'Missed'), row['id']))

    def settle(self):
        """Give every ended call whose decline is now decided its final status, and forget decided declines."""
        for row in self.db.execute("""SELECT c.* FROM calls c JOIN declines d ON d.id=c.id
                                      WHERE c.status='Declining'""").fetchall():
            status = self.outcome(row)
            if status != 'Declining':
                self.db.execute('UPDATE calls SET status=?,unread=? WHERE id=?', (status, int(status == 'Missed'), row['id']))
        self.db.execute("""DELETE FROM declines WHERE state!='pending' AND id IN
                           (SELECT id FROM calls WHERE ended IS NOT NULL AND status!='Declining')""")

    @contextmanager
    def locked(self, wait=None):
        # The audio hook and GUI may ingest concurrently. Serialize the cursor
        # and its call-state transaction across every consumer. A hang-up never
        # waits on the call log for long: wait bounds it (TimeoutError).
        with open(self.root/'.calls.lock', 'a') as lock:
            os.chmod(lock.name, 0o600); person.own(lock.name)
            deadline = None if wait is None else time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | (0 if deadline is None else fcntl.LOCK_NB)); break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Call history busy')
                    time.sleep(0.01)
            yield

    def sync(self, path='/run/flip-modem.events'):
        with self.locked():
            self._sync(path)
            with self.db:
                self.settle()

    def decline_begin(self, instance, path='/run/flip-modem.events', wait=2):
        """Before flip-call hangs up: note a local decline of the call INSTANCE (the adapter's identity) if that
        very call is still ringing. Returns its id, or None for a call that is not (ended, answered, outgoing,
        another boot, or one this log never saw, e.g. whose records left the journal unread), which is then never
        declined."""
        match = INSTANCE.fullmatch(instance)
        if not match:
            raise ValueError('Invalid call')
        identifier = self.call_id(instance)
        with self.locked(wait):
            self._sync(path)
            with self.db:
                self.settle()
                row = self.db.execute('SELECT * FROM calls WHERE id=?', (identifier,)).fetchone()
                if not row or row['boot'] != self.boot or row['direction'] != 'incoming' or \
                   row['connected'] is not None or row['ended'] is not None or self.decline(identifier) in ('pending', 'confirmed'):
                    return None
                self.db.execute("INSERT OR REPLACE INTO declines VALUES(?,?,'pending',?,?,?)",
                                (identifier, self.boot, os.getpid(), process_start(os.getpid()), self.clock()))
        return identifier

    def decline_end(self, identifier, confirmed, path='/run/flip-modem.events', wait=2):
        """After the radio's reply to that hang-up: OK confirms the decline, anything else fails it."""
        with self.locked(wait):
            self._sync(path)
            with self.db:
                self.db.execute("UPDATE declines SET state=? WHERE id=? AND state='pending' AND pid=? AND start=?",
                                ('confirmed' if confirmed else 'failed', identifier, os.getpid(), process_start(os.getpid())))
                self.settle()

    def block(self, instance, path='/run/flip-modem.events', wait=2):
        """Before flip-call ends the call INSTANCE of a caller the person blocks: it is Blocked, not Missed, once it has
        ended unanswered, or at once when it has already (the caller gave up first)."""
        identifier = self.call_id(instance)
        with self.locked(wait):
            self._sync(path)
            with self.db:
                self.settle()
                if not self.db.execute("""UPDATE calls SET status='Blocked',unread=0 WHERE id=? AND status='Missed'
                                          AND ended IS NOT NULL""", (identifier,)).rowcount:
                    self.db.execute("INSERT OR IGNORE INTO declines VALUES(?,?,'blocked',0,'',?)",
                                    (identifier, self.boot, self.clock()))

    def _sync(self, path):
        path = Path(path)
        try:
            file = path.open('rb')
        except FileNotFoundError:
            return
        with file, self.db:
            info = os.fstat(file.fileno())
            source = f'{self.boot}:{info.st_dev}:{info.st_ino}'
            old = dict(self.db.execute('SELECT key,value FROM meta'))
            offset = int(old.get('offset', 0))
            # "+FLIPCALLID" records read but whose +FLIPCALL line was not written yet (a read between the two)
            try:
                self.identities = {int(k): v for k, v in json.loads(old.get('identities', '{}')).items()
                                   if INSTANCE.fullmatch(v)}
            except (ValueError, AttributeError):
                self.identities = {}; self.emergency = set()
            if old.get('source') != source:
                # A rotated journal (flip_journal.py) is final at "<path>.1": its unread records come first and the
                # calls they leave open stay open. Only a journal that is gone (a restart, or two rotations
                # between reads) interrupts them.
                if not self._retired(path, old.get('source'), offset):
                    self.finish(time.time(), interrupted=True); self.identities = {}; self.emergency = set()
                offset = 0
            elif offset > info.st_size:
                self.finish(time.time(), interrupted=True); offset = 0
            offset = self._ingest(file, offset, source)
            self.db.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)',
                                [('source',source),('offset',str(offset)),('identities',json.dumps(self.identities))])

    def _retired(self, path, source, offset):
        try:
            file = open(flip_journal.retired(path), 'rb')
        except FileNotFoundError:
            return False
        with file:
            info = os.fstat(file.fileno())
            if source != f'{self.boot}:{info.st_dev}:{info.st_ino}' or offset > info.st_size:
                return False
            self._ingest(file, offset, source)
            return True

    def _ingest(self, file, offset, source):
        file.seek(offset)
        while True:
            start = file.tell(); raw = file.readline(4096)
            if not raw or not raw.endswith(b'\n'):
                break
            line = raw.decode('utf8', 'replace').rstrip('\r\n')
            stamp, _, event = line.partition(' ')
            try:
                when = float(stamp)
            except ValueError:
                offset = file.tell(); continue
            if event == '+FLIPCALL: idle' or event == '+FLIPRADIO: stock backend ready':
                self.finish(when, interrupted=event.startswith('+FLIPRADIO')); self.identities = {}; self.emergency = set()
            elif match := CALLID.fullmatch(event):
                self.identities[int(match[1])] = match[2]
            elif match := EMERGENCY.fullmatch(event):
                self.emergency.add(int(match[1]))
            elif match := CALL.fullmatch(event):
                state, direction, channel = map(int, match.group(1, 2, 3)); peer = match[4]
                current = self.db.execute('SELECT * FROM calls WHERE ended IS NULL AND channel=? AND boot=?',
                                          (channel, self.boot)).fetchone()
                instance = self.identities.pop(channel, None)          # the identity line just before this one
                emergency = channel in self.emergency; self.emergency.discard(channel)
                if emergency and not current and not self.emergency_logged:
                    offset = file.tell(); continue                    # never written, not even for a moment
                named = instance and self.call_id(instance)
                if current and named and current['id'] != named:
                    # Another call on this index: the adapter says the one before it has ended.
                    self.finish(when, only=current['id']); current = None
                elif current and not named and peer and current['peer'] and current['peer'] != peer:
                    # A recycled call index is a new session, even when a
                    # reset swallowed the preceding idle indication.
                    self.finish(when, interrupted=True); current = None
                if not current:
                    # Without its identity line (an older adapter, or records lost): an id of its own, from where
                    # it is; flip-call cannot name such a call, so it is never declined.
                    identifier = named or hashlib.sha256(f'{source}:{start}'.encode()).hexdigest()[:32]
                    self.db.execute('INSERT OR IGNORE INTO calls VALUES(?,?,?,?,?,?,?,?,?,0)',
                        (identifier, self.boot, channel, 'incoming' if direction else 'outgoing',
                         peer, when, when if state in (0, 1) else None, None, 'Incoming' if direction else 'Dialing'))
                else:
                    self.db.execute('UPDATE calls SET peer=?, connected=COALESCE(connected,?),status=? WHERE id=?',
                        (peer or current['peer'], when if state in (0, 1) else None,
                         'Connected' if state == 0 else 'On hold' if state == 1 else current['status'], current['id']))
            offset = file.tell()
        return offset

    def list(self, missed=False, limit=100, offset=0):
        where = "WHERE status='Missed'" if missed else ''
        return [dict(row) for row in self.db.execute(f'SELECT * FROM calls {where} ORDER BY started DESC,id DESC LIMIT ? OFFSET ?',
                                                    (max(1,min(500,int(limit))),max(0,int(offset))))]

    def delete(self, identifier=None, missed=False):
        """Delete one finished call (IDENTIFIER), or every finished call (only the missed ones with MISSED). A call
        still in progress is never deleted: its next record would only bring it back. Returns how many went. The
        journal is read by offset, so a deleted call's records are never ingested again."""
        where = 'ended IS NOT NULL' + (" AND status='Missed'" if missed else '') + (' AND id=?' if identifier else '')
        with self.db:
            return self.db.execute(f'DELETE FROM calls WHERE {where}', (identifier,) if identifier else ()).rowcount

    def delete_ids(self, identifiers):
        """The finished calls IDENTIFIERS deleted in one commit (a selection: one process and one flash barrier, not
        one per call: 20 calls took over 10 s that way). Returns how many went."""
        with self.db:
            return sum(self.db.execute('DELETE FROM calls WHERE ended IS NOT NULL AND id=?', (identifier,)).rowcount
                       for identifier in dict.fromkeys(identifiers))

    def missed_newest(self):
        """The unread missed calls: how many, and the newest one (raw start time and number)."""
        count = self.unread()
        row = self.db.execute("SELECT * FROM calls WHERE status='Missed' AND unread=1 ORDER BY started DESC,id DESC LIMIT 1").fetchone()
        return count, dict(row) if row else None

    def mark_seen(self):
        with self.db:
            self.db.execute("UPDATE calls SET unread=0 WHERE status='Missed'")

    def unread(self):
        return self.db.execute("SELECT COUNT(*) FROM calls WHERE status='Missed' AND unread=1").fetchone()[0]
