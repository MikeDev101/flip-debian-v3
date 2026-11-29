# Calendar: atomic "this and following" edits

A design, not built. The calendar exists only as a storage layer (recurrence, time zones and reminders, host-tested);
there is no Calendar app yet.

An edit of "this and following" splits one recurring series into a shortened original and a new UID. Two independent `cal_store_save` calls cannot make that atomic: a crash between them loses either future instances or leaves duplicates. The operation belongs in the shared store, never in the app.

## Proposed contract

`cal_store_split` takes the original UID/version, selected original recurrence identity, and the replacement future series. It validates both final series and capacity before publication. It retains the store’s existing outcomes: failed before publication leaves visible old data; committed is durable; unconfirmed means publication may have happened and must not be blindly retried. Exact signature and import of cross-split overrides remain to be designed with the controller.

All store readers and writers must cooperate through the existing bounded directory lock before reading or materializing a transaction. Today read/scan do not acquire that lock; this change is required, not optional. Workers perform this I/O away from the key thread.

## Commit record and replay

A single private, bounded commit record holds the two final serialized series, their exact identities and version expectations, and enough framing/integrity information to reject truncated or damaged data. One atomic, directory-synced publish of that record is the transaction’s commit point. No visible `.ics` file changes before it. A record may never be overwritten while an earlier transaction is unresolved.

After the record commits, materialize both event files through the existing anchored atomic writer, then unlink and directory-sync the record. Recovery under the same lock runs before any read, scan or new mutation. It accepts an already-materialized file only when its exact identity/version/content agrees, and never increments sequence or timestamps a second time. A failure retains the commit record and data, reports uncertainty or unavailability, and is retried by a later store operation. A reader must never expose only one half.

All stage/read/publication paths remain relative to the verified root directory descriptor. Before the commit point a replaced root refuses the transaction; after publication it reports uncertainty. The journal must not follow links, accept another owner or broad modes, or disappear on a failed cleanup. Its non-event filename is excluded from normal event enumeration, but its storage and maximum size are explicitly bounded. Existing malformed/unreadable event files retain the current preservation rules.

This design uses one authoritative commit record rather than two saves plus UI rollback. The exact framing, creation/no-replace primitive, interpretation of a damaged record, and version conflict recovery require review before code. Durability is not claimed merely because rename returned success.

## Required proof before the app exposes the action

- Original/future series remain all-or-nothing after failure or process exit at every write, sync, publish, materialization and cleanup boundary. Reopen and read/scan through the real store after each injection.
- Concurrent stale writers, competing splits, capacity limits, existing future UID, root replacement, symlinks and damaged commit records preserve unrelated bytes.
- Replay is idempotent, with unchanged sequence/timestamps and no duplicate reminders; repeated reads cannot re-commit an edit.
- Moved overrides and EXDATEs are partitioned by original occurrence identity, not moved display date. COUNT and UNTIL are correct on both sides, including DST, cancelled instances and an empty remaining future.
- Native sanitizer, static ARM and actual handset fixtures use the same store code. Real GUI acceptance covers Cancel, Save, Home/call interruption, storage failure, and reopening the shortened and future series. Actual power-cut acceptance remains a separate explicit stage.

No app may offer an edit of "this and following" until this shared transaction passes the proof above.
