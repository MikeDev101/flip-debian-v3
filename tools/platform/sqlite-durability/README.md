# SQLite commit durability for the SMS, call and MMS stores

## Why

`messages.sqlite` (message_store.py, and mms_store.py on the same file) and `calls.sqlite` (call_store.py) use the
rollback journal. With `PRAGMA synchronous=FULL` it is not durable: pragma.html: FULL "is not necessarily durable across a power loss in
rollback mode ... if durability is desired, it is best to set the synchronous mode to EXTRA": the commit point of a
rollback-journal transaction is the deletion of `-journal`, a directory change, and only EXTRA syncs the directory
after it. `MessageStore.ingest()` commits the rows of the native spool's `*.pdu` files and then unlinks the files:
without a confirmed commit a power cut could roll the commit back after the PDUs were gone (a lost incoming SMS).
Commits also go through many routes in Python's sqlite3: `with db:` (CPython commits in C, past
`Connection.commit`), `commit()`, `executescript()` (commits first, then autocommits each statement), and
DDL/`PRAGMA user_version=` executed outside a transaction (autocommit).

Two SQLite 3.46.1 behaviours matter (amalgamation line numbers):

- `unixSync` (42155-42171): after creating a journal SQLite syncs its directory once and **ignores a failure**
  ("Many systems ... are unable to fsync a directory, so ignore errors").
- `unixDelete` (44898-44934): EXTRA's directory sync after deleting the journal reports `SQLITE_IOERR_DIR_FSYNC`,
  but **skips the sync** (returns OK) when the directory cannot be opened.

## Design: one helper, `build/rootfs-overlay/usr/local/lib/flip/sqlite_durable.py`

`sqlite_durable.connect(path, **options)` returns a `sqlite3.Connection` subclass. All three stores open through it;
no store keeps its own pragma or commit code.

At open it sets and verifies `synchronous=EXTRA` (reads back 3), `journal_mode` DELETE, `cache_spill=OFF`, refuses
anything but sqlite3's legacy transaction control (`isolation_level=None`, `autocommit=True/False`: NotSupportedError),
and makes one bounded read, `SELECT count(*) FROM sqlite_master` (the schema only): SQLite's normal first read, which
rolls a hot journal back or reports why it cannot. It does **not** run `PRAGMA quick_check` (a scan of the whole
history on every open: 6 ms for an 18 MiB store on the host, against 6-12 us for this read); a structural check stays a
diagnostic. Each store's constructor runs its schema and migrations inside `sqlite_durable.closed_on_failure`: a
failed open closes its connection at once (tested by counting /proc/self/fd over 12 failing opens per store with the
garbage collector off).

Every route that ends a write transaction goes through one `commit()`:

| route | how it is covered |
|---|---|
| `conn.commit()` | overridden |
| `with conn:` | `__exit__` overridden: commit through `commit()`; roll back on an exception or a failed commit |
| `executescript()` | only CREATE/ALTER/DROP/INSERT/UPDATE/DELETE/REPLACE statements (checked on statement starts with literals and comments blanked, **before anything runs**); runs as `BEGIN; script` then `commit()`: all of it or none |
| a write outside a transaction (DDL, `PRAGMA user_version=`, `WITH ...`) | run in a transaction of its own, then `commit()` |
| `COMMIT`/`END`/`RELEASE` as SQL, `PRAGMA synchronous/journal_mode/locking_mode/cache_spill=` | refused (ProgrammingError) |
| cursors | `cursor()` only makes the helper's Cursor (whose `execute`/`executemany`/`executescript` are the same code) |
| INSERT/UPDATE/DELETE/REPLACE outside a transaction | sqlite3 itself opens a transaction; committed later through one of the routes above |

`commit()`:

1. **Before COMMIT**, when the transaction's journal exists: fsync the database's directory. The journal is created
   on the transaction's first page change (`pager_write` -> `pager_open_journal`, 63150-63157), before any database
   page is written (atomiccommit.html 3.4-3.6), and with `cache_spill=OFF` no page is written before COMMIT
   (`pagerStress` returns without writing under SPILLFLAG_OFF, 61697-61722). So this sync puts the journal's name on
   flash before SQLite overwrites the database: it covers SQLite ignoring its own failed journal-creation directory
   sync. A failure here rolls back: a plain `sqlite3.OperationalError`, the old state intact.
2. **COMMIT.** `SQLITE_BUSY`/`SQLITE_LOCKED` with the transaction still open: a plain error (COMMIT did not run; `with`
   rolls back). Any other failure, including one without an error code: **CommitUncertain** (lang_transaction.html:
   after IOERR/FULL/NOMEM the transaction "may or may not" have been rolled back), and the connection is **poisoned**.
3. **After COMMIT**, when there was a journal: fsync the directory again (the commit point). A failure: **CommitUncertain**.

