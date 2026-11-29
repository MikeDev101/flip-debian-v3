# One durable settings writer

Integer settings, appearance, time format and shortcuts are written through one platform wrapper around
`tools/platform/atomic-file/flip_write_file.h`. New files are 0600. Complete writes and file and directory syncs
separate an unchanged failure from a published but unconfirmed update: the latter updates the displayed value and
shows "Settings sync failed", with no blind retry. A change refused before publication puts every affected control
(brightness and volume sliders, timeout, appearance and time-format selectors) back to the applied value.

The GUI allows only 10 ms of lock contention (the component's longer budget is for non-UI callers). On the phone, 20
private ext4 writes took at most 7 ms and the held-lock check returned in 10 ms: a small awake measurement, not a
latency guarantee under load.

The same writer also rewrites an existing file keeping its uid, gid and mode (used for `CXP_SBP`,
[carrier-pack-lifecycle](../telephony/carrier-pack-lifecycle.md)), with a Python binding to the native code.

The silent regression checks preference syntax, file modes and staging leftovers on each deployment
([regression-suite.md](regression-suite.md)).

## Tested

- Host and ARM: the component's sanitizer and native checks; a platform fixture with real private-file-system
  writes, sync failures injected before and after publication, the visible outcomes, modes, link refusal and lock
  bounds (under qemu and on the phone); the primary-action fixture with failed controls; light and dark error
  previews.
- On the phone: appearance and 24/12-hour changes read back as 0600 files and survive a GUI restart and a cold boot;
  an owner- and mode-keeping rewrite of a two-byte file kept 1001:1001 and 0644.
- Not tested: a real power cut.
