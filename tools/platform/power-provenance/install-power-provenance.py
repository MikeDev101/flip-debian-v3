#!/usr/bin/env python3
"""Install, check or remove the shutdown provenance wrapper inside ONE root tree. A one-shot tool: it starts
nothing and leaves no process behind.

    install-power-provenance.py --root ROOT --binary FILE install
    install-power-provenance.py --root ROOT status
    install-power-provenance.py --root ROOT rollback

Every path it touches is inside ROOT; --root is mandatory and "/" is refused unless --allow-live-root is given.
Only the layout that was inspected is accepted (README "Layout"); anything else is refused, nothing is guessed:

    ROOT/sbin                 symbolic link to usr/sbin
    ROOT/usr/sbin/halt        package-owned regular file          (also ROOT/usr/sbin/shutdown)
    ROOT/usr/sbin/reboot      symbolic link to halt               (also ROOT/usr/sbin/poweroff)

install, in this order; each step is safe to repeat and the commands are callable after every one of them:
  1 stage     halt.distrib, shutdown.distrib: hard links to the originals (same file, nothing copied), synced
  2 divert    two local dpkg diversions with --no-rename (the real dpkg-divert, on ROOT's own database)
  3 alias     usr/lib/flip/power-original/{halt,reboot,poweroff,shutdown}: RELATIVE links to the two *.distrib
  4 manifest  the checksum of the binary, so a later run can tell our copies from a foreign file
  5 helper    usr/lib/flip/flip-power-record: the binary under its own name, for --request and --stop callers
  6 publish   the binary replaces usr/sbin/halt and usr/sbin/shutdown atomically (rename over the original)

rollback, in this order: the originals are put back atomically first, then the helper, aliases and
manifest go, then the two diversions are removed and the *.distrib links deleted. The journal under /state is
never touched.

Every regular file it publishes is written whole next to its target, synced, read back and compared, and only
then renamed into place; a failed or short write publishes nothing. If the directory sync AFTER a rename
fails, the file is in place and whole but not confirmed durable: that is reported as "uncertain", status 1,
and running install again confirms it.

This tool installs the request wrappers only. Recording the STOP of a runlevel ("flip-power-record --stop N")
is not installed here: it is called by the device's existing shutdown client and has its own acceptance gate.

Exit status: 0 done (or already so), 1 refused, failed or uncertain (the reason is on stderr), 2 usage."""
import argparse
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys

BINARIES = ("halt", "shutdown")
ALIASES = {"halt": "halt", "reboot": "halt", "poweroff": "halt", "shutdown": "shutdown"}
LINKS = ("reboot", "poweroff")
SBIN = "usr/sbin"
ORIGINALS = "usr/lib/flip/power-original"
HELPER = "usr/lib/flip/flip-power-record"
MANIFEST = "usr/lib/flip/power-original/.wrapper-sha256"
LOCK = "usr/lib/flip/.power-provenance.lock"
STEPS = ("stage", "divert", "alias", "manifest", "helper", "publish")


class Refused(Exception):
    """The tree is not in a state this tool may change."""


