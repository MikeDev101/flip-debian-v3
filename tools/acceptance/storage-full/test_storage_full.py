#!/usr/bin/python3 -B
"""Host-only tests of the storage_full journey's safety (no phone, no root, nothing of the host's disk filled).

- sizing: the low level's target (df 95 %, stock's LOW), who may use root's reserve, the admission's refusals;
- the phone-side ballast code (the journey's PHONE script, executed here): create refuses an earlier ballast and
  any unsafe folder; the fill reaches its target, stops at root's reserve when it exhausts the space, keeps what a
  refused allocation got, never exceeds its cap; the privilege drop happens before the first allocation and is read
  back from the kernel's view; remove takes only this run's file;
- the keeper (a real process): removes only this run's ballast at the end of its life and says so;
- the ballast's life on a sandbox "phone" (commands really run here, the phone's folders moved into a temporary
  folder; the fill itself is simulated): removed and its keeper stopped on success, failure and Ctrl-C; with the
  phone unreachable the keeper is left running and the run says how to recover;
- admission: every risk refuses before anything is changed; the person's drafts (the new-message draft among them) do
  not refuse it, a draft under the far-end conversation's key (or an editing session of it) does;
- drafts: the phone-side DRAFTS script run here against a real store (the message store's own DRAFT_SCHEMA, a fake
  `flip-message thread-for`): the run's own rows told apart from every other, nothing of a draft in its answer, the
  store not written; at the end a changed, gone or new draft that is not the run's fails the run, and so does a run's
  draft left; the composer is never opened over a draft the run did not write;
- the proactive SMS-memory report: threshold() passes only on the bridge's own report at stock's FULL level before any
  refusal; refused_text() fails on a saved text or a report no longer full, and counts a bridge refusal as a finding;
- mutants: each safety rule taken out of a copy of the journey must make a test here fail.

The fill runs against FakeFS: statvfs and fallocate of a small simulated filesystem with a root reserve, whose
allocations really grow a temporary file (a few MiB). A size-limited real filesystem would need root or user
namespaces, which this host refuses (unshare -r: "Operation not permitted").

    python3 -B tools/acceptance/storage-full/test_storage_full.py
"""
import contextlib
import copy
import errno
import importlib.util
import io
import json
import os
import shlex
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
JOURNEYS = HERE.parent / "phone-journey"
SOURCE = JOURNEYS / "journeys/storage_full.py"
sys.path.insert(0, str(JOURNEYS))
import journey as j                                                    # noqa: E402  (the journeys' shared module)
sys.path.insert(0, str(HERE.parents[2] / "build/rootfs-overlay/usr/local/lib/flip"))
from message_store import DRAFT_SCHEMA                                 # noqa: E402  (the store's own draft tables)

HEALTHY = json.loads((HERE / "fixtures/facts-healthy.json").read_text())
FAR = "15555550123"                                                    # synthetic
OWN, OWN2, OTHER = "a1" * 32, "b2" * 32, "c3" * 32                     # the far end's keys (two spellings), another
SESSION = "d4" * 16                                                    # an editing session's id
# thread-for as the fake gives it: "+1..." spellings of FAR's number one key, the others another (the store's region
# decides which its messages get, so the run owns both)
THREAD_FOR = f"""#!/bin/sh
[ "$1" = thread-for ] || exit 2
case "$2" in
  +1{FAR[-10:]}) echo {OWN} ;;
  *{FAR[-10:]}) echo {OWN2} ;;
  *) echo {OTHER} ;;
esac
"""
# the person's drafts (synthetic): the new-message draft and an editing session of it, a draft of another
# conversation with an attachment, tombstones of other keys
PERSON = {"drafts": [("new", "+15555550100", "see you at noon", "[]", 1.5),
                     (f"new~{SESSION}", "", "typed first", "[]", 2.5),
                     (OTHER, "+15555550111", "", '["/var/lib/flip/media/DCIM/Camera/Photo_x.jpg"]', 3.5)],
          "heads": [("new", "boot-1", 11, 0), (f"new~{SESSION}", "boot-1", 12, 0), (OTHER, "boot-1", 13, 0),
                    ("e5" * 32, "boot-0", 14, 1)],
          "deletions": [("e5" * 32, "boot-0", 15)]}


def make_store(path, drafts=(), heads=(), deletions=(), threads=()):
    """A message store with the real draft tables and the rows given; THREADS: (message, peer, thread)."""
    db = sqlite3.connect(path)
    db.executescript(DRAFT_SCHEMA)
    db.execute("CREATE TABLE messages (id TEXT PRIMARY KEY, peer TEXT)")
    db.execute("CREATE TABLE message_conversations (message TEXT PRIMARY KEY, thread TEXT)")
    db.executemany("INSERT INTO message_drafts VALUES(?,?,?,?,?)", drafts)
    db.executemany("INSERT INTO message_draft_heads VALUES(?,?,?,?)", heads)
    db.executemany("INSERT INTO message_draft_deletions VALUES(?,?,?)", deletions)
    for message, peer, thread in threads:
        db.execute("INSERT INTO messages VALUES(?,?)", (message, peer))
        db.execute("INSERT INTO message_conversations VALUES(?,?)", (message, thread))
    db.commit()
    db.close()
    return path


def write(path, sql, *args):
    db = sqlite3.connect(path)
    db.execute(sql, args)
    db.commit()
    db.close()


def fake_bin(folder):
    """A folder with the fake flip-message (thread-for only), for PATH."""
    folder = Path(folder) / "bin"
    folder.mkdir(exist_ok=True)
    (folder / "flip-message").write_text(THREAD_FOR)
    (folder / "flip-message").chmod(0o755)
    return folder


def drafts_answer(sf, command, stdin, store, bindir):
    """The DRAFTS script run here as the phone runs it (python3 -B -c, the spec on stdin), on STORE."""
    if command != "python3 -B -c " + shlex.quote(sf.DRAFTS):
        raise AssertionError("not the DRAFTS command")
    spec = dict(json.loads(stdin), store=str(store))
    done = subprocess.run([sys.executable, "-I", "-c", sf.DRAFTS], input=json.dumps(spec) + "\n", capture_output=True,
                          text=True, timeout=60, env=dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}"))
    return done.stdout


def load(path=SOURCE, name="storage_full_under_test"):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def phone_side(module):
    """The journey's PHONE script as a module (its main() not run)."""
    space = {"__name__": "storage_full_phone"}
    exec(compile(module.PHONE, "PHONE", "exec"), space)
    return types.SimpleNamespace(**space)


def keepers_under(root):
    """Pids of processes whose arguments name a path under ROOT (the sandbox's keepers)."""
    found = []
    for pid in os.listdir("/proc"):
        if pid.isdigit() and int(pid) != os.getpid():
            try:
                argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if any(str(root).encode() in part for part in argv):
                found.append(int(pid))
    return found


def kill_under(root):
    for _ in range(50):
        pids = keepers_under(root)
        if not pids:
            return
        for pid in pids:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        time.sleep(0.05)


