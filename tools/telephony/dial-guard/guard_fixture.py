"""Shared fixture for the dial-guard tests: the sources without and with the guard, and the builds.

Source tree, in this order: --tree PATH on the test's command line, $FLIP_DIAL_GUARD_TREE, else this repository.
Both sides are built from the same copy of that tree's sources: "a" (before) with FLIP_DIAL_GUARD_TEST_UNGUARDED,
which compiles the guard out of flip-rild and flip-modemd and nothing else (dial_guard.h), "b" (after) as shipped.
So "a" is the current adapters without the guard, never an older revision or a diff that stops applying.
$FLIP_DIAL_GUARD_PREPARED=<dir with a/ and b/> uses ready copies as they are (the mutation runner mutates b only).
Nothing is written into the source tree; synthetic numbers only; host only, no phone.
"""
import atexit
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
UNGUARDED = "-DFLIP_DIAL_GUARD_TEST_UNGUARDED"     # side "a": the guard compiled out (dial_guard.h)
HELPERS = ["tools/telephony/signal/signal_level.c", "tools/telephony/signal/data_registration.c",
           "tools/telephony/sar/wifi_sar.c"]
COPIED = ["build/tools", "tools/telephony", "tools/platform/atomic-file", "tools/platform/settings",
          "build/rootfs-overlay/usr/local/sbin/flip-call", "build/rootfs-overlay/usr/local/lib/flip"]
STRICT = ["-O2", "-Wall", "-Wextra", "-Werror"]


def take_tree_argument():
    """Remove '--tree PATH' from sys.argv (before unittest sees it) and export it."""
    if "--tree" in sys.argv:
        index = sys.argv.index("--tree")
        os.environ["FLIP_DIAL_GUARD_TREE"] = str(Path(sys.argv[index + 1]).resolve())
        del sys.argv[index:index + 2]


def _copy(source, destination):
    for relative in COPIED:
        origin, target = source / relative, destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if origin.is_dir():
            shutil.copytree(origin, target, ignore=shutil.ignore_patterns("__pycache__", "*.so", "*.o", "*.pyc"))
        else:
            shutil.copy2(origin, target)


def source_tree():
    """The tree under test (prepared copies are made from this repository)."""
    return Path(os.environ.get("FLIP_DIAL_GUARD_TREE") or HERE.parents[2])


def under_test(relative):
    """RELATIVE in the sources under test: side b of $FLIP_DIAL_GUARD_PREPARED, else the tree under test."""
    prepared = os.environ.get("FLIP_DIAL_GUARD_PREPARED")
    return (Path(prepared) / "b" if prepared else source_tree()) / relative


class Trees:
    """a = before the guard, b = with the guard. Builds are cached per process."""

    def __init__(self):
        self._temporary = None
        prepared = os.environ.get("FLIP_DIAL_GUARD_PREPARED")
        if prepared:
            self.root = Path(prepared)
        else:
            self._temporary = tempfile.TemporaryDirectory(prefix="dial-guard-trees-")
            self.root = Path(self._temporary.name)
            source = source_tree()
            if not (source / "build/tools/rild-dial-guard.h").exists():
                raise RuntimeError(f"{source}: the dial guard is not in this tree (build/tools/rild-dial-guard.h)")
            for side in ("a", "b"):
                _copy(source, self.root / side)
        self.a, self.b = self.root / "a", self.root / "b"
        self.out = Path(tempfile.mkdtemp(prefix="dial-guard-out-"))
        self._built = {}
        atexit.register(self.cleanup)                # also when a build fails before tearDownModule

    def cleanup(self):
        shutil.rmtree(self.out, ignore_errors=True)
        if self._temporary:
            self._temporary.cleanup()

    def _build(self, key, command):
        if key not in self._built:
            subprocess.run(command, check=True)
            self._built[key] = command[command.index("-o") + 1]
        return Path(self._built[key])

    @staticmethod
    def _switch(side):
        return [UNGUARDED] if side == "a" else []

    def rild(self, side):
        """Host fake-RIL adapter with the request recorder (guard_record.c)."""
        tree = self.a if side == "a" else self.b
        binary = self.out / f"rild-{side}"
        return self._build(("rild", side), ["cc", "-DFLIP_RILD_HOST_TEST", *self._switch(side), *STRICT, "-pthread",
                                             "-I", str(tree / "build/tools"), "-o", str(binary),
                                             str(HERE / "guard_record.c"), *[str(tree / h) for h in HELPERS]])

    def modemd(self, side, guard_path):
        tree = self.a if side == "a" else self.b
        binary = self.out / f"modemd-{side}"
        return self._build(("modemd", side), ["cc", "-DFLIP_MODEMD_HOST_TEST", *self._switch(side), *STRICT,
                                               f'-DFLIP_DIAL_GUARD_PATH="{guard_path}"',
                                               f"-DFLIP_DIAL_GUARD_OWNER={os.geteuid()}", "-o", str(binary),
                                               str(tree / "build/tools/flip-modemd.c")])

    def unit(self):
        tree = self.b / "tools/telephony/dial-guard"
        binary = self.out / "unit"
        return self._build(("unit",), ["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", *STRICT,
                                       "-o", str(binary), str(tree / "test_dial_guard.c"), str(tree / "dial_guard.c")])


def policy_text(calls=(), texts=()):
    return "flip-dial-guard 1\n" + "".join(f"call {n}\n" for n in calls) + "".join(f"sms {n}\n" for n in texts) + "end\n"


def write_policy(path, text, mode=0o644):
    path = Path(path)
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(text)
    os.chmod(temporary, mode)
    os.replace(temporary, path)


def submit_pdu(number):
    """(TPDU length, hex with an empty SMSC) exactly as flip-sms builds a one-part GSM text."""
    digits = number.lstrip("+")
    padded = digits + ("F" if len(digits) % 2 else "")
    address = "".join(padded[i + 1] + padded[i] for i in range(0, len(padded), 2))
    tpdu = f"2100{len(digits):02X}{'91' if number.startswith('+') else '81'}{address}000005C8329BFD06"
    return len(tpdu) // 2, "00" + tpdu