class Uncertain(Exception):
    """A change was made and is visible, but could not be confirmed durable."""


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class Tree:
    def __init__(self, root, fail_after=None, fault=None, fault_path=None):
        self.root = Path(os.path.abspath(root))
        self.fail_after = fail_after
        self.fault, self.fault_path, self.fault_calls = fault, fault_path, 0
        self.sbin = self.root / SBIN

    def path(self, relative):
        return self.root / relative

    # ---- safety: nothing on the way to a path may lead out of the root ----
    def real_dir(self, relative, create=False):
        """ROOT/relative as a real directory whose every component is a real directory (never a link)."""
        current = self.root
        for part in Path(relative).parts:
            current = current / part
            if create and not os.path.lexists(current):
                os.mkdir(current, 0o755)
                sync_dir(current.parent)
            info = os.lstat(current) if os.path.lexists(current) else None
            if info is None or not stat.S_ISDIR(info.st_mode):
                raise Refused("%s is not a real directory inside the root" % current.relative_to(self.root))
        return current

    def check_layout(self):
        if not self.root.is_dir() or self.root.is_symlink():
            raise Refused("the root is not a directory")
        self.real_dir(SBIN)
        self.real_dir("var/lib/dpkg")
        legacy = self.root / "sbin"
        if not legacy.is_symlink() or os.readlink(legacy) != "usr/sbin":
            raise Refused("sbin is not the symbolic link to usr/sbin that was inspected")
        if not (self.root / "var/lib/dpkg/diversions").is_file():
            raise Refused("no dpkg diversion database in this root")
        for name in LINKS:
            link = self.sbin / name
            if not link.is_symlink() or os.readlink(link) != "halt":
                raise Refused("usr/sbin/%s is not the symbolic link to halt that was inspected" % name)
        for name in BINARIES:
            info = os.lstat(self.sbin / name) if os.path.lexists(self.sbin / name) else None
            if info is None or not stat.S_ISREG(info.st_mode):
                raise Refused("usr/sbin/%s is not a regular file" % name)

    # ---- dpkg ----
    def divert(self, *arguments):
        return subprocess.run(["dpkg-divert", "--root", str(self.root), *arguments], capture_output=True, text=True)

    def diversion(self, name):
        """None, "ours", or a description of somebody else's diversion of usr/sbin/<name>."""
        target = self.divert("--truename", "/usr/sbin/" + name)
        if target.returncode:
            raise Refused("dpkg-divert cannot read this root's database: %s" % target.stderr.strip())
        truename = target.stdout.strip()
        if truename == "/usr/sbin/" + name:
            return None
        owner = self.divert("--listpackage", "/usr/sbin/" + name).stdout.strip()
        if truename == "/usr/sbin/%s.distrib" % name and owner == "LOCAL":
            return "ours"
        return "%s by %s" % (truename, owner or "?")

    # ---- what is at usr/sbin/<name> ----
    def known_wrappers(self):
        if os.path.lexists(self.path(ORIGINALS)):
            self.real_dir(ORIGINALS)                     # never read (or later write) through a link
        manifest = self.path(MANIFEST)
        if not os.path.lexists(manifest):
            return set()
        info = os.lstat(manifest)
        if not stat.S_ISREG(info.st_mode):
            raise Refused("the wrapper manifest is not a regular file")
        return {line for line in manifest.read_text().split() if len(line) == 64}

    def kind(self, name, wrapper_digests):
        """original: usr/sbin/<name> IS the staged original (or nothing is staged yet);
        wrapper: a binary we published; foreign: neither."""
        target, staged = self.sbin / name, self.sbin / (name + ".distrib")
        info = os.lstat(target)
        if not stat.S_ISREG(info.st_mode):
            return "foreign"
        if os.path.lexists(staged):
            other = os.lstat(staged)
            if not stat.S_ISREG(other.st_mode):
                return "foreign"
            if (other.st_dev, other.st_ino) == (info.st_dev, info.st_ino):
                return "original"
            return "wrapper" if digest(target) in wrapper_digests else "foreign"
        return "foreign" if digest(target) in wrapper_digests else "original"   # a wrapper without its original: not ours to fix

    def step_done(self, step):
        if self.fail_after == step:
            raise RuntimeError("injected failure after step %s" % step)

    def faulty(self, kind, target):
        """Test hook (--fault, --fault-path): is this kind of failure to be simulated for this target?"""
        return self.fault is not None and self.fault.startswith(kind) and self.fault_path in (None, str(target.relative_to(self.root)))

    def write_some(self, fd, data, target):
        """os.write, or what a failing disk would have done instead (test hook)."""
        if self.faulty("write-", target):
            self.fault_calls += 1
            if self.fault == "write-short":
                return os.write(fd, data[:max(1, min(len(data), 4096) // 3)])         # every call writes less than asked
            if self.fault == "write-partial-error":
                if self.fault_calls > 1:
                    raise OSError(5, "injected write error")
                return os.write(fd, data[:len(data) // 2])
            if self.fault == "write-zero":
                return 0 if self.fault_calls > 1 else os.write(fd, data[:len(data) // 2])
            if self.fault == "write-lost":                                             # claims everything, stores less
                return os.write(fd, data[:len(data) // 2]) * 0 + len(data)
            if self.fault == "write-interrupted" and self.fault_calls % 2:
                raise InterruptedError(4, "injected interruption")
        return os.write(fd, data)

    def replace(self, source_bytes, target, mode):
        """Atomic publication of a small file. The whole payload is written next to the target (short and
        interrupted writes continued, no progress is an error), synced, read back and compared; only then is
        it renamed over the target. Any failure before the rename removes the staged file and leaves the
        target exactly as it was."""
        staging = target.parent / (".%s.flip-new" % target.name)
        if os.path.lexists(staging):
            os.unlink(staging)                           # left by an interrupted run of this tool
        try:
            fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
            try:
                view, done = memoryview(source_bytes), 0
                while done < len(view):
                    try:
                        count = self.write_some(fd, view[done:], target)
                    except InterruptedError:
                        continue
                    if count <= 0:
                        raise OSError(errno.EIO, "write made no progress at byte %d of %d" % (done, len(view)), str(staging))
                    done += count
                os.fchmod(fd, mode)
                if self.faulty("sync-file", target):
                    raise OSError(errno.EIO, "injected sync failure", str(staging))
                os.fsync(fd)
            finally:
                os.close(fd)
            info = os.lstat(staging)                     # what a fresh open sees is what will be published
            if not stat.S_ISREG(info.st_mode) or info.st_size != len(source_bytes) or info.st_mode & 0o7777 != mode \
                    or digest(staging) != hashlib.sha256(source_bytes).hexdigest():
                raise OSError(errno.EIO, "the staged file is not the payload", str(staging))
            os.rename(staging, target)
        except BaseException:
            try:
                os.unlink(staging)
            except OSError:
                pass
            raise
        self.sync_published(target)

    def sync_published(self, target):
        """The directory entry of something already in place. A failure here is not a failed publication."""
        try:
            if self.faulty("sync-dir", target):
                raise OSError(errno.EIO, "injected directory sync failure")
            sync_dir(target.parent)
        except OSError as error:
            raise Uncertain("%s was published but its directory could not be synced (%s): it is whole and in place, "
                            "but not confirmed to survive a power loss; run install again" % (target.relative_to(self.root), error.strerror))

    @staticmethod
    def publish_link(target, link):
        """A symbolic link that appears whole: made under a staging name, renamed into place."""
        staging = link.parent / (".%s.flip-new" % link.name)
        if os.path.lexists(staging):
            os.unlink(staging)                           # left by an interrupted run of this tool
        os.symlink(target, staging)
        os.rename(staging, link)

    # ---- install ----
    def install(self, binary):
        self.check_layout()
        payload = Path(binary).read_bytes()
        if len(payload) < 1024 or payload[:4] != b"\x7fELF":
            raise Refused("--binary is not an ELF executable")
        new = hashlib.sha256(payload).hexdigest()
        known = self.known_wrappers() | {new}
        states = {name: self.kind(name, known) for name in BINARIES}
        for name, state in states.items():
            if state == "foreign":
                raise Refused("usr/sbin/%s (or its .distrib) is neither the original nor a wrapper of ours" % name)
            found = self.diversion(name)
            if found not in (None, "ours"):
                raise Refused("usr/sbin/%s is already diverted: %s" % (name, found))
            if state == "wrapper" and found != "ours":
                raise Refused("usr/sbin/%s is a wrapper but its diversion is missing" % name)
        originals = self.path(ORIGINALS)
        for name, target in ALIASES.items():
            alias = originals / name
            if os.path.lexists(alias) and (not alias.is_symlink() or os.readlink(alias) != self.alias_target(target)):
                raise Refused("%s/%s exists and is not our alias" % (ORIGINALS, name))
        helper = self.path(HELPER)
        if os.path.lexists(helper) and (helper.is_symlink() or not helper.is_file() or digest(helper) not in known):
            raise Refused("%s exists and is not ours" % HELPER)

        # 1 stage: the original under a second name, the same file. Nothing is callable differently yet.
        for name in BINARIES:
            staged = self.sbin / (name + ".distrib")
            if not os.path.lexists(staged):
                os.link(self.sbin / name, staged)
        sync_dir(self.sbin)
        self.step_done("stage")
        # 2 divert: from now on a package upgrade writes its new binary to *.distrib.
        for name in BINARIES:
            if self.diversion(name) is None:
                done = self.divert("--local", "--no-rename", "--divert", "/usr/sbin/%s.distrib" % name, "--add", "/usr/sbin/" + name)
                if done.returncode:
                    raise Refused("dpkg-divert refused: %s" % done.stderr.strip())
        self.step_done("divert")
        # 3 alias: what the wrapper will execute. Relative, so they stay inside whatever root they are in.
        self.real_dir(ORIGINALS, create=True)
        for name, target in ALIASES.items():
            alias = originals / name
            if not os.path.lexists(alias):
                self.publish_link(self.alias_target(target), alias)
        sync_dir(originals)
        self.step_done("alias")
        # 4 manifest BEFORE any copy of the binary appears, so an interrupted run is recognised as ours.
        self.replace(("".join(sorted(line + "\n" for line in known))).encode(), self.path(MANIFEST), 0o644)
        self.step_done("manifest")
        # 5 helper: the fixed path for callers that record without wrapping a command.
        if not os.path.lexists(helper) or digest(helper) != new:
            self.replace(payload, helper, 0o755)
        else:
            self.sync_published(helper)                  # in place already: confirm it, a previous run may not have
        self.step_done("helper")
        # 6 publish: one rename per command; the path always names a working program.
        for name in BINARIES:
            if digest(self.sbin / name) != new:
                self.replace(payload, self.sbin / name, 0o755)
            else:
                self.sync_published(self.sbin / name)
        self.step_done("publish")

    @staticmethod
    def alias_target(binary):
        return "../../../sbin/%s.distrib" % binary        # from usr/lib/flip/power-original: ../../../ is usr

    # ---- rollback ----
    def rollback(self):
        self.check_layout()
        known = self.known_wrappers()
        states = {name: self.kind(name, known) for name in BINARIES}
        for name, state in states.items():
            if state == "foreign":
                raise Refused("usr/sbin/%s (or its .distrib) is neither the original nor a wrapper of ours" % name)
            found = self.diversion(name)
            if found not in (None, "ours"):
                raise Refused("usr/sbin/%s is diverted by somebody else: %s" % (name, found))
        # 1 the originals become callable under their own names again, atomically, before anything else goes.
        for name in BINARIES:
            if states[name] == "wrapper":
                staging = self.sbin / (".%s.flip-new" % name)
                if os.path.lexists(staging):
                    os.unlink(staging)
                os.link(self.sbin / (name + ".distrib"), staging)
                os.rename(staging, self.sbin / name)
        sync_dir(self.sbin)
        self.step_done("restore")
        # 2 the helper, the aliases and the manifest. A stop caller that finds no helper must tolerate that.
        helper = self.path(HELPER)
        if os.path.lexists(helper) and not helper.is_symlink() and digest(helper) in known:
            os.unlink(helper)
        originals = self.path(ORIGINALS)
        if originals.is_dir() and not originals.is_symlink():
            for name, target in ALIASES.items():
                alias = originals / name
                if alias.is_symlink() and os.readlink(alias) == self.alias_target(target):
                    os.unlink(alias)
            self.step_done("unalias")
            manifest = self.path(MANIFEST)
            if os.path.lexists(manifest) and not manifest.is_symlink():
                os.unlink(manifest)
            if not any(originals.iterdir()):
                os.rmdir(originals)
        self.step_done("clean")
        # 3 the diversions, then the second names of the originals.
        for name in BINARIES:
            if self.diversion(name) == "ours":
                done = self.divert("--local", "--no-rename", "--remove", "/usr/sbin/" + name)
                if done.returncode:
                    raise Refused("dpkg-divert refused: %s" % done.stderr.strip())
        self.step_done("undivert")
        for name in BINARIES:
            staged = self.sbin / (name + ".distrib")
            if os.path.lexists(staged) and self.kind(name, set()) == "original":
                os.unlink(staged)
        for directory, names in ((SBIN, BINARIES), ("usr/lib/flip", ("flip-power-record",))):
            for name in names:                           # staging names of this tool, left only by a killed run
                leftover = self.path(directory) / (".%s.flip-new" % name)
                if os.path.lexists(leftover):
                    os.unlink(leftover)
        sync_dir(self.sbin)
        self.step_done("unstage")

    # ---- status: read-only, runs nothing from the tree ----
    def status(self):
        self.check_layout()
        known = self.known_wrappers()
        lines, complete = [], True
        for name in BINARIES:
            state, found = self.kind(name, known), self.diversion(name)
            lines.append("usr/sbin/%s: %s, diversion %s" % (name, state, found or "none"))
            complete &= state == "wrapper" and found == "ours"
        originals = self.path(ORIGINALS)
        for name, target in ALIASES.items():
            alias = originals / name
            good = alias.is_symlink() and os.readlink(alias) == self.alias_target(target) and (originals / os.readlink(alias)).is_file()
            lines.append("%s/%s: %s" % (ORIGINALS, name, "ok" if good else "missing or wrong"))
            complete &= good
        helper = self.path(HELPER)
        good = helper.is_file() and not helper.is_symlink() and digest(helper) in known
        lines.append("%s: %s" % (HELPER, "ok" if good else "missing or wrong")); complete &= good
        return complete, lines


def main(argv):
    parser = argparse.ArgumentParser(description="Shutdown provenance wrapper: install, status, rollback, inside one root.")
    parser.add_argument("action", choices=("install", "status", "rollback"))
    parser.add_argument("--root", required=True)
    parser.add_argument("--binary")
    parser.add_argument("--allow-live-root", action="store_true", help="accept --root / (never used by the tests)")
    parser.add_argument("--fault", choices=("write-short", "write-partial-error", "write-zero", "write-lost", "write-interrupted", "sync-file", "sync-dir"), help="test hook: simulate this failure")
    parser.add_argument("--fault-path", help="test hook: only for this path, relative to the root")
    parser.add_argument("--fail-after", choices=STEPS + ("restore", "unalias", "clean", "undivert", "unstage"), help="test hook: stop after this step")
    try:
        options = parser.parse_args(argv)
    except SystemExit as stop:
        return 2 if stop.code else 0
    if options.action == "install" and not options.binary:
        print("install needs --binary", file=sys.stderr)
        return 2
    if os.path.abspath(options.root) == "/" and not options.allow_live_root:
        print("refused: --root / needs --allow-live-root", file=sys.stderr)
        return 1
    tree = Tree(options.root, options.fail_after, options.fault, options.fault_path)
    try:
        tree.check_layout()
        if options.action == "status" and not os.path.lexists(tree.path("usr/lib/flip")):
            complete, lines = tree.status()              # nothing of ours can be there; read-only, no lock file made
            print("\n".join(lines)); print("request wrappers not (completely) installed")
            print("stop recording: not part of this tool, not checked")
            return 1
        tree.real_dir("usr/lib", create=False)
        lock_dir = tree.real_dir("usr/lib/flip", create=options.action != "status")
        lock = os.open(lock_dir / Path(LOCK).name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Refused("another installer run holds the lock")
            if options.action == "install":
                tree.install(options.binary)
            elif options.action == "rollback":
                tree.rollback()
            else:
                complete, lines = tree.status()
                print("\n".join(lines))
                print("request wrappers installed" if complete else "request wrappers not (completely) installed")
                print("stop recording: not part of this tool, not checked")
                return 0 if complete else 1
        finally:
            os.close(lock)
    except Refused as reason:
        print("refused: %s" % reason, file=sys.stderr)
        return 1
    except Uncertain as doubt:
        print("uncertain: %s" % doubt, file=sys.stderr)
        return 1
    except (OSError, RuntimeError) as error:
        print("failed: %s" % error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
