# Shutdown provenance with `flip-power-record`

One small C program that records who asked for a reboot or power-off, then runs the real command. It answers
the question left open by [docs/platform/reboot-request-audit.md](../../../docs/platform/reboot-request-audit.md):
after a clean shutdown nothing on the phone says who requested it.

The handset has the request wrappers and stop recording installed.
The current build reads boot metadata and ancestry relative to its
opened proc directory. All 19 host tests pass, including the long
fixture path and the static ARM cases. A handset record-only probe
matched the live boot ID and uptime. The boot stayed up during the
probe.

## What it does
| Invoked as | Effect |
|---|---|
| `reboot`, `poweroff`, `halt`, `shutdown` (through a diversion or symbolic link) | appends one record, then `execv`s the original command with the **unchanged argv (argv[0] included)** and environment; the exit status is the original's |
| `flip-power-record --stop <0\|1\|6>` | record only: the stop sequence of that runlevel has begun |
| `flip-power-record --request <action>` | record only, for a program that shuts down without those commands (`reboot2`); action is 1–15 of `[a-z0-9-]` |

Record-only modes exit 0 (recorded and durable), 1 (not recorded, or not confirmed durable; the reason is on
stderr) or 2 (usage). In wrapper mode a failed record is reported on stderr and **never** stops the original
command.

One record, one line, at most 512 bytes, file mode 0600:

    v1 time=<unix s> uptime=<s.cc> boot=<kernel boot id> action=<name> runlevel=<0|1|6|-> chain=<pid>:<comm>/<pid>:<comm>/…

`chain` is the caller first, then its parents, at most 16 entries, read from `/proc/<pid>/stat` only. The
process name is the kernel's 15-character `comm` with anything outside `[A-Za-z0-9._+@-]` replaced by `_`.
**Command lines, arguments, the environment and subscriber data are never read and never written.**

Files in the record directory: `shutdown-requests.log`, one older generation `shutdown-requests.log.1`
(rotation when a record would take the file over 64 KiB, so at most 128 KiB in total), and the empty, stable
lock file `shutdown-requests.lock`. The directory and all three files are opened without following symbolic
links; the files must be regular files. The lock wait is bounded to about half a second. **Without the lock,
or when a full file cannot be rotated, nothing is appended**: the bound and whole lines are kept, the failure
is reported on stderr and in the status. Short and interrupted writes are continued; a fragment left by a
writer that died mid-line is closed with a newline before the next record. The file and then the directory
are synced; either failure is visible.

In wrapper mode `SIGPIPE` is ignored while the record is made, so a complaint written to a closed stderr pipe
cannot end the process before the command runs; the caller's own disposition is restored before the `execv`.

No resident process, no interpreter, no shell, no `system()`, no allocation.

