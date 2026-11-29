# flip_write_file — one durable way to replace a small file (2026-11-16)

For the settings writers in the GUI and any other native program (audit [N](../../../docs/audit/N-durable-writes.md),
item 4: four hand-written "temporary file + rename" copies without a sync). Header only: `#include
"flip_write_file.h"`, no library, no build flag. Built and tested on the host and for ARM; now used by the deployed GUI settings wrapper and the source-integrated
SIM-menu/voicemail adapters (their next native deployment is pending).

```c
enum flip_write_result { FLIP_WRITE_FAILED = -1, FLIP_WRITE_OK = 0, FLIP_WRITE_UNCONFIRMED = 1 };
enum flip_write_result flip_write_file(const char *path, const void *bytes, size_t size, mode_t mode);
enum flip_write_result flip_rewrite_file(const char *path, const void *bytes, size_t size);
```

| Result | The target | What a caller should do |
|---|---|---|
| `FLIP_WRITE_OK` | new content, on disk | show the new setting |
| `FLIP_WRITE_UNCONFIRMED` | **new content, in effect now**; the directory sync after the rename failed, so a power cut could bring back the old one. `errno` = why | show the new setting and say that saving could not be confirmed; do not retry blindly |
| `FLIP_WRITE_FAILED` | exactly what it was (or still absent); nothing left behind. `errno` = why | keep showing the old setting and say it was not saved |

## Contract
- Order: open the directory once; bounded exclusive lock on it; check the target; remove a leftover staging
  file; create the staging file exclusively (`O_EXCL | O_NOFOLLOW`); preserve ownership when requested; write all bytes (short writes and `EINTR` continued; a write of 0 bytes is `EIO`);
  final `fchmod` (after writes/ownership changes, which can clear set-id bits); `fsync`; `close` (a failed close is a failure); `renameat`; `fsync` of the directory.
- Everything is relative to the directory handle: no path is looked up twice.
- Refused, target untouched: an existing target that is a symbolic link (`ELOOP`, also when dangling), a
  directory (`EISDIR`) or any other non-file (`EINVAL`); size over 1 MiB (`EFBIG`); a file name over 240 bytes
  or a path of `PATH_MAX` or more (`ENAMETOOLONG`); empty name, `.`, `..`, null arguments (`EINVAL`).
- Staging file: `.<name>.flipw` beside the target. Writers of one directory are serialised by the lock, so a
  staging file found there is a leftover of an interrupted writer (power cut) and is removed, including a
  symbolic link planted under that name (the link is removed, never followed). No unique names, no entropy,
  no directory scan.
- Lock wait: 200 tries × 10 ms, then `EBUSY` (target untouched). The lock is on the directory handle and ends
  with the call; nothing is inherited.
- The target's own permission bits do not protect it (as for any rename): the directory's do.
- The new file has exactly `mode`; ownership is the caller's. An existing file's mode is replaced, not kept.
- No logging, printing, UI, allocation, new process, thread, polling or global state. `errno` is the reason
  from the call that failed and is not disturbed by the clean-up. Two descriptors at most, both closed on
  every path (checked in the tests).
- Not for: files that must keep hard links or extended attributes, appending, or files larger than 1 MiB.

## Integrating (for the four GUI writers)
Format the value into a small buffer, call `flip_write_file(path, buffer, length, 0600)`, and map the three
results to: applied / applied + "could not confirm" / not applied. The parent directory must exist (the
component does not create directories). One include per translation unit; the function is `static`.

## Tests
`test_flip_write_file.c` replaces every system call the component makes by a macro and fails each in turn:
14 failure points before the rename × (new target, existing target) → `FAILED`, the injected `errno`, target
bytes and mode untouched, no extra directory entry, no descriptor leaked; directory sync failure after the
rename → `UNCONFIRMED` with the new content; `EINTR` on write, file sync, directory sync and the lock; one-byte
writes; write of 0; link, dangling link, directory and FIFO as target; leftover staging file, planted link and
an unremovable entry at the staging name; a held lock (bounded `EBUSY`, then free again); read-only
directory; exact mode under two umasks; 200 repeated calls; sizes 0, 1 MiB and 1 MiB + 1; four processes
replacing one file while it is read (a reader only ever sees one complete value). 98 checks; run with
ASan/UBSan on the host and as a static ARM binary under `qemu-arm` (`tools/test-all.sh`: suites `atomic-file`
and `atomic-file-arm`). Fifteen single-rule mutations of the header each fail the test.

Not tested: a real power cut; a filesystem that ignores `fsync`; network or FUSE filesystems where directory
locks or `O_EXCL` behave differently.

## Ownership-preserving replacement and Python callers (November17)

`flip_rewrite_file` requires an existing regular file and retains its uid, gid
and permission bits. It samples metadata while holding the same directory lock,
applies ownership to the staging file, writes, then applies the final mode before
sync/publication. Missing files and links are refused. It does not preserve
hard links, xattrs or timestamps. The original explicit-mode API is unchanged.
This is the prerequisite for the carrier profile's radio-owned two-byte CXP_SBP
field; automatic carrier switching is **not wired yet**. No NVRAM was changed by
these component checks.

`flip_atomic.c` exposes these exact header implementations to foreground Python
via `flip_atomic.py`; there is no second write algorithm or fallback. The shared
library is loaded only on first use. `write_bytes(path, bytes, preserve=True)`
uses the metadata-preserving operation; normal writes default to0600. Failure
raises OSError; a published but uncertain result raises PublicationUnconfirmed.
The binding never retries or starts a resident process. Both files are included
in image/live installation.

98 checks pass with sanitizers, as ARM under QEMU and natively on the handset;
five binding tests cover actual binary/empty writes, metadata, links, missing
files, NUL paths, failure/uncertainty propagation, exactly one native attempt and
missing-library refusal and the actual image-install snippets. Native Python also preserved uid/gid1001 and mode0644
on a private two-byte test file. The existing GUI Makefile already explicitly
tracks this shared header; no build-rule change was needed.

## Owned creation (issue #3, November19)

`flip_write_file_owned(path, bytes, size, mode, uid, gid)` creates or replaces a file with an explicit mode
and owner. It is the same algorithm: `fchown` runs on the staging file before any byte is written, so a refused
owner publishes nothing, and the target is never visible with another owner. `(uid_t)-1` / `(gid_t)-1` leave
that id to the caller. Python: `write_bytes(path, data, mode, owner=(uid, gid))`. The symbol is resolved only
when an owner is asked for, so an older library fails only that call. The first user is the carrier pack,
which creates a missing `CXP_SBP` as radio:radio 0644, as the stock RIL does. 107 checks; injected `fchown`
failure (new and existing target), the kernel's own refusal of a foreign owner when not root, and owner
1001:1001 when run as root. Binding: 6 tests.