A transaction that changed no page has no journal and pays no sync (reads, `BEGIN IMMEDIATE` with nothing written,
`INSERT OR IGNORE` of an existing row, `CREATE TABLE IF NOT EXISTS` of an existing table). In the phone's build,
journal buffering in memory (`SQLITE_ENABLE_ATOMIC_WRITE`/`BATCH_ATOMIC_WRITE`, `jrnlBufferSize` 58303) is not
compiled in (its compile options, `strings` of build/rootfs's libsqlite3.so.0.8.6), so a changed page always has a
journal file first.

### Outcomes (the contract, and nothing broader)

| outcome | raised | state | the connection |
|---|---|---|---|
| failure before COMMIT (pre-sync failed, constraint, exception in `with`, BUSY at COMMIT) | the plain sqlite3 error | old state intact | usable |
| COMMIT returned OK, the directory sync after it failed | `CommitUncertain` | new state readable; a power cut could still roll it back | usable; a later successful `barrier()` on it settles **this case** |
| COMMIT itself failed (I/O error in SQLite's database or journal sync, ...) | `CommitUncertain` | unknown | **poisoned**: execute, commit, executescript and barrier all raise `CommitUncertain` until it is closed; a fresh open (SQLite's hot-journal recovery on the first read) is the only route back, and only a barrier on that new connection may settle anything |

`CommitUncertain` subclasses `sqlite3.DatabaseError`, so every existing broad handler still catches it; nothing ever
retries or resends because of it. `Connection.poisoned` says which kind it was. `barrier()` fsyncs the database file,
then its directory; it confirms what COMMIT already wrote (on this connection or an earlier one) and raises on a
poisoned connection.

### What uses it

- **Ingest** (message_store.py): spool files are unlinked only after the ingest's own `barrier()`, which also confirms
  an earlier uncertain commit when this ingest wrote nothing (the deduplicated path). On CommitUncertain (either kind)
  every PDU stays; the next ingest (the next process: the stores are per-process) records it exactly once and the
  outbox gives exactly one notice. `notify_pending` appends the hint before deleting the outbox row in the same
  transaction: an unconfirmed or failed deletion can only bring one more hint later (harmless to the UI's message-ID
  guard), never none. The spool is recorded in batches of 64 (one transaction each,
  bounded-ingest/test_bounded_ingest.py) and the marks settled in pages of 64 after one barrier; `ingest()` returns
  `IngestSummary(messages, consumed, unread)` counts, never a list of ids.
- **Attachment cleanup**: a delete removes the MMS directories only after its commit is confirmed; `sweep()` runs a
  barrier before removing what earlier deletes recorded.
- **MMS** (tools/telephony/mms/mms_store.py, installed to /usr/local/lib/flip/mms, imports the helper from
  /usr/local/lib/flip as flip-mms puts it on the path): the same connection. A download stores `retrieve.pdu` (synced)
  before its rows; on CommitUncertain the MMSC is not told and the next download stores again from the kept
  `retrieve.pdu` (never fetched twice, one message). An accepted SEND_CONF whose record fails or is unconfirmed is
  reported Ambiguous (exit 3), the row stays Sending (Resend refuses it).
- **Ambiguity before storage**: mms_net.exchange makes every POST failure from the moment the request
  may have left (after connect: write, read, size, HTTP status, length) Ambiguous, and a failing `close()` never
  replaces a confirmation already read; only a failed connect is definite. flip-sms's `at()` makes only a coded
  `+CMS/+CME ERROR`, an ERROR before the submit, or a connect failure a certain refusal (Failed, resendable); an
  empty, unfinished, oversized or bare-ERROR answer after the submit, or a broken connection after the write, is
  Unconfirmed.
- **Catch-up before a command** (`sqlite_durable.catch_up`, used by flip-message, flip-sms and flip-call-log): an
  uncertain ingest/journal read does not stop the command (its inputs stay for the next run); a poisoned one does
  (exit 1: the command did not run).
- **flip-call-event**: audio and ring routing run first; any history failure (plain, uncertain, or any other
  exception) is printed and never raises through (test: CallHistory.test_call_audio_survives_history_failures).

### Exit statuses (3 is the GUI's "Unconfirmed")

| command | success | failed, untouched | uncertain |
|---|---|---|---|
| flip-sms send / resend | 0 | 1 (a certain refusal; or the record before the modem failed or is unconfirmed: nothing sent) | 3: the modem may have taken it, or took (part of) it; also when an acknowledged part's record failed or is unconfirmed (row never Failed) |
| flip-sms delete, show-ui (marks read), ingest | 0 | 1 | 3 |
| flip-sms list, list-ui | 0 | 1 | (a catch-up only: listed anyway) |
| flip-message send / resend | 0 SENT (also when the draft cleanup after it fails: warning on stderr) | flip-sms/flip-mms status, FAILED | 3 UNKNOWN |
| flip-message delete-thread | 0 DELETED/NEWER/CHANGED/BUSY | 1 | 3 UNCONFIRMED |
| flip-message draft-save, draft-clear, draft-promote, read, read-all, notifications-dismiss, show-ui | 0 | 1 | 3 |
| flip-message download | 0 RECEIVED | 1 FAILED | 3 UNCONFIRMED |
| flip-mms send / resend | 0 | 1 (nothing sent) | 3 (Ambiguous, or accepted with its record unconfirmed) |
| flip-mms download | 0 | 1 | 3 (stored, not confirmed; MMSC not told) |
| flip-call-log delete, delete-all, seen | 0 | 1 | 3 |
| flip-call-log list-ui, missed-ui, count, missed-newest | 0 | 1 | (a catch-up only: listed anyway) |

A command whose catch-up poisoned the store exits 1 (it did not run).

## Tests

`python3 -I tools/platform/sqlite-durability/test_sqlite_durability.py` (41 tests, real SQLite throughout):

- faults: `os.fsync` of the store's own directory fails (EIO) on planned calls (the helper's syncs); the
  interposer `native-review/fault.c` (LD_PRELOAD, built by the test from source; guarded to one absolute
  fixture database `SQLITE_AUDIT_DB`) fails SQLite's own fsync/fdatasync of the database or its journal; a read-only
  directory makes SQLite's journal deletion fail inside COMMIT; a reader makes COMMIT busy.