## Paths chosen (compile-time; no environment variable is honoured in a normal build)
| Macro | Default | Meaning |
|---|---|---|
| `RECORD_DIR` | `/state/logs` | where the three files live; the directory must already exist (it is the dead-man's log directory) |
| `REAL_DIR` | `/usr/lib/flip/power-original` | a private directory with one entry per command name (`reboot`, `poweroff`, `halt`, `shutdown`), each leading to the original binary |
| `REAL_SUFFIX` | empty | appended to the name |

These are a proposal. They must be checked against the phone's real layout before anything is installed:
see "Integration risks".

Build (what the tests do): `cc -std=c11 -O2 -Wall -Wextra -Werror -o flip-power-record flip-power-record.c`,
and `arm-linux-gnueabihf-gcc -static` with the same flags. `-DFLIP_POWER_TEST` adds the test seams
(`FLIP_POWER_DIR`, `FLIP_POWER_REAL_DIR`, `FLIP_POWER_PROC`, `FLIP_POWER_FAULT`) and must not be used for a
binary that is installed; a test checks that the normal build contains none of those names.

## How it would be wired (guidance only; none of this is done)
1. On this phone (checked read-only): `sysvinit-core` ships `/usr/sbin/halt` and
   `/usr/sbin/shutdown` as binaries and `reboot`, `poweroff` as symbolic links to `halt`; `/sbin` resolves to
   `/usr/sbin`. Four naive diversions would leave `reboot.distrib` pointing at `halt`, which is then the
   wrapper: it would call itself. So: **two diversions only, of the two binaries** (`halt`, `shutdown`); the
   stock `reboot` and `poweroff` links stay and now lead to the wrapper under their own names; and
   `REAL_DIR` holds four aliases, `halt`, `reboot`, `poweroff` → the diverted `halt` binary and `shutdown` →
   the diverted `shutdown` binary. The wrapper passes argv unchanged, so the one `halt` binary still sees
   `reboot` or `poweroff` as its name (tested with three names leading to one stand-in). A wrapper that finds
   itself at the end of an alias fails once with status 127 instead of looping (tested).
   The installer below does exactly this.
2. The stop of runlevel 0, 1 or 6 is recorded by the device's existing shutdown client calling
   `flip-power-record --stop N` (not by an init script of its own; see "Stop recording" below).
3. `reboot2` bypasses init by design. Smallest integration: before its `reboot` system call, `fork` + `execl`
   this binary as `flip-power-record --request reboot2` (or `reboot2-<reason>`, within 15 characters) and
   wait at most a second for it; on any failure continue with the system call. Its caller chain is then
   `reboot2` first, which is what one wants to see.
4. At the next boot: a request line and a stop line with the previous boot id = clean and attributed; a stop
   line only = clean, by a signal to init or `telinit`; neither = not clean (direct system call, watchdog,
   power loss, kernel).

## Tests (`test_power_record.py`, 19)
Dispatch of all four names with the exact argv and the original's exit status; argv[0] with and without a
directory; arguments and environment absent from the record while the original receives them; record-only
modes and every usage error; an unknown invocation name is refused and executes nothing; three names leading
to one original binary; record failure (sync, directory sync, write, lock, missing directory, unwritable
file, unwritable directory, a directory that is a symbolic link, a rotation that fails, a stderr pipe nobody
reads) never stops the original and is visible; interrupted and short writes are continued; a fragment does not swallow the next
record; symbolic links for the log and for the lock are not followed, a directory or a FIFO in the log's place
is refused without blocking; 40 concurrent requests give 40 whole lines; a lock held by another process is
waited for briefly, reported, and nothing is appended; a chain that fills the record exactly, ending in an
unreadable ancestor, stays in bounds under the sanitizers at every fill level; 1 500 records stay within the two bounded files, newest kept, in order;
ancestry from a constructed `/proc` (names with spaces and parentheses, a loop, a missing parent, 60 levels);
unreadable uptime and boot id; a wrapper installed over its own original fails once instead of looping; the
normal build ignores every test variable; clean under AddressSanitizer and UndefinedBehaviorSanitizer; the
static ARM binary dispatches under `qemu-arm`.
14 deliberate breakages of the first version, each caught.

Review of 2026-11-17: five defects, each reproduced by a failing test before it was fixed: a record
overrun when a nearly full chain ended in an unreadable ancestor (found by the sanitizer build); the record
directory followed a symbolic link; a failed rotation still appended past the bound and reported success;
appending without the lock defeated the bound and whole lines; a complaint to a closed stderr pipe killed the
wrapper before it ran the original. Undoing each fix makes its test fail again (6 breakages caught; a 7th
showed one condition to be redundant, removed). 19 tests now.

## Installer (`install-power-provenance.py`; host-tested on fixture roots only, never run on the phone)
One-shot, no resident process. `--root ROOT` is mandatory; `/` is refused without `--allow-live-root`.

    install-power-provenance.py --root ROOT --binary FILE install
    install-power-provenance.py --root ROOT status       # read-only, runs nothing from the tree; 0 = complete
    install-power-provenance.py --root ROOT rollback

**Layout accepted, and nothing else:** `ROOT/sbin` is the symbolic link `usr/sbin`; `usr/sbin/halt` and
`usr/sbin/shutdown` are regular files; `usr/sbin/reboot` and `usr/sbin/poweroff` are symbolic links to `halt`;
`var/lib/dpkg/diversions` exists. Every directory
on the way to anything it writes must be a real directory (a link is refused, so nothing is reached outside
the root). A refusal changes nothing.

**Install order** (each step can be repeated; after every step all four commands still run their original):

| step | what | why here |
|---|---|---|
| stage | `halt.distrib`, `shutdown.distrib` as hard links to the originals, directory synced | the original gets its second name before anything refers to it |
| divert | two local diversions, real `dpkg-divert --root ROOT --local --no-rename` | from now on a package upgrade writes to `*.distrib` |
| alias | `usr/lib/flip/power-original/{halt,reboot,poweroff}` → `../../../sbin/halt.distrib`, `shutdown` → `../../../sbin/shutdown.distrib` | relative: a fixture root cannot resolve into the host |
| manifest | `power-original/.wrapper-sha256` | written before any copy of the binary, so an interrupted run is recognised as ours |
| helper | `usr/lib/flip/flip-power-record` | the fixed path for `--request` / `--stop` callers |
| publish | the binary renamed over `usr/sbin/halt` and `usr/sbin/shutdown` | last; one atomic rename each; `reboot`/`poweroff` links untouched |

**Writing:** every regular file is written whole next to its target (short and interrupted writes are
continued; a write that makes no progress is an error), synced, read back and compared with the payload
(size, mode, checksum), and only then renamed over the target. A failure before the rename removes the
staged file; the target is byte-identical to before. If the directory sync *after* a rename fails, the file
is whole and in place but not confirmed durable: `uncertain: ...`, status 1; running `install` again syncs
again (also when the content is already right) and so confirms it.

**Rollback order:** the originals are renamed back over the wrappers first (atomic, from `*.distrib`); then
helper, aliases, manifest; then the two diversions; then the `*.distrib` names and any
staging name of this tool. The journal is never touched. After a package upgrade of the original, rollback
restores the upgraded binary.

**Refused:** a `*.distrib` that is not the same file as the original (before install) or a wrapper whose
checksum is not in the manifest (after); a diversion of either binary by anyone else, or to another name;
an alias or helper that exists and is not ours; a `--binary` that is not ELF; a second run
while one holds `usr/lib/flip/.power-provenance.lock` (0600, non-blocking).

**Stop recording is not installed by this tool** (decision of 2026-11-17). An earlier version added its own
`K00` init script; the phone's `rc` runs stop scripts through startpar from `.depend.stop`, so a hand-placed
`K00` file name proves neither registration nor order. The record is instead made by the device's existing
shutdown client (`flip-radio-shutdown`), which the stop graph already orders before the file
systems go away: it calls `/usr/lib/flip/flip-power-record --stop N` for a real runlevel 0, 1 or 6 with its
own bounded wait. That integration has its own acceptance gate. `status` here reports only the request
wrappers and says in its last line that stop recording is not checked. After `rollback` the helper is gone,
so the stop caller must tolerate a missing helper.

### Installer tests (`test_install_power_provenance.py`, 16)
Fixture roots in a temporary directory; the real `dpkg-divert` 1.23.7 on each fixture's own database (the
host's `/var/lib/dpkg/diversions` is compared before and after the run); stand-in originals that only write
their name and argv. Covered: full install, exact delegation of all four commands by `usr/sbin` and by `sbin`
with argv[0] as called, and their journal lines; idempotence; rollback to a tree identical to the start
(content, modes, links, shared files, diversion list); interruption after each of the 6 install steps and each
of the 5 rollback steps, then both finishing and going the other way, with the commands checked in between;
every layout deviation above; every foreign object above; links out of the root at `usr/lib`,
`power-original` (with a planted manifest that must not be believed) and `usr/sbin`; the lock; staging files
of a killed run; an upgraded original; a new wrapper version; status when a piece is missing; that `etc` is
never read or written (the fixture's own stop script and links are identical after every action, and the
installer works with no `etc` at all) and the helper at its fixed path records a stop when called.
18 deliberate breakages of the first installer version: 16 caught at once; one concerned the since-removed
stop script; one showed a link at `power-original` was refused only after two steps had run (test strengthened, now caught).
Two defects were found by these tests while writing them and fixed: a refusal created `power-original`, and
an install interrupted between helper and manifest left a helper that rollback did not recognise.

Review of 2026-11-17: `Tree.replace` issued one `os.write` and ignored its count. Reproduced first
with an injected short write: `install` exited 0 with half a wrapper published. Now covered, with real
fixture aliases, `status` and `rollback` after each: short writes and interruptions (install completes,
files whole); partial write then error, zero-progress write, a write that claims more than it stored, and a
failed file sync, at each of the four files written, then both finishing and rolling back; the same during a
wrapper upgrade (old wrapper stays); a failed directory sync after publication (reported uncertain, rerun
syncs again). 10 breakages of the fix, all caught (ignoring the count fails the tests with or without the
read-back; removing the read-back is caught by the lying write).

### Not proven, and what the installer of the phone must check
- **Never run against a real Debian root or the phone.** The layout was reported by a read-only check,
  not seen by these tests. `--allow-live-root` is exercised by no test.
- **Write failures are injected in the installer's own write call**, not by a failing filesystem; links,
  hard links, renames and `dpkg-divert`'s own writes have no injected failure. The sync calls outside
  `replace` (after staging, aliases, rollback) report a plain failure, not "uncertain".
- **Interruption is simulated between steps only.** A kill or power loss inside a step (inside `dpkg-divert`,
  or between a write and its rename) is covered only for our own staging names, not for dpkg's database.
- **Package upgrade is simulated** by replacing `halt.distrib` as dpkg would with the diversion in place; no
  real `dpkg -i sysvinit-core` was run. Removing the package would delete `*.distrib` and leave wrappers that
  fail with 127.
- **Stop recording** is outside this tool: nothing here proves that a stop line is written on the phone.
- The wrapper installed must be the production build (no `FLIP_POWER_TEST`); the installer checks only that
  the file is ELF, not its architecture or build flags.
- Root privileges, `fsync` behaviour on the phone's filesystem, and SELinux/AppArmor are untested.

## Integration risks (to be judged on the live system by whoever installs it)
- **Layout.** Debian with merged `/usr` has `/sbin` as a link to `/usr/sbin`; `dpkg-divert` must be given the
  path the owning package ships (`sysvinit-core` / `systemd-sysv` ship different sets). `REAL_DIR` must be
  the directory where the diverted originals really end up. Not inspected here.
- **Shared binary.** See wiring step 1: only the two binaries are diverted, and `REAL_DIR` must contain all
  four names. A missing alias means that command fails with 127 after its request was recorded.
- **Who calls by which path.** A caller that runs `/usr/sbin/reboot` while only `/sbin/reboot` was diverted
  (or the reverse on an unmerged system) bypasses the record. `init` itself, `telinit`, and a direct
  `reboot` system call always bypass it; only the stop record sees the first two.
- **The kernel helper.** `orderly_poweroff` runs the path in `kernel.poweroff_cmd` (default `/sbin/poweroff`);
  it will go through the wrapper only if that path is the diverted one.
- **Early and late use.** In the initramfs and in rescue `/state` may be absent or read-only: the record
  fails, says so, and the command still runs (tested with a missing and an unwritable directory). During the
  stop sequence `/state` must still be mounted read-write when the stop record is taken.
- **Cost.** One small synced append on `/state` per request and per stop: two flash writes per shutdown.
- **Privacy.** PIDs and process names only. A process name can still be chosen by whoever starts the
  process; the 15-character kernel limit and the character filter bound what can appear.
- **A missed record is possible by design.** When the lock cannot be taken within about half a second, or a
  full file cannot be rotated, the request is not recorded (status 1 in record-only mode, a line on stderr);
  the command still runs. A stale lock holder or a blocked rotation therefore silences the journal until it
  is repaired.
- **`SIGPIPE`.** Ignored only while the record is made; restored to the caller's disposition before the
  command. Other signals are untouched: a signal that kills the wrapper during the half second of lock wait
  still prevents the command, as it would have killed the original.
- **Package upgrades.** A diversion survives upgrades of the diverted package; a plain overwrite would not.
  Removing the wrapper without removing the diversions leaves the system without `reboot`.
- **Not tested here:** the real sysvinit binaries, a real stop sequence, power loss during the append, a full
  `/state`.
