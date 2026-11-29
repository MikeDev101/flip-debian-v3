# Disposable SQLite durability handset acceptance

This fixture uses the actual `sqlite_durable`, MessageStore, CallStore and MmsStore
sources. It never sends a message, creates a network socket or uses the person's
stores. The shared Calendar wrapper owns directory creation, uid transition,
ext4 measurement and the final empty-directory check; there is no second setup
script.

Run the host refusal controls and native-host fixture (the mutation runner also
accepts no arguments under `tools/test-all.sh`; `--output` only adds a JSON receipt):

```sh
python3 -B tools/acceptance/sqlite-durable-phone/test_packaging.py
python3 -B tools/acceptance/sqlite-durable-phone/check.py --host --native \
  --output /tmp/sqlite-durable-host.json
python3 -B tools/acceptance/sqlite-durable-phone/test_mutations.py \
  --output /tmp/sqlite-durable-mutations.json
```

On the phone (explicit, never by default):

```sh
python3 -B tools/acceptance/sqlite-durable-phone/check.py --run --native \
  --output /tmp/sqlite-durable-phone.json
```

The controller snapshots each dependency once, hashes those exact bytes and
stages flat basenames through `tools/flip run`. It invokes:

```sh
sh ./run-phone-fixtures.sh --program sqlite-durable-acceptance --native
```

The fixture defaults to refusing unless uid is 10100 and `CAL_TEST_TMPDIR` is an
empty owned canonical directory exactly under `/var/tmp/flip-run.<suffix>/data`.
Explicit host mode accepts only its disposable host directory and refuses on ARM
or under uid0 (the read-only-parent constructor control requires an ordinary uid).
Before store imports, an audit hook admits every `sqlite3.connect` only beneath
that directory (including C SQLite opens), refuses sockets/child execution and
blocks real `/run` and `/var/lib/flip` paths and writes outside private data.
CallStore's stock-config reader receives a private config filename. The flat
package aliases the actual `mms_pdu` module as `mms.mms_pdu`; it substitutes no
store, parser or schema implementation.

Coverage consists of 16 test methods, including three constructor subcases:

- actual healthy schemas, journal DELETE/synchronous EXTRA/cache_spill OFF,
  SMS acknowledgment/history/delete, MMS attachment/status/delete, private call
  journal ingest/delete/no resurrection and integrity checks;
- failed Python parent-directory sync before COMMIT: rollback and plain failure;
  failed sync after COMMIT: visible data and `CommitUncertain`, then a healthy
  barrier; CallStore delete and MMS status exercise both boundaries too;
- a new PDU stays on failed pre-sync; post-commit uncertainty retains its PDU;
  a failed dedup-only barrier still retains it; healthy retry leaves exactly one
  message/raw row/outbox entry, then one private notification event;
- helper constructor refusals and actual three-store schema setup failures release
  descriptors without relying on GC; healthy constructors are positive controls;
- separately named Python MRO COMMIT-error routing simulation;
- optional actual native C COMMIT sync failure: poison refuses subsequent read,
  commit, script and barrier even after clearing the fault; fresh open recovers;
  actual ingest retains its PDU until a reopened store ingests exactly once.
- actual staged `flip-mms` loaded as its complete module with SourceFileLoader,
  calling only `main(['describe', 'synthetic-id'])`: healthy describe returns 0
  with one JSON object; a read-only-parent constructor refusal returns 1 with
  a privacy-safe JSON error; native constructor COMMIT uncertainty returns 3
  with JSON `status: Unconfirmed`. Describe is a local operation: neither error
  may say "not sent", expose a private path or print a traceback. This does not
  reinterpret the send/resend pre-transport or post-submission outcome contracts.

For these CLI cases `mms_net` and the existing local dependencies are staged and
preloaded from hash-checked source files before the full CLI executes. The
fixture restores its import path afterwards and blocks reads of installed
`/usr/local/lib/flip` sources. It does not stage or invoke lazy carrier/bearer
helpers, create a real modem lock, or replace `main` with extracted function code.

Native injection uses the one interposer source
`tools/platform/sqlite-durability/native-review/fault.c`, pinned by SHA256
`d7d8a0f5d74b5b82e128829640a29c7fb98173239d3e428ea41cd7bbcdc0c6e7`.
No C copy is committed here. The snapshot is compiled with
`-shared -fPIC -std=c11 -Wall -Wextra -Werror -DSQLITE_AUDIT_NO_WRITE_TRACE -ldl`,
using `cc` on the host or `arm-linux-gnueabihf-gcc` for the handset. The macro
disables the interposer's optional architecture-specific DB-write trace, retaining
the portable guarded fsync/fdatasync faults. A source override requires
both `--native-source PATH` and `--native-sha256 HASH`; the simple basename-only
`fault_sync.c` has a different ABI and is never substituted.

The checked interposer is loaded only by re-executing this admitted fixture.
Inherited native fault targets are cleared; each native case selects only its
private canonical DB/trace and arms `db-all` after healthy setup. The test requires
the native trace to prove a failed database sync was actually reached. Native
mode cannot pass by merely compiling a `.so` or setting an environment variable.
Without `--native`, all three native cases are explicitly skipped and the JSON says
`native_commit_fault: false`.

Each JSON report includes the complete source/binary closure hashes, interpreter
and SQLite versions, measured uid, wrapper-measured filesystem on the phone,
test/skipped/failure counts, the three captured synthetic CLI JSON/status outcomes
and cleanup. Native cross-compilation alone is not
ARM execution. These tests do not prove actual power-cut survival, handset RAM
budgets, GUI behavior, modem acknowledgment, network delivery or send acceptance.
