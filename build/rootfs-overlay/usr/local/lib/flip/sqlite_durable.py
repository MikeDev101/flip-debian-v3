"""SQLite connections whose acknowledged writes are durable, or say that they may not be.

Use connect(path, ...) instead of sqlite3.connect for a store on the phone's flash. The connection runs the rollback
journal (DELETE) with synchronous=EXTRA and cache_spill off, and every route that ends a write transaction (commit(),
`with conn:`, executescript(), and a write statement issued outside a transaction) goes through one commit:

  1. before COMMIT, while the transaction's journal exists: fsync the database's directory, so the journal's name is
     on flash before SQLite overwrites any database page (SQLite ignores a failed directory sync after creating the
     journal). A failure here rolls back: a plain sqlite3.OperationalError, nothing changed;
  2. COMMIT. BUSY/LOCKED with the transaction still open is a plain error (COMMIT did not run). Any other error at
     COMMIT is CommitUncertain (lang_transaction.html: the transaction may or may not have been rolled back) and
     POISONS the connection: from then on every use (execute, commit, executescript, barrier) raises CommitUncertain,
     until the caller closes it and opens the store again; opening reads the database first (SQLite rolls a hot
     journal back on that read), so only a new connection may be trusted, and only it may settle anything;
  3. after COMMIT: fsync the directory again (the journal's deletion is the commit point). A failure is
     CommitUncertain: COMMIT itself succeeded, so the change is in the database and readable, but a power cut could
     still roll it back. The connection stays usable, and a later successful barrier() settles exactly this case.

A transaction that changed no page has no journal and needs neither sync. barrier() (database file, then directory)
confirms what this connection, or an earlier one, committed with COMMIT returning OK; never on a poisoned connection.
A caller that acts on earlier commits (spool cleanup) calls it. Design, limits and tests:
tools/platform/sqlite-durability/README.md.
"""
import contextlib
import os
import re
import sqlite3
import sys