- Routes: each route syncs twice per writing commit, zero for reads and empty transactions; every store opens with
  synchronous 3, DELETE, cache_spill 0.
- Outcomes: directory failure after COMMIT on each route is CommitUncertain with the data readable after reopening;
  before COMMIT a plain error with the old rows; constraint/exception/script failure rolls back; BUSY is plain;
  journal deletion failing inside COMMIT is CommitUncertain (and the hot journal then rolls it back: why it was never
  called done); a code-less COMMIT failure is CommitUncertain and poisons; a later barrier settles the directory case.
- Native: healthy control; database or journal sync failing once or persistently: CommitUncertain, poisoned, barrier,
  select and later barrier all refuse, a fresh open recovers the old rows and its barrier succeeds; barrier fails when
  the database file cannot be synced; ingest under persistent database sync failure keeps the PDU until a fresh store
  records it once; flip-sms delete after a poisoned catch-up exits 1 and deletes nothing.
- Contract: autocommit modes refused at open and at first use; `CREATE TABLE example(value); COMMIT;` (a
  reproducer) and every other transaction-control script refused before anything runs (no table, no sync, no
  journal); literals/comments with `;`/COMMIT accepted; COMMIT/END/RELEASE and mode PRAGMAs refused.
- Ingest: barrier before every unlink; uncertain ingest keeps all PDUs, retry gives one message and one notice; the
  deduplicated ingest with nothing to insert waits for its own barrier (failed barrier: file kept); a rolled-back
  uncertain ingest (backup restored, as a power cut leaves it) is ingested again exactly once; a failure before
  COMMIT keeps PDUs and no rows; an uncertain notice drain keeps the hint; attachments wait for a confirmed delete.
- Concurrency: two processes, 40 commits each; one with every post-COMMIT sync failing: 40 ok + 40 uncertain, 80
  syncs each, all 80 rows present.
- CLIs: flip-message SENT despite a failed or uncertain draft cleanup (sent once); draft-save/draft-clear/read-all
  exit 3 uncertain / 1 plain; delete-thread UNCONFIRMED 3. flip-sms with a fake modem socket: storage failure (plain
  or uncertain) right after +CMGS: exit 3, row never Failed, Resend refused without reaching the modem, each part
  submitted once; empty / no OK / oversize / bare ERROR after the submit: Unconfirmed 3; +CMS ERROR 500 and ERROR
  before the submit and no modem: Failed 1; uncertain first record: exit 1, nothing submitted; uncertain delete 3,
  plain 1. flip-call-log: uncertain catch-up still lists; uncertain delete 3. flip-call-event routing survives plain,
  uncertain and broken history. MMS: accepted submission with failed/uncertain record: exit 3, never Failed, Resend
  refused, one POST; uncertain download: no report, PDU kept, retry stores once without a second GET; exit 3.
- tools/telephony/mms/test_mms.py adds: written-then-timeout, failed read, declared/actual oversize, garbage length
  after a POST: Ambiguous; connect failure: definite; SEND_CONF then failing close(): accepted; a lost POST through
  `send`: Unknown, Resend refused, one request.

- Failed opens: 12 failing constructions of each store leave the descriptor count unchanged (collector off).