class FakeFS:
    """A filesystem of BLOCKS blocks of UNIT bytes, USED taken by others, RESERVED kept from unprivileged users (ext4's
    reserve). The ballast's allocations are real (posix_fallocate on its temporary file: the file really grows) and
    follow the kernel's rules: an unprivileged caller gets at most bavail, root bfree; past that it gets what there was
    and ENOSPC. METADATA blocks are spent with every allocation (an extent block). FREED blocks are given back by
    someone else at every statvfs, STOLEN taken by someone else just before the next allocation. PARTIAL False: a
    refused allocation gets nothing (the kernel can refuse a large request whole)."""

    def __init__(self, unit=4096, blocks=4096, used=1024, reserved=256, privileged=False, metadata=0, freed=0, stolen=0,
                 partial=True):
        self.unit, self.blocks, self.used, self.reserved = unit, blocks, used, reserved
        self.privileged, self.metadata, self.freed, self.stolen = privileged, metadata, freed, stolen
        self.partial = partial
        self.allocated, self.calls = 0, []

    def bfree(self):
        return self.blocks - self.used - self.allocated

    def statvfs(self):
        self.used = max(0, self.used - self.freed)
        bfree = self.bfree()
        return types.SimpleNamespace(f_frsize=self.unit, f_blocks=self.blocks, f_bfree=bfree,
                                     f_bavail=max(0, bfree - self.reserved), f_flag=0)

    def allocate(self, fd, offset, length):
        self.used += self.stolen
        self.stolen = 0
        self.calls.append((offset, length))
        need = -(-length // self.unit)
        limit = self.bfree() if self.privileged else max(0, self.bfree() - self.reserved)
        if need + self.metadata > limit:
            got = max(0, limit - self.metadata) if self.partial else 0
            if got:
                os.posix_fallocate(fd, offset, got * self.unit)
                self.allocated += got + self.metadata
            raise OSError(errno.ENOSPC, "No space left on device")
        os.posix_fallocate(fd, offset, length)
        self.allocated += need + self.metadata


class FakeSystem:
    """setgroups/setresgid/setresuid as the kernel would take them (recorded; KEEPS: the kernel ignores them)."""

    def __init__(self, events, fail=False):
        self.events, self.fail = events, fail

    def setgroups(self, groups):
        self.events.append(("setgroups", tuple(groups)))

    def setresgid(self, *ids):
        self.events.append(("setresgid", ids))

    def setresuid(self, *ids):
        if self.fail:
            raise PermissionError(errno.EPERM, "Operation not permitted")
        self.events.append(("setresuid", ids))


def status_file(folder, uid=65534, gid=65534, groups="", cap="0000000000000000"):
    path = Path(folder) / "status"
    path.write_text(f"Name:\tpython3\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\nGid:\t{gid}\t{gid}\t{gid}\t{gid}\n"
                    f"Groups:\t{groups}\nCapPrm:\t{cap}\nCapEff:\t{cap}\n")
    return str(path)


class Base(unittest.TestCase):
    MODULE = load()

    def setUp(self):
        self.sf = self.MODULE
        self.side = phone_side(self.sf)
        self.tmp = Path(tempfile.mkdtemp(prefix="storage-full-test-"))
        self.addCleanup(lambda: (kill_under(self.tmp), subprocess.run(["rm", "-rf", str(self.tmp)])))

    def facts(self, **changes):
        facts = copy.deepcopy(HEALTHY)
        for key, value in changes.items():
            if value is None:
                facts.pop(key, None)
            else:
                facts[key] = value
        return facts


class Sizing(Base):
    def test_low_target_is_five_percent_of_df_and_stock_low(self):
        space = HEALTHY["space"]
        target = self.sf.low_target(space)
        used = (space["blocks"] - space["bfree"]) * space["frsize"]
        self.assertEqual(target, (used + self.sf.free(space)) * 5 // 100)
        self.assertLessEqual(target, self.sf.STOCK_LOW)
        moved = self.sf.free(space) - target                         # filled to the target, df says 95 %
        filled = dict(space, bfree=space["bfree"] - moved // 4096, bavail=space["bavail"] - moved // 4096)
        self.assertGreaterEqual(self.sf.used_percent(filled), 95)
        self.assertLessEqual(self.sf.free(filled), self.sf.STOCK_LOW)

    def test_low_target_never_above_stock_low(self):
        big = {"frsize": 4096, "blocks": 64 << 18, "bfree": 60 << 18, "bavail": 57 << 18}   # 64 GiB, 60 free
        self.assertEqual(self.sf.low_target(big), self.sf.STOCK_LOW)

    def test_who_may_use_the_reserve(self):
        root = {"uid": 0, "gid": 0}
        radio = {"uid": 1001, "gid": 1001, "groups": [1001, 3003], "sys_resource": False}
        self.assertFalse(self.sf.may_use_reserve(radio, root))
        self.assertTrue(self.sf.may_use_reserve(dict(radio, sys_resource=True), root))
        self.assertTrue(self.sf.may_use_reserve(radio, {"uid": 1001, "gid": 0}))
        self.assertTrue(self.sf.may_use_reserve(radio, {"uid": 0, "gid": 3003}))      # a supplementary group
        self.assertTrue(self.sf.may_use_reserve(radio, {"uid": 0, "gid": 1001}))
        self.assertFalse(self.sf.may_use_reserve({"uid": 1001, "gid": 0, "groups": [0]}, root))  # resgid 0: no group


class Refusals(Base):
    def test_a_healthy_phone_is_admitted(self):
        self.assertEqual(self.sf.refusals(self.facts()), [])

    def refused(self, facts, words):
        found = " | ".join(self.sf.refusals(facts))
        self.assertIn(words, found)

    def test_free_space_unknown(self):
        self.refused(self.facts(space=None), "free space of the phone's storage is unknown")
        self.refused(self.facts(space={"frsize": 0, "blocks": 0}), "unknown")

    def test_free_space_below_the_floor(self):
        space = dict(HEALTHY["space"])
        target = self.sf.low_target(space)
        space["bavail"] = (target + self.sf.FLOOR_MARGIN) // 4096          # exactly at the floor
        space["bfree"] = space["bavail"] + 60275
        self.refused(self.facts(space=space), "below the safety floor")
        space["bavail"] += 64 * 1024 // 4 + 1                                # a little above it
        space["bfree"] = space["bavail"] + 60275
        self.assertEqual(self.sf.refusals(self.facts(space=space)), [])

    def test_reserve_below_its_floor(self):
        space = dict(HEALTHY["space"], bfree=HEALTHY["space"]["bavail"] + 1000)   # 4 MiB reserved
        self.refused(self.facts(space=space), "root's reserved space is 3 MiB")

    def test_reserve_owners_unknown(self):
        self.refused(self.facts(reserve_owners=None), "cannot be read")

    def test_radio_able_to_use_the_reserve(self):
        self.refused(self.facts(reserve_owners={"uid": 0, "gid": 1001}), "radio bridge may write into root's reserved")
        self.refused(self.facts(radio=dict(HEALTHY["radio"], sys_resource=True)), "radio bridge may write")
        self.refused(self.facts(radio=None), "radio bridge's identity cannot be read")

    def test_ballast_user_able_to_use_the_reserve(self):
        self.refused(self.facts(reserve_owners={"uid": 65534, "gid": 0}), "ballast's user may use")

    def test_earlier_ballast_or_keeper(self):
        self.refused(self.facts(ballast_entries=1), "earlier run's ballast")
        self.refused(self.facts(keepers=1), "earlier run's keeper")
        self.refused(self.facts(ballast_folder="the ballast folder is not a plain directory"), "not a plain directory")

    def test_other_risks(self):
        self.refused(self.facts(root="golden"), "not on its main root")
        self.refused(self.facts(same_filesystem=False), "not be on the stores' filesystem")
        self.refused(self.facts(space=dict(HEALTHY["space"], readonly=True)), "read-only")
        self.refused(self.facts(memory=dict(HEALTHY["memory"], blocked=1)), "memory report is not settled")
        self.refused(self.facts(memory=None), "memory report is not settled")
        self.refused(self.facts(spool=2), "spool is not empty")


class Fill(Base):
    def ballast(self):
        fd = os.open(self.tmp / "ballast", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        self.addCleanup(os.close, fd)
        return fd

    def test_reaches_its_target(self):
        fs, fd = FakeFS(), self.ballast()
        target = 100 * fs.unit
        self.side.fill(fd, target, False, 1 << 30, fs.statvfs, fs.allocate)
        free = fs.statvfs().f_bavail * fs.unit
        self.assertTrue(target - fs.unit < free <= target, free)
        self.assertEqual(os.fstat(fd).st_size, fs.allocated * fs.unit)

    def test_a_target_between_blocks_is_not_exceeded(self):
        # The low level is 5 % of the filesystem: rarely a whole number of blocks. Within a block above it the fill
        # stopped, and the journey's own check (at most the target) failed (2026-11-28: "217 MiB free, not 217 MiB").
        for n, extra in enumerate((1, 100, None)):
            fs = FakeFS()
            fd = os.open(self.tmp / f"ballast-{n}", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            self.addCleanup(os.close, fd)
            target = 100 * fs.unit + (fs.unit - 1 if extra is None else extra)
            self.side.fill(fd, target, False, 1 << 30, fs.statvfs, fs.allocate)
            free = fs.statvfs().f_bavail * fs.unit
            self.assertTrue(target - fs.unit < free <= target, (extra, free, target))

    def test_exhausting_stops_at_roots_reserve(self):
        fs, fd = FakeFS(), self.ballast()
        self.side.fill(fd, 0, True, 1 << 30, fs.statvfs, fs.allocate)
        space = fs.statvfs()
        self.assertEqual(space.f_bavail, 0)
        self.assertEqual(space.f_bfree, fs.reserved)                  # root's reserve whole
        self.assertEqual(fs.calls[-1][1], fs.unit)                     # the kernel refused one more block last

    def test_a_refused_allocation_keeps_what_it_got(self):
        fs, fd = FakeFS(stolen=2800), self.ballast()                  # someone takes nearly all during the fill
        target = 100 * fs.unit
        self.side.fill(fd, target, False, 1 << 30, fs.statvfs, fs.allocate)
        self.assertEqual(os.fstat(fd).st_size, fs.allocated * fs.unit)  # offsets from the file: no hole, no overlap
        self.assertLessEqual(fs.statvfs().f_bavail * fs.unit, target)
        fs, fd2 = FakeFS(metadata=1, stolen=10), os.open(self.tmp / "second", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd2)
        self.side.fill(fd2, 0, True, 1 << 30, fs.statvfs, fs.allocate)
        self.assertLessEqual(fs.statvfs().f_bavail, fs.metadata)
        self.assertEqual(fs.statvfs().f_bfree - fs.statvfs().f_bavail, fs.reserved)

    def test_exhausting_halves_until_one_block_is_refused(self):
        fs, fd = FakeFS(stolen=100, partial=False), self.ballast()   # the first, large request is refused whole
        self.side.fill(fd, 0, True, 1 << 30, fs.statvfs, fs.allocate)
        self.assertEqual(fs.statvfs().f_bavail, 0)
        self.assertEqual(fs.calls[-1][1], fs.unit)

    def test_a_target_that_cannot_be_met_is_said(self):
        fs, fd = FakeFS(used=3839, metadata=1), self.ballast()        # one block free; it needs an extent block too
        with self.assertRaises(self.side.Refused):
            self.side.fill(fd, 0, False, 1 << 30, fs.statvfs, fs.allocate)

    def test_never_more_than_its_cap(self):
        fs, fd = FakeFS(freed=40), self.ballast()                     # space freed as fast as it is filled
        cap = (fs.statvfs().f_bavail + 64) * fs.unit
        with self.assertRaises(self.side.Refused):
            self.side.fill(fd, 0, True, cap, fs.statvfs, fs.allocate)
        self.assertLessEqual(os.fstat(fd).st_blocks * 512, cap)

    def test_another_error_is_not_taken_for_full(self):
        fd = self.ballast()
        fs = FakeFS()
        def broken(*_):
            raise OSError(errno.EIO, "I/O error")
        with self.assertRaises(OSError) as raised:
            self.side.fill(fd, 0, True, 1 << 30, fs.statvfs, broken)
        self.assertEqual(raised.exception.errno, errno.EIO)


class Drop(Base):
    def test_drops_groups_then_group_then_user(self):
        events = []
        self.side.drop(65534, 65534, FakeSystem(events), status_file(self.tmp))
        self.assertEqual(events, [("setgroups", ()), ("setresgid", (65534,) * 3), ("setresuid", (65534,) * 3)])

    def test_refuses_root_as_the_ballasts_user(self):
        events = []
        with self.assertRaises(self.side.Refused):
            self.side.drop(0, 65534, FakeSystem(events), status_file(self.tmp))
        self.assertEqual(events, [])

    def test_refuses_when_the_kernel_kept_root(self):
        with self.assertRaises(self.side.Refused):
            self.side.drop(65534, 65534, FakeSystem([]), status_file(self.tmp, uid=0))
        with self.assertRaises(self.side.Refused):
            self.side.drop(65534, 65534, FakeSystem([]), status_file(self.tmp, cap="0000000001000000"))
        with self.assertRaises(self.side.Refused):
            self.side.drop(65534, 65534, FakeSystem([]), status_file(self.tmp, groups="0"))

    def test_a_refused_drop_is_a_refusal(self):
        with self.assertRaises(self.side.Refused):
            self.side.drop(65534, 65534, FakeSystem([], fail=True), status_file(self.tmp))


class CreateGrowRemove(Base):
    def folder(self):
        return str(self.tmp / "ballast")

    def test_create_makes_a_private_folder_and_an_empty_file(self):
        made = self.side.create(self.folder(), "ballast-20261123-120000-0123abcd")
        held = os.stat(Path(self.folder()) / "ballast-20261123-120000-0123abcd")
        self.assertEqual((held.st_ino, held.st_size), (made["inode"], 0))
        self.assertEqual(os.stat(self.folder()).st_mode & 0o777, 0o700)

    def test_create_never_reuses_an_earlier_ballast(self):
        os.mkdir(self.folder(), 0o700)
        earlier = Path(self.folder()) / "ballast-20261122-090000-00000000"
        earlier.write_bytes(b"x" * 4096)
        before = os.stat(earlier)
        for name in ("ballast-20261123-120000-0123abcd", earlier.name):
            with self.assertRaises(self.side.Refused):
                self.side.create(self.folder(), name)
        after = os.stat(earlier)
        self.assertEqual((before.st_ino, before.st_size, before.st_mtime_ns), (after.st_ino, after.st_size, after.st_mtime_ns))
        self.assertEqual(os.listdir(self.folder()), [earlier.name])

    def test_create_refuses_an_unsafe_folder(self):
        os.mkdir(self.tmp / "elsewhere", 0o700)
        os.symlink(self.tmp / "elsewhere", self.folder())
        with self.assertRaises(self.side.Refused):
            self.side.create(self.folder(), "ballast-20261123-120000-0123abcd")
        self.assertEqual(os.listdir(self.tmp / "elsewhere"), [])
        os.unlink(self.folder())
        os.mkdir(self.folder(), 0o755)
        with self.assertRaises(self.side.Refused):
            self.side.create(self.folder(), "ballast-20261123-120000-0123abcd")
        for name in ("../ballast-20261123-120000-0123abcd", "notes.txt", "ballast-x"):
            with self.assertRaises(self.side.Refused):
                self.side.create(str(self.tmp / "other"), name)

    def test_grow_drops_privilege_before_its_first_allocation(self):
        name = "ballast-20261123-120000-0123abcd"
        inode = self.side.create(self.folder(), name)["inode"]
        events, fs = [], FakeFS()
        def allocate(fd, offset, length):
            events.append("allocate")
            fs.allocate(fd, offset, length)
        out = self.side.grow(self.folder(), name, inode, 100 * fs.unit, False, 1 << 30, 65534, 65534,
                             FakeSystem(events), status_file(self.tmp), fs.statvfs, allocate)
        self.assertEqual(events[:3], [("setgroups", ()), ("setresgid", (65534,) * 3), ("setresuid", (65534,) * 3)])
        self.assertIn("allocate", events)
        self.assertEqual(out["size"], os.stat(Path(self.folder()) / name).st_blocks * 512)

    def test_grow_refuses_a_file_that_is_not_this_runs(self):
        name = "ballast-20261123-120000-0123abcd"
        inode = self.side.create(self.folder(), name)["inode"]
        events, fs = [], FakeFS()
        with self.assertRaises(self.side.Refused):
            self.side.grow(self.folder(), name, inode + 1, 0, True, 1 << 30, 65534, 65534, FakeSystem(events),
                           status_file(self.tmp), fs.statvfs, fs.allocate)
        os.unlink(Path(self.folder()) / name)
        os.symlink(self.tmp / "target", Path(self.folder()) / name)
        with self.assertRaises(self.side.Refused):
            self.side.grow(self.folder(), name, inode, 0, True, 1 << 30, 65534, 65534, FakeSystem(events),
                           status_file(self.tmp), fs.statvfs, fs.allocate)
        self.assertEqual((events, fs.calls), ([], []))
        self.assertFalse((self.tmp / "target").exists())

    def test_remove_takes_only_this_runs_ballast(self):
        name, other = "ballast-20261123-120000-0123abcd", "ballast-20261122-090000-00000000"
        inode = self.side.create(self.folder(), name)["inode"]
        (Path(self.folder()) / other).write_bytes(b"")
        with self.assertRaises(self.side.Refused):                      # another inode under the name: kept
            self.side.remove(self.folder(), name, inode + 1)
        self.assertEqual(self.side.remove(self.folder(), name, inode), {"removed": True, "left": 1})
        self.assertEqual(os.listdir(self.folder()), [other])
        self.assertEqual(self.side.remove(self.folder(), name, inode), {"removed": False, "left": 1})
        os.unlink(Path(self.folder()) / other)
        os.symlink(self.tmp / "keep", Path(self.folder()) / name)
        (self.tmp / "keep").write_text("kept")
        with self.assertRaises(self.side.Refused):                      # a link under the name: neither removed
            self.side.remove(self.folder(), name, 0)
        self.assertEqual((self.tmp / "keep").read_text(), "kept")
        os.unlink(Path(self.folder()) / name)
        self.assertEqual(self.side.remove(self.folder(), name, 0), {"removed": False, "left": 0})
        self.assertFalse(Path(self.folder()).exists())                  # the empty folder goes too

    def test_remove_all_takes_ballasts_only(self):
        os.mkdir(self.folder(), 0o700)
        for name in ("ballast-20261123-120000-0123abcd", "ballast-20261122-090000-00000000"):
            (Path(self.folder()) / name).write_bytes(b"")
        (Path(self.folder()) / "notes").write_text("not a ballast")
        self.assertEqual(self.side.remove_all(self.folder()), {"removed": 2, "left": 1})
        self.assertEqual(os.listdir(self.folder()), ["notes"])


class Keeper(Base):
    def keep(self, inode_offset=0):
        folder, place = self.tmp / "ballast", self.tmp / "keeper"
        name = "ballast-20261123-120000-0123abcd"
        inode = self.side.create(str(folder), name)["inode"]
        place.mkdir(mode=0o700)
        (place / "watch.py").write_text(self.sf.KEEPER)
        subprocess.run([sys.executable, str(place / "watch.py"), str(folder), name, str(inode + inode_offset), "1",
                        str(place)], timeout=30, check=True)
        return folder / name, place

    def test_removes_this_runs_ballast_at_the_end_of_its_life(self):
        ballast, place = self.keep()
        self.assertFalse(ballast.exists())
        self.assertTrue((place / "released").exists())

    def test_leaves_a_file_that_is_not_this_runs(self):
        ballast, place = self.keep(inode_offset=1)
        self.assertTrue(ballast.exists())
        self.assertFalse((place / "released").exists())


class SandboxPhone:
    """The phone for the ballast's life: every command really runs here (sh, python3, setsid, timeout, the keeper),
    with the phone's ballast and keeper folders moved into a sandbox. "grow" is simulated (a few real blocks): the
    real one needs root to drop to the ballast's user and would fill this host's disk."""

    def __init__(self, sf, root):
        self.sf, self.steps, self.log, self.unreachable = sf, [], [], False
        (root / "run").mkdir()
        self.moves = {sf.BALLAST_DIR: str(root / "ballast"), sf.KEEPERS: str(root / "run/flip-journey-storage")}

    def ssh(self, command, binary=False, timeout=60, stdin=None):
        for phone, here in self.moves.items():
            command = command.replace(phone, here)
        self.log.append(command)
        if self.unreachable:
            raise j.JourneyError(f"the phone refused: {command.split()[0]}")
        words = shlex.split(command)
        if stdin == self.sf.PHONE and words[2] == "grow":
            path = Path(words[3]) / words[4]
            with open(path, "r+b") as ballast:
                os.posix_fallocate(ballast.fileno(), os.fstat(ballast.fileno()).st_size, 16 * 4096)
            return json.dumps({"size": os.stat(path).st_blocks * 512, "space": dict(HEALTHY["space"], bavail=0)})
        done = subprocess.run(["sh", "-c", command], input=stdin, capture_output=True, text=True, timeout=timeout)
        if done.returncode:
            raise j.JourneyError(f"the phone refused: {command.split()[0]}")
        return done.stdout


class Life(Base):
    RUN = "20261123-120000-0123abcd"

    def setUp(self):
        super().setUp()
        self.phone = SandboxPhone(self.sf, self.tmp)
        self.folder = self.tmp / "ballast"
        self.place = self.tmp / f"run/flip-journey-storage-{self.RUN}"

    def keeper_alive(self):
        return bool(keepers_under(self.place))

    def test_removed_and_keeper_stopped_after_success(self):
        with self.sf.ballast(self.phone, self.RUN, 1 << 30) as held:
            held.fill(0, exhaust=True)
            self.assertTrue((self.folder / f"ballast-{self.RUN}").stat().st_size > 0)
            self.assertTrue(self.keeper_alive())
        self.assertFalse(self.folder.exists())
        self.assertFalse(self.keeper_alive())
        self.assertFalse(self.place.exists())

    def test_removed_after_a_failure_and_the_failure_kept(self):
        with self.assertRaises(j.JourneyError) as raised:
            with self.sf.ballast(self.phone, self.RUN, 1 << 30) as held:
                held.fill(0, exhaust=True)
                raise j.JourneyError("the step failed")
        self.assertIn("the step failed", str(raised.exception))
        self.assertFalse(self.folder.exists())
        self.assertFalse(self.keeper_alive())

    def test_removed_after_ctrl_c(self):
        with self.assertRaises(KeyboardInterrupt), contextlib.redirect_stderr(io.StringIO()):
            with self.sf.ballast(self.phone, self.RUN, 1 << 30) as held:
                held.fill(0, exhaust=True)
                raise KeyboardInterrupt
        self.assertFalse(self.folder.exists())
        self.assertFalse(self.keeper_alive())

    def test_unreachable_phone_keeps_the_keeper_and_says_how_to_recover(self):
        with self.assertRaises(j.JourneyError) as raised:
            with self.sf.ballast(self.phone, self.RUN, 1 << 30) as held:
                held.fill(0, exhaust=True)
                self.phone.unreachable = True
                raise j.JourneyError("the cable went")
        said = str(raised.exception)
        self.assertIn("the cable went", said)
        self.assertIn("BALLAST NOT CONFIRMED REMOVED", said)
        self.assertIn("--remove-ballast", said)
        self.assertTrue(self.keeper_alive())                               # the backstop is left running
        self.assertTrue((self.folder / f"ballast-{self.RUN}").exists())

    def test_keeper_is_stopped_only_after_the_removal_is_confirmed(self):
        with self.assertRaises(j.JourneyError) as raised:
            with self.sf.ballast(self.phone, self.RUN, 1 << 30):
                os.chmod(self.folder, 0o755)                               # the removal will refuse this folder
        self.assertIn("BALLAST NOT CONFIRMED REMOVED", str(raised.exception))
        self.assertTrue(self.keeper_alive())

    def test_an_earlier_ballast_stops_the_run_and_is_left(self):
        self.folder.mkdir(mode=0o700)
        earlier = self.folder / "ballast-20261122-090000-00000000"
        earlier.write_bytes(b"x")
        with self.assertRaises(j.JourneyError):
            with self.sf.ballast(self.phone, self.RUN, 1 << 30):
                self.fail("the run went on over an earlier ballast")
        self.assertEqual(earlier.read_bytes(), b"x")
        self.assertFalse(self.keeper_alive())

    def test_the_keeper_runs_while_the_ballast_exists(self):
        with self.sf.ballast(self.phone, self.RUN, 1 << 30):
            self.assertTrue(self.keeper_alive())
            self.assertTrue((self.place / "ready").exists())

    def test_a_keeper_that_had_to_act_is_said(self):
        with mock.patch.object(self.sf, "LIFE", 1):
            with self.assertRaises(j.JourneyError) as raised:
                with self.sf.ballast(self.phone, self.RUN, 1 << 30):
                    time.sleep(2.5)
        self.assertIn("the keeper had to remove the ballast", str(raised.exception))
        self.assertFalse(self.folder.exists())


class AdmissionPhone:
    """A phone that answers the admission's reads; anything that would change it is recorded."""

    def __init__(self, sf, facts, store, bindir, busy="IDLE", stores=None, status="123 1 1 0 0",
                 peers=("+15555550100",)):
        self.sf, self.facts, self.busy, self.status = sf, facts, busy, status
        self.stores = stores if stores is not None else {"messages.sqlite": "ok", "calls.sqlite": "ok"}
        self.store, self.bindir, self.peers, self.steps, self.log = store, bindir, peers, [], []

    def ssh(self, command, binary=False, timeout=60, stdin=None):
        self.log.append(command)
        if command.startswith("python3 -B -c "):
            return drafts_answer(self.sf, command, stdin, self.store, self.bindir)
        if stdin == self.sf.PHONE:
            mode = shlex.split(command)[2]
            if mode == "facts":
                return json.dumps(self.facts)
            if mode == "integrity":
                return json.dumps(self.stores)
            return json.dumps({"refused": f"{mode} is not an admission read"})
        if stdin and "SELECT peer FROM messages GROUP BY peer" in command:
            return json.dumps([[peer] for peer in self.peers])
        if stdin and "calls_busy" in stdin:
            return self.busy + "\n"
        if "flip-modem.sock.status" in command:
            return self.status
        raise AssertionError("admission sent an unexpected command")

    def changed(self):
        return [c for c in self.log if any(f" {mode} " in c + " " for mode in ("create", "grow", "remove", "remove-all"))
                or "mkdir" in c or "setsid" in c or "/etc/flip" in c]


class Admission(Base):
    def setUp(self):
        super().setUp()
        self.bin = fake_bin(self.tmp)
        self.store = make_store(self.tmp / "messages.sqlite", **PERSON)

    def phone(self, facts=None, store=None, **options):
        return AdmissionPhone(self.sf, facts or self.facts(), store or self.store, self.bin, **options)

    def admit(self, phone, far=FAR, ready=True):
        with mock.patch.object(self.sf, "far_number", return_value=far), \
                mock.patch.object(j, "far_end_ready", return_value=ready):
            return self.sf.admit(phone)

    def refused(self, phone, words, **options):
        with self.assertRaises(j.JourneyError) as raised:
            self.admit(phone, **options)
        self.assertIn("not started, nothing changed", str(raised.exception))
        self.assertIn(words, str(raised.exception))
        self.assertEqual(phone.changed(), [])
        return str(raised.exception)

    def test_a_healthy_phone_is_admitted_without_a_change(self):
        phone = self.phone(store=make_store(self.tmp / "empty.sqlite"))
        facts, number, drafts = self.admit(phone)
        self.assertEqual((facts, number, drafts.before), (self.facts(), FAR, []))
        self.assertEqual(phone.changed(), [])
        self.assertTrue(phone.steps[-1].startswith("admitted:"))

    def test_the_persons_drafts_are_admitted_and_kept_as_they_are(self):
        held = self.store.read_bytes()
        phone = self.phone()
        facts, number, drafts = self.admit(phone)
        self.assertEqual(len(drafts.before), 3 + 4 + 1)            # every row of the three tables, none the run's
        self.assertIn("no draft in the far-end conversation, 8 other draft rows to keep", phone.steps[-1])
        self.assertEqual(phone.changed(), [])
        self.assertEqual(self.store.read_bytes(), held)             # read only
        self.assertFalse(any("draft-ui" in command for command in phone.log))

    def test_a_draft_on_the_runs_conversation_refuses(self):
        rows = {"its draft": (OWN, "+15555550123", "the person's words", "[]", 4.5),
                "an editing session of it": (f"{OWN}~{SESSION}", "", "typed", "[]", 4.5),
                "the other spelling's draft": (OWN2, "+15555550123", "", '["/x.jpg"]', 4.5),
                "a recipient alone": (OWN, "+15555550123", "", "[]", 4.5)}
        for name, row in rows.items():
            with self.subTest(name):
                store = make_store(self.tmp / f"{abs(hash(name))}.sqlite", drafts=[*PERSON["drafts"], row])
                held = store.read_bytes()
                said = self.refused(self.phone(store=store), "a draft is saved for the far-end line's conversation")
                self.assertEqual(store.read_bytes(), held)
                self.assertNotIn(OWN, said)

    def test_tombstones_of_the_runs_conversation_do_not_refuse(self):
        store = make_store(self.tmp / "tombstones.sqlite", heads=[(OWN, "boot-1", 20, 1)],
                           deletions=[(OWN, "boot-1", 21)])
        facts, number, drafts = self.admit(self.phone(store=store))
        self.assertEqual(drafts.before, [])                         # the run's own key: not compared at the end

    def test_unreadable_drafts_refuse(self):
        self.refused(self.phone(store=self.tmp / "absent.sqlite"), "drafts of the message store cannot be read")

    def test_a_call_refuses(self):
        self.refused(self.phone(busy="a call is listed"), "not idle (a call is listed)")
        self.refused(self.phone(busy="Traceback"), "not idle (not known)")

    def test_a_store_failing_its_check_refuses(self):
        self.refused(self.phone(stores={"messages.sqlite": "*** in database main ***"}),
                     "integrity check: messages.sqlite")

    def test_unknown_free_space_refuses(self):
        self.refused(self.phone(self.facts(space=None)), "free space of the phone's storage is unknown")

    def test_the_floor_refuses(self):
        space = dict(HEALTHY["space"], bavail=50000, bfree=110275)
        self.refused(self.phone(self.facts(space=space)), "safety floor")

    def test_an_earlier_ballast_refuses(self):
        self.refused(self.phone(self.facts(ballast_entries=1)), "--remove-ballast")

    def test_no_far_end_refuses(self):
        self.refused(self.phone(), "no far end", far=None)
        self.refused(self.phone(), "far end is not running", ready=False)

    def test_radio_not_registered_refuses(self):
        self.refused(self.phone(status="123 1 0 0 0"), "not registered")

    def test_an_existing_far_end_conversation_refuses(self):
        self.refused(self.phone(peers=("+15555550100", f"+1{FAR[-10:]}")),
                     "far-end line has messages on the phone already")

    def test_run_makes_nothing_when_refused(self):
        phone = self.phone(self.facts(keepers=1))
        with mock.patch.object(self.sf, "far_number", return_value=FAR), \
                mock.patch.object(j, "far_end_ready", return_value=True):
            with self.assertRaises(j.JourneyError):
                self.sf.run(phone)
        self.assertEqual(phone.changed(), [])


class DraftPhone:
    """The phone for the drafts' reads: DRAFTS runs here on a real store; anything else is a step the test did not
    expect."""

    def __init__(self, sf, store, bindir):
        self.sf, self.store, self.bindir, self.steps, self.log = sf, store, bindir, [], []

    def ssh(self, command, binary=False, timeout=60, stdin=None):
        self.log.append(command)
        return drafts_answer(self.sf, command, stdin, self.store, self.bindir)


class Drafts(Base):
    def setUp(self):
        super().setUp()
        self.store = make_store(self.tmp / "messages.sqlite", **PERSON)
        self.phone = DraftPhone(self.sf, self.store, fake_bin(self.tmp))
        self.drafts = self.sf.Drafts(self.phone, FAR)
        self.drafts.before = self.drafts.read()["foreign"]

    def runs_writes(self):
        """What the run writes under its own key: a composer's session promoted, a send's tombstone, Delete
        conversation (its deletion row and tombstones)."""
        write(self.store, "INSERT INTO message_drafts VALUES(?,?,?,?,?)", OWN, "+15555550123", "Test", "[]", 9.5)
        write(self.store, "INSERT INTO message_draft_heads VALUES(?,?,?,?)", f"{OWN}~{SESSION}", "boot-1", 30, 1)
        write(self.store, "INSERT INTO message_draft_heads VALUES(?,?,?,?)", OWN, "boot-1", 31, 0)
        write(self.store, "INSERT INTO message_draft_heads VALUES(?,?,?,?)", OWN2, "boot-1", 31, 1)
        write(self.store, "DELETE FROM message_drafts WHERE key=?", OWN)
        write(self.store, "INSERT OR REPLACE INTO message_draft_heads VALUES(?,?,?,?)", OWN, "boot-1", 32, 1)
        write(self.store, "INSERT INTO message_draft_deletions VALUES(?,?,?)", OWN, "boot-1", 32)

    def test_the_runs_own_writes_leave_every_other_draft_as_it_was(self):
        self.runs_writes()
        self.sf.untouched(self.phone, self.drafts)
        self.assertIn("every draft that is not the run's is as before (8 rows", self.phone.steps[-1])

    def test_a_changed_foreign_draft_fails_the_run(self):
        changes = {"the new-message draft's text": ("UPDATE message_drafts SET body=? WHERE key='new'",
                                                    "see you at one"),
                   "its editing session gone": ("DELETE FROM message_drafts WHERE key=?", f"new~{SESSION}"),
                   "a session of the new-message draft added": (
                       "INSERT INTO message_drafts VALUES(?, '', 'x', '[]', 9)", f"new~{'f6' * 16}"),
                   "another conversation's attachment": ("UPDATE message_drafts SET paths='[]' WHERE key=?", OTHER),
                   "a head's revision": ("UPDATE message_draft_heads SET revision=99 WHERE key=?", "new"),
                   "a tombstone gone": ("DELETE FROM message_draft_heads WHERE key=?", "e5" * 32),
                   "a deletion's revision": ("UPDATE message_draft_deletions SET revision=99 WHERE key=?", "e5" * 32),
                   "the time a draft was saved": ("UPDATE message_drafts SET updated=? WHERE key='new'", 1.75)}
        for name, (sql, value) in changes.items():
            with self.subTest(name):
                make_store(self.store.with_suffix(".tmp"), **PERSON).replace(self.store)
                self.runs_writes()
                write(self.store, sql, value)
                with self.assertRaises(j.JourneyError) as raised:
                    self.sf.untouched(self.phone, self.drafts)
                self.assertIn("differ from before the run", str(raised.exception))

    def test_the_runs_own_draft_left_fails_the_run(self):
        write(self.store, "INSERT INTO message_drafts VALUES(?,?,?,?,?)", f"{OWN2}~{SESSION}", "", "Test", "[]", 9.5)
        with self.assertRaises(j.JourneyError) as raised:
            self.sf.untouched(self.phone, self.drafts)
        self.assertIn("1 of the run's own draft rows are still saved", str(raised.exception))
        self.assertNotIn("differ", str(raised.exception))

    def test_the_runs_rows_are_told_apart(self):
        photo = "/var/lib/flip/media/DCIM/Camera/Photo_20261124_043000.jpg"
        write(self.store, "INSERT INTO message_drafts VALUES(?,?,?,?,?)", OWN, "+15555550123", "Test", "[]", 9.5)
        write(self.store, "INSERT INTO message_drafts VALUES(?,?,?,?,?)", f"{OWN}~{SESSION}", "", "",
              json.dumps([photo]), 9.5)
        write(self.store, "INSERT INTO message_drafts VALUES(?,?,?,?,?)", OWN2, "", "words", "not json", 9.5)
        family = sorted(self.drafts.read(photo=photo)["family"], key=lambda row: (row["session"], row["body"]))
        self.assertEqual(family, [{"session": False, "body": "Test", "attachments": 0, "photo": False},
                                  {"session": False, "body": "other", "attachments": -1, "photo": False},
                                  {"session": True, "body": "", "attachments": 1, "photo": True}])
        self.assertFalse(self.drafts.read(photo=photo + ".other")["family"][-1]["photo"])

    def test_the_conversation_key_is_checked(self):
        cases = {"none": [], "match": [("m1", "+15555550123", OWN)], "other": [("m1", "+15555550123", OTHER)],
                 "match ": [("m1", "5555550123", OWN2), ("m2", "+15555550100", OTHER)]}
        for want, threads in cases.items():
            with self.subTest(want):
                make_store(self.store.with_suffix(".tmp"), threads=threads).replace(self.store)
                self.assertEqual(self.drafts.read()["threads"], want.strip())

    def test_nothing_of_a_draft_leaves_the_phone(self):
        self.runs_writes()
        held = self.store.read_bytes()
        said = json.dumps(self.drafts.read(photo="/x.jpg"))
        for secret in ["see you", "typed first", "15555550", "Photo_x", "new", "boot-1", OWN, OWN2, OTHER, SESSION]:
            self.assertNotIn(secret, said)
        self.assertEqual(self.store.read_bytes(), held)                       # read only
        other = self.sf.Drafts(self.phone, FAR)                               # another run: another salt
        self.assertFalse(set(other.read()["foreign"]) & set(self.drafts.read()["foreign"]))

    def test_an_unreadable_store_stops_the_step(self):
        self.phone.store = self.tmp / "absent.sqlite"
        with self.assertRaises(j.JourneyError):
            self.drafts.read()


class StubPhone:
    """Records what a step sends; answers nothing (a step that must stop before the phone is used)."""

    def __init__(self):
        self.log, self.steps = [], []

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.log.append((name, args))
            raise AssertionError(f"the phone was used: {name}")
        return record


class Compose(Base):
    def state(self, family=(), threads="match"):
        return mock.Mock(read=mock.Mock(return_value={"foreign": [], "family": list(family), "threads": threads}))

    def test_never_opened_over_a_draft_the_run_did_not_write(self):
        cases = {"a text the run never types": [{"session": False, "body": "other", "attachments": 0, "photo": False}],
                 "attachments it cannot read": [{"session": False, "body": "", "attachments": -1, "photo": False}],
                 "two drafts": [{"session": False, "body": "Test", "attachments": 0, "photo": False},
                                {"session": True, "body": "Test", "attachments": 0, "photo": False}]}
        for name, family in cases.items():
            with self.subTest(name):
                phone = StubPhone()
                with self.assertRaises(j.JourneyError) as raised:
                    self.sf.compose(phone, FAR, self.state(family), "low: a text", typed=True)
                self.assertIn("left as", str(raised.exception))
                self.assertEqual(phone.log, [])

    def test_never_opened_under_a_key_admission_did_not_check(self):
        for threads in ("other", "none"):
            with self.subTest(threads):
                phone = StubPhone()
                with self.assertRaises(j.JourneyError) as raised:
                    self.sf.compose(phone, FAR, self.state(threads=threads), "low: a text", typed=True)
                self.assertIn("not under a key admission checked", str(raised.exception))
                self.assertEqual(phone.log, [])


class RunEnd(Base):
    """run()'s end: the drafts are compared after the tidy-up, whatever happened before."""

    def run_with(self, changed, problem=None):
        drafts = mock.Mock(read=mock.Mock(return_value={"foreign": ["d"], "family": [], "threads": "match"}),
                           changed=mock.Mock(return_value=changed))
        phone = mock.Mock(steps=[])
        phone.silent.return_value = contextlib.nullcontext()
        low = mock.Mock(side_effect=problem)
        with mock.patch.multiple(self.sf, admit=mock.Mock(return_value=(self.facts(), FAR, drafts)),
                                 ballast=mock.Mock(return_value=contextlib.nullcontext(mock.Mock())),
                                 low_phase=low, threshold=mock.Mock(), full_phase=mock.Mock(return_value=(("t", 1), 0)),
                                 space=mock.Mock(return_value=HEALTHY["space"]), clock=mock.Mock(return_value=1),
                                 recovery=mock.Mock(), tidy=mock.Mock(), integrity=mock.Mock(return_value=[])):
            self.sf.run(phone)
        return phone

    def test_a_run_with_every_other_draft_kept_passes(self):
        self.assertIn("every draft that is not the run's is as before (1 rows", self.run_with(0).steps[-1])

    def test_a_changed_foreign_draft_fails_a_run_that_did_everything_else(self):
        with self.assertRaises(j.JourneyError) as raised:
            self.run_with(1)
        self.assertIn("differ from before the run", str(raised.exception))

    def test_the_drafts_are_compared_after_a_failed_step_too(self):
        with self.assertRaises(j.JourneyError) as raised:
            self.run_with(2, problem=j.JourneyError("low: a text could not be sent"))
        self.assertIn("low: a text could not be sent", str(raised.exception))
        self.assertIn("2 rows of the drafts that are not the run's differ", str(raised.exception))


class ProactiveReport(Base):
    """threshold() and refused_text() against the proactive SMS-memory report: at stock's FULL level the memory is
    reported full before any save failed; a text sent meanwhile is held by the network; a NACK is a finding."""
    KIB = 1024

    def patched(self, events, state, copies=(), free_kib=512, bavail=128):
        space = {"bavail": bavail}
        calls = {"memory": lambda *a: dict(state), "names": lambda *a: ["same"]}
        return mock.patch.multiple(
            self.sf, clock=mock.Mock(return_value=100), events=mock.Mock(return_value=list(events)),
            call=mock.Mock(side_effect=lambda phone, mode, *a: calls[mode](*a)),
            wait=mock.Mock(side_effect=lambda seconds, check, every=3: check()),
            free=mock.Mock(return_value=free_kib * self.KIB), space=mock.Mock(return_value=space),
            fresh=mock.Mock(return_value="full synthetic words"), copies=mock.Mock(return_value=list(copies)),
            integrity=mock.Mock(return_value=[]), in_conversation=mock.Mock(),
            POWER_CUT=mock.Mock(altered=mock.Mock(return_value=False)))

    def held(self, bavail=128):
        return mock.Mock(fill=mock.Mock(return_value={"bavail": bavail}))

    def test_threshold_reported_before_any_refusal_passes(self):
        phone = mock.Mock(steps=[])
        with self.patched(["threshold", "memory-0-error-0"], self.sf.FULL):
            self.sf.threshold(phone, self.held())
        self.assertIn("reported the SMS memory full to the modem before any save failed", phone.steps[-1])

    def test_threshold_without_the_report_fails(self):
        for events, state in (([], self.sf.FULL), (["threshold", "memory-0-error-0"], dict(self.sf.SETTLED)),
                              (["memory-0-error-0"], self.sf.FULL)):
            with self.subTest(events=events, state=state), self.patched(events, state):
                with self.assertRaises(j.JourneyError) as raised:
                    self.sf.threshold(mock.Mock(steps=[]), self.held())
                self.assertIn("did not report the SMS memory full", str(raised.exception))

    def test_threshold_reported_only_after_a_refusal_fails(self):
        with self.patched(["nack", "threshold", "memory-0-error-0"], self.sf.FULL):
            with self.assertRaises(j.JourneyError) as raised:
                self.sf.threshold(mock.Mock(steps=[]), self.held())
        self.assertIn("only after a refused text", str(raised.exception))

    def test_threshold_not_reached_or_exhausted_fails(self):
        for free_kib, bavail in ((2048, 128), (512, 0)):
            with self.subTest(free_kib=free_kib, bavail=bavail), self.patched([], self.sf.FULL, free_kib=free_kib):
                with self.assertRaises(j.JourneyError) as raised:
                    self.sf.threshold(mock.Mock(steps=[]), self.held(bavail))
                self.assertIn("not stock's FULL level", str(raised.exception))

    def test_a_held_text_passes_and_is_returned(self):
        phone, findings, held = mock.Mock(steps=[]), [], self.held()
        with self.patched([], self.sf.FULL), mock.patch.object(j, "far_end"):
            text, since = self.sf.refused_text(phone, held, FAR, findings, exhaust=False)
        self.assertEqual((text, since, findings), ("full synthetic words", 100, []))
        self.assertIn("held by the network", phone.steps[-1])
        held.fill.assert_not_called()                     # at the threshold: not topped up to exhausted

    def test_a_saved_text_while_full_fails(self):
        for events, copies in ((["stored"], ()), ([], [[1, 100]])):
            with self.subTest(events=events), self.patched(events, self.sf.FULL, copies=copies), \
                    mock.patch.object(j, "far_end"):
                with self.assertRaises(j.JourneyError) as raised:
                    self.sf.refused_text(mock.Mock(steps=[]), self.held(0), FAR, [])
                self.assertIn("saved although full", str(raised.exception))

    def test_a_refusal_by_the_bridge_is_a_finding_not_a_pass(self):
        phone, findings = mock.Mock(steps=[]), []
        with self.patched(["nack"], self.sf.FULL), mock.patch.object(j, "far_end"):
            self.sf.refused_text(phone, self.held(0), FAR, findings)
        self.assertEqual(len(findings), 1)
        self.assertIn("passed a text up although told the memory is full", findings[0])
        self.assertIn("refused by the bridge", phone.steps[-1])

    def test_the_report_no_longer_full_fails(self):
        with self.patched([], self.sf.SETTLED), mock.patch.object(j, "far_end"):
            with self.assertRaises(j.JourneyError) as raised:
                self.sf.refused_text(mock.Mock(steps=[]), self.held(0), FAR, [])
        self.assertIn("no longer memory full", str(raised.exception))


# Each safety rule taken out of a copy of the journey: (old text, new text, tests that must then fail).
MUTANTS = {
    "threshold report not required": (
        "    if not wait(CHECK_WAIT, reported):\n",
        "    if False:\n",
        ["ProactiveReport.test_threshold_without_the_report_fails"]),
    "a refusal by the bridge taken for a held text": (
        "        findings.append(\"full: the modem passed a text up",
        "        (lambda *a: None)(\"full: the modem passed a text up",
        ["ProactiveReport.test_a_refusal_by_the_bridge_is_a_finding_not_a_pass"]),
    "cleanup skipped on failure": (
        "    except BaseException as problem:\n        left = held.release()\n",
        "    except BaseException as problem:\n        left = None\n",
        ["Life.test_removed_after_a_failure_and_the_failure_kept", "Life.test_removed_after_ctrl_c"]),
    "cleanup skipped on success": (
        "    left = held.release()\n    if left:\n        raise j.JourneyError(left)\n",
        "    left = None\n",
        ["Life.test_removed_and_keeper_stopped_after_success"]),
    "free-space floor ignored": (
        "    if free(space) <= low_target(space) + FLOOR_MARGIN:\n",
        "    if False:\n",
        ["Refusals.test_free_space_below_the_floor", "Admission.test_the_floor_refuses"]),
    "reserve floor ignored": (
        "    if reserve(space) < RESERVE_FLOOR:\n",
        "    if False:\n",
        ["Refusals.test_reserve_below_its_floor"]),
    "existing ballast reused by create": (
        "        if os.listdir(fd):\n            raise Refused(\"the ballast folder is not empty",
        "        if False:\n            raise Refused(\"the ballast folder is not empty",
        ["CreateGrowRemove.test_create_never_reuses_an_earlier_ballast",
         "Life.test_an_earlier_ballast_stops_the_run_and_is_left"]),
    "existing ballast not refused at admission": (
        "    if facts.get(\"ballast_entries\"):\n",
        "    if False:\n",
        ["Refusals.test_earlier_ballast_or_keeper", "Admission.test_an_earlier_ballast_refuses"]),
    "filled as root (no privilege drop)": (
        "        drop(uid, gid, system, status)\n        fill(",
        "        fill(",
        ["CreateGrowRemove.test_grow_drops_privilege_before_its_first_allocation"]),
    "privilege drop not read back": (
        "    if (fields[\"Uid\"].split() != [str(uid)] * 4",
        "    if False and (fields[\"Uid\"].split() != [str(uid)] * 4",
        ["Drop.test_refuses_when_the_kernel_kept_root"]),
    "cap ignored": (
        "        want = min(request, max(gap, unit), room) // unit * unit\n",
        "        want = min(request, max(gap, unit)) // unit * unit\n",
        ["Fill.test_never_more_than_its_cap"]),
    "exhaust stops before the kernel refuses a block": (
        "            if want <= unit:\n                if exhaust:\n",
        "            if True:\n                if exhaust:\n",
        ["Fill.test_exhausting_halves_until_one_block_is_refused"]),
    "keeper stopped before the removal is confirmed": (
        "        except (j.JourneyError, subprocess.SubprocessError, ValueError) as failed:\n            return (",
        "        except (j.JourneyError, subprocess.SubprocessError, ValueError) as failed:\n"
        "            self.phone.ssh(f\"python3 - {self.place}\", stdin=POWER_CUT.DISARM, timeout=30)\n            return (",
        ["Life.test_keeper_is_stopped_only_after_the_removal_is_confirmed"]),
    "keeper never started": (
        "        self.phone.ssh(f\"mkdir -m 700 {self.place}",
        "        0 and self.phone.ssh(f\"mkdir -m 700 {self.place}",
        ["Life.test_the_keeper_runs_while_the_ballast_exists"]),
    "radio's use of the reserve not checked": (
        "        elif may_use_reserve(facts[\"radio\"], owners):\n",
        "        elif False:\n",
        ["Refusals.test_radio_able_to_use_the_reserve"]),
    "call not checked at admission": (
        "    if busy != \"IDLE\":\n",
        "    if False:\n",
        ["Admission.test_a_call_refuses"]),
    "keeper's removal not said": (
        "                problems.append(\"the keeper had to remove the ballast (the run outlived it)\")\n",
        "                pass\n",
        ["Life.test_a_keeper_that_had_to_act_is_said"]),
    "a draft on the run's conversation not refused at admission": (
        "            if state[\"family\"]:\n",
        "            if False:\n",
        ["Admission.test_a_draft_on_the_runs_conversation_refuses"]),
    "editing sessions of the run's key not taken as its own": (
        "    return any(key == k or key.startswith(k + \"~\") for k in own)\n",
        "    return any(key == k for k in own)\n",
        ["Admission.test_a_draft_on_the_runs_conversation_refuses",
         "Drafts.test_the_runs_own_writes_leave_every_other_draft_as_it_was"]),
    "one spelling of the far end's number keyed": (
        "    for form in {number, \"+\" + number, number[-10:], \"+1\" + number[-10:]}:\n",
        "    for form in {number}:\n",
        ["Admission.test_a_draft_on_the_runs_conversation_refuses",
         "Drafts.test_the_runs_own_writes_leave_every_other_draft_as_it_was"]),
    "every draft taken for the run's (the new-message draft refuses again, nothing compared)": (
        "    return any(key == k or key.startswith(k + \"~\") for k in own)\n",
        "    return True\n",
        ["Admission.test_the_persons_drafts_are_admitted_and_kept_as_they_are",
         "Drafts.test_a_changed_foreign_draft_fails_the_run"]),
    "other drafts not compared at the end": (
        "    if drafts.changed(now):\n",
        "    if False:\n",
        ["Drafts.test_a_changed_foreign_draft_fails_the_run"]),
    "heads and deletions left out of the comparison": (
        "TABLES = (\"message_drafts\", \"message_draft_heads\", \"message_draft_deletions\")\n",
        "TABLES = (\"message_drafts\",)\n",
        ["Drafts.test_a_changed_foreign_draft_fails_the_run",
         "Admission.test_the_persons_drafts_are_admitted_and_kept_as_they_are"]),
    "a row compared by its key alone": (
        "    data = json.dumps([table, sorted(row.items())],",
        "    data = json.dumps([table, str(row[\"key\"])],",
        ["Drafts.test_a_changed_foreign_draft_fails_the_run"]),
    "the run's own draft left not said": (
        "    if now[\"family\"]:\n",
        "    if False:\n",
        ["Drafts.test_the_runs_own_draft_left_fails_the_run"]),
    "drafts not compared at the end of the run": (
        "            untouched(phone, drafts)\n",
        "            pass\n",
        ["RunEnd.test_a_changed_foreign_draft_fails_a_run_that_did_everything_else",
         "RunEnd.test_the_drafts_are_compared_after_a_failed_step_too"]),
    "composer opened over a draft the run did not write": (
        "    if any(row[\"body\"] == \"other\" or row[\"attachments\"] < 0 for row in held):\n",
        "    if False:\n",
        ["Compose.test_never_opened_over_a_draft_the_run_did_not_write"]),
    "composer opened over two drafts": (
        "    if len(held) > 1:\n",
        "    if False:\n",
        ["Compose.test_never_opened_over_a_draft_the_run_did_not_write"]),
    "composer opened under a key admission did not check": (
        "    if state[\"threads\"] != \"match\":\n",
        "    if False:\n",
        ["Compose.test_never_opened_under_a_key_admission_did_not_check"]),
    "the drafts read writably": (
        "\"file:%s?mode=ro\" % urllib.parse.quote(store)",
        "\"file:%s?mode=rwc\" % urllib.parse.quote(store)",
        ["Admission.test_unreadable_drafts_refuse", "Drafts.test_an_unreadable_store_stops_the_step"]),
}


class Mutants(unittest.TestCase):
    def test_each_safety_rule_taken_out_fails_a_test(self):
        text = SOURCE.read_text()
        with tempfile.TemporaryDirectory(prefix="storage-full-mutant-") as folder:
            for name, (old, new, tests) in MUTANTS.items():
                with self.subTest(mutant=name):
                    self.assertEqual(text.count(old), 1, "the mutant no longer matches the journey")
                    path = Path(folder) / f"m{abs(hash(name))}.py"
                    path.write_text(text.replace(old, new))
                    module = load(path, f"storage_full_mutant_{abs(hash(name))}")
                    suite = unittest.TestSuite()
                    for test in tests:
                        case, method = test.split(".")
                        suite.addTest(type(case, (globals()[case],), {"MODULE": module})(method))
                    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
                    caught = len(result.failures) + len(result.errors)
                    self.assertGreater(caught, 0, f"mutant '{name}' passed every test that should catch it")
                    print(f"  mutant caught: {name} ({caught} of {len(tests)} tests failed)", file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