LEGACY = getattr(sqlite3, "LEGACY_TRANSACTION_CONTROL", -1)
BUSY = (5, 6)                                         # SQLITE_BUSY, SQLITE_LOCKED: COMMIT did not run
DML = ("INSERT", "UPDATE", "DELETE", "REPLACE")       # Python's legacy mode opens a transaction before these
READS = ("SELECT", "VALUES", "EXPLAIN")
CONTROL = ("BEGIN", "ROLLBACK", "SAVEPOINT")
# PRAGMAs: these change the database file (wrapped like any write); these would undo this module's guarantees.
PRAGMA_WRITES = ("user_version", "application_id", "schema_version", "incremental_vacuum")
PRAGMA_FIXED = ("synchronous", "journal_mode", "locking_mode", "cache_spill")
SPILL_OFF = "PRAGMA cache_spill=OFF"                 # no database page written before COMMIT: read back as 0
LEADING = re.compile(r"(?:\s+|--[^\n]*(?:\n|$)|/\*.*?(?:\*/|$))*", re.S)
# executescript's supported statements (schema and plain data scripts); anything else is refused before it runs.
SCRIPT_STATEMENTS = ("CREATE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "REPLACE")
QUOTED = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]|--[^\n]*|/\*.*?(?:\*/|$)""", re.S)
PRAGMA = re.compile(r"PRAGMA\s+(?:\w+\s*\.\s*)?(\w+)\s*([=(])?", re.I)


class CommitUncertain(sqlite3.DatabaseError):
    """A write that may be kept or may roll back after a power cut: COMMIT returned but its directory sync failed, or
    COMMIT itself failed with an outcome SQLite leaves open. It was not an untouched failure: never retry or resend
    because of it. A later confirmed barrier() (any later write's commit, or barrier() itself) settles it."""


def kind(sql):
    """'read', 'control', 'dml', 'write', 'commit' (refused: commit through commit() or `with`) or 'fixed' (refused)."""
    text = sql[LEADING.match(sql).end():]
    word = re.match(r"[A-Za-z]*", text).group(0).upper()
    if word == "PRAGMA":
        match = PRAGMA.match(text)
        name, value = (match.group(1).lower(), match.group(2)) if match else ("", None)
        if value and name in PRAGMA_FIXED:
            return "fixed"
        return "write" if value and name in PRAGMA_WRITES else "read"
    if word in READS:
        return "read"
    if word in CONTROL:
        return "control"
    if word in ("COMMIT", "END", "RELEASE"):
        return "commit"
    return "dml" if word in DML else "write"


def script_statements(script):
    """The first keyword of each statement of SCRIPT (literals and comments blanked first)."""
    plain = QUOTED.sub(lambda match: " " if match.group(0)[0] in "-/" else "''", script)
    return [re.match(r"\s*([A-Za-z]*)", part).group(1).upper() for part in plain.split(";") if part.strip()]


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class Cursor(sqlite3.Cursor):
    def execute(self, sql, parameters=(), /):
        return self.connection._statement(self, super().execute, sql, parameters)

    def executemany(self, sql, parameters, /):
        return self.connection._statement(self, super().executemany, sql, parameters)

    def executescript(self, script, /):
        """The script runs as one transaction (all of it or none), then commits through the durable route. Only
        SCRIPT_STATEMENTS (no transaction control, ATTACH, VACUUM, PRAGMA or triggers): checked before anything runs."""
        refused = sorted(set(script_statements(script)) - set(SCRIPT_STATEMENTS))
        if refused:
            raise sqlite3.ProgrammingError(f"a durable script holds only {', '.join(SCRIPT_STATEMENTS)} statements, "
                                           f"not {', '.join(word or '(empty)' for word in refused)}")
        connection = self.connection
        connection.commit()                           # what is pending first, as sqlite3 does
        try:
            super().executescript("BEGIN;\n" + script)
        except BaseException:
            connection._abandon()
            raise
        connection.commit()
        return self


class Connection(sqlite3.Connection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        try:
            self._legacy()
            files = {row[1]: row[2] for row in super().execute("PRAGMA database_list")}
            if not files.get("main"):
                raise sqlite3.NotSupportedError("a durable store needs a database file")
            self.file, self.directory = files["main"], os.path.dirname(files["main"])
            self.journal = files["main"] + "-journal"
            super().execute("PRAGMA synchronous=EXTRA")
            super().execute(SPILL_OFF)
            mode = super().execute("PRAGMA journal_mode").fetchone()[0]
            synchronous = super().execute("PRAGMA synchronous").fetchone()[0]
            spill = super().execute("PRAGMA cache_spill").fetchone()[0]
            if mode != "delete" or synchronous != 3 or spill != 0:
                raise sqlite3.NotSupportedError(f"durable store needs journal DELETE, synchronous EXTRA, no cache "
                                                f"spill: {mode}, {synchronous}, {spill}")
            super().execute("SELECT count(*) FROM sqlite_master").fetchone()   # a hot journal is rolled back here
        except BaseException:
            super().close()
            raise

    def cursor(self, factory=Cursor):
        if not (isinstance(factory, type) and issubclass(factory, Cursor)):
            raise sqlite3.ProgrammingError("a durable store's cursors are sqlite_durable.Cursor")
        return super().cursor(factory)

    def execute(self, sql, parameters=(), /):
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, parameters, /):
        return self.cursor().executemany(sql, parameters)

    def executescript(self, script, /):
        return self.cursor().executescript(script)

    def _statement(self, cursor, run, sql, parameters):
        what = kind(sql)
        if what in ("commit", "fixed"):
            raise sqlite3.ProgrammingError("commit with commit() or `with`; the journal and sync modes are fixed")
        self._usable()
        if self.in_transaction or what in ("read", "control", "dml"):
            return run(sql, parameters)
        # It would commit by itself (DDL, a PRAGMA write, a WITH statement; sqlite3 opens a transaction only before
        # INSERT/UPDATE/DELETE/REPLACE): one transaction of its own, committed through the durable route.
        cursor_begin = sqlite3.Cursor.execute
        cursor_begin(cursor, "BEGIN")
        try:
            result = run(sql, parameters)
        except BaseException:
            self._abandon()
            raise
        self.commit()
        return result

    poisoned = None                                   # why the store must be opened again (a failed COMMIT)

    def _usable(self):
        self._legacy()
        if self.poisoned:
            raise CommitUncertain(f"store outcome unknown ({self.poisoned}): open the store again")

    def _legacy(self):
        """Only sqlite3's legacy transaction control is supported (isolation_level not None, autocommit LEGACY): with
        isolation_level None every statement commits by itself, and with autocommit True commit() does nothing after
        an explicit BEGIN; neither can be routed through the durable commit."""
        if self.isolation_level is None or getattr(self, "autocommit", LEGACY) != LEGACY:
            raise sqlite3.NotSupportedError("a durable store needs sqlite3's legacy transaction control")

    def _abandon(self):
        if self.in_transaction:
            try:
                super().rollback()
            except sqlite3.Error:
                pass                                  # a hot journal is rolled back by the next reader

    def barrier(self):
        """Confirm what COMMIT already wrote (this connection's, or an earlier one's): fsync of the database file, then
        of its directory. CommitUncertain when either fails, and always on a poisoned connection."""
        self._usable()
        try:
            descriptor = os.open(self.file, os.O_RDONLY | os.O_CLOEXEC)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except OSError as error:
            raise CommitUncertain(f"store not confirmed: database sync failed ({error.strerror})") from error
        self._confirm()

    def _confirm(self):
        try:
            sync_directory(self.directory)
        except OSError as error:
            raise CommitUncertain(f"store not confirmed: directory sync failed ({error.strerror})") from error

    def commit(self):
        self._usable()
        if not self.in_transaction:
            return super().commit()
        wrote = os.path.lexists(self.journal)       # a changed page has a journal first (atomiccommit.html 3.4-3.6)
        if wrote:
            try:
                sync_directory(self.directory)
            except OSError as error:
                self._abandon()
                raise sqlite3.OperationalError(f"not stored: directory sync failed ({error.strerror})") from error
        try:
            super().commit()
        except sqlite3.Error as error:
            code = getattr(error, "sqlite_errorcode", None)
            if code is not None and code & 0xFF in BUSY and self.in_transaction:
                raise                                 # COMMIT never ran: the transaction is still open
            self.poisoned = str(error)
            self._abandon()
            raise CommitUncertain(f"store outcome unknown: {error}") from error
        if wrote:
            self._confirm()

    def __exit__(self, kind_, value, traceback):
        # sqlite3's own __exit__ commits in C, past commit(): commit here, and roll back on an error or a failed commit.
        if kind_ is None:
            try:
                self.commit()
            except BaseException:
                self._abandon()
                raise
        else:
            self._abandon()
        return False


@contextlib.contextmanager
def closed_on_failure(connection):
    """A store's open after connect() (modes, schema, migrations): if it fails, the connection is closed at once, not
    left to the garbage collector with its descriptors."""
    try:
        yield connection
    except BaseException:
        connection.close()
        raise


def catch_up(connection, action, what):
    """ACTION: a store's own catch-up before a command (ingesting the SMS spool, reading the call journal). Its
    unconfirmed commit does not stop the command (its inputs stay for the next run), unless it poisoned the connection:
    then the command cannot run, a plain failure. Returns ACTION's result, or None after an unconfirmed commit."""
    try:
        return action()
    except CommitUncertain as error:
        print(f"{what} deferred: {error}", file=sys.stderr)
        if connection.poisoned:
            raise sqlite3.OperationalError("store must be opened again") from error
        return None


def connect(path, **options):
    return sqlite3.connect(path, factory=Connection, **options)