**Negative controls**: `python3 -B tools/platform/sqlite-durability/run_mutations.py [--receipt FILE]` copies the
code to a temporary tree, removes one guarantee at a time (35 mutants: each barrier, the `with`/executescript/
autocommit routes, error classification, poisoning, barrier on a poisoned connection, the database-file sync, the
script check, the mode checks, EXTRA, cache_spill, the failed-open close, the poisoned catch-up, ingest/sweep
barriers, each store's helper, each caller's exit status and post-network rule, mms_net's ambiguity and close, the
kept retrieval). A mutant counts as killed only when both suites run all of their tests (the control's counts) and at
least one assertion fails; a suite that stops early is INCOMPLETE and one that only errors is ERRORS ONLY. Each
record names the failing tests. An unknown selection is refused (exit 2); none selected says "control only / 0
attempted".

`native-review/fault.c` is the LD_PRELOAD interposer both suites compile.

## Measurements

`python3 -B tools/platform/sqlite-durability/measure.py` (host, tmpfs-backed /tmp; RSS growth of one transaction):

| messages in one transaction | database | ingest peak RSS growth, spill OFF / ON | delete-all growth OFF / ON | delete wrote before COMMIT OFF / ON |
|---|---|---|---|---|
| 2,000 | 1.3 MiB | 4.3 / 4.3 MiB | 0 / 0 | no / no |
| 20,000 | 13 MiB | 39.3 / 25.9 MiB | 1.7 / 0.6 MiB | no / **yes** |

With `cache_spill=OFF` the page cache is no longer bounded by `cache_size` (2,000 KiB default) inside a write
transaction: `sqlite3PcacheFetchStress` (54663-54705) asks the pager to spill, the pager declines, and the page is
allocated beyond the limit (`xFetch(..., 2)`), or the statement fails with SQLITE_NOMEM if memory runs out (then the
transaction rolls back: a plain failure). So memory grows with the transaction's dirty pages and is released at its
end. For a store of thousands of messages nothing changes; a 20,000-message single transaction costs ~13 MiB more
at its peak. The ingest is bounded: 64 spool files per transaction, 64 names and 64 marks held at once, counts
returned. measure.py sets `INGEST_BATCH = count` and so measures ONE transaction of N, as the table above. A one-off migration rewriting
every row of a large store would still hold the whole changed database in memory for that transaction. Syncs: a writing commit does 3 directory fsyncs (ours before and after, SQLite's
EXTRA) plus SQLite's journal/database syncs; an ingest with PDUs adds one database fsync and one directory fsync
(`barrier()`).

## Limits

- Process-level and syscall-level faults prove ordering and outcome reporting, not what reaches flash.
- Linux fsync error semantics: after a failed fsync the kernel may mark the pages clean; a later fsync from a new
  descriptor can succeed without the data being on flash. The helper never treats a poisoned connection as settled,
  but a fresh process cannot see a past failure it did not witness (the same limit as any fsync-based design).
- The directory-only case is settled by a later directory sync. That rests on the filesystem committing the earlier
  unlink with any later sync of the directory (ext4: one journal); if the filesystem aborted, later syncs fail too.
- Statement journals and temp files (TEMP_STORE=1) are not part of durability; the `-journal` name is.
- `cache_spill=OFF`: memory grows with the transaction, unbounded by `cache_size` (above); the ingest's transactions are
  bounded by its batch (64 spool files), other large single transactions (a delete of everything, a
  migration) are not.
- Writers outside the helper are not covered: phone-journey tools open the stores read-only (`mode=ro`), except
  sms_power_cut.py, which writes its own backup copy (another file).
- A send whose first record (before the modem) is uncertain is not sent, but its row may stay "Sending 0/N" (the same
  as a send killed at that point today).
- A message-store catch-up that is merely uncertain lets the command run on the same connection; the command's own
  commit then has its own syncs.
- flip-mms opens its store before its error handling: a storage failure while opening (schema) prints a
  traceback and exits 1; nothing was sent or downloaded at that point.

## On the phone

Copy `build/rootfs-overlay/usr/local/{lib/flip,sbin}`, `tools/telephony/mms` and `tools/platform/sqlite-durability`
to a private temporary directory with the same layout. Build the shim on the host (`arm-linux-gnueabihf-gcc -shared
-fPIC -std=c11 -Wall -Wextra -Werror -DSQLITE_AUDIT_NO_WRITE_TRACE native-review/fault.c -ldl -o fault.so`; without
that define armhf's time64 headers make pwrite clash), copy it, and run `FLIP_FAULT_SHIM=/path/fault.so python3 -I
test_sqlite_durability.py` there (its store root is a temporary directory on /tmp; run it once more with TMPDIR on
/var/lib so the faults hit the eMMC filesystem).
