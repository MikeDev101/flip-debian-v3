"""Source trees for the airplane-mode tests.

FLIP_FLIGHT_TREE=PATH tests that tree (run_mutations.py passes mutated copies); without it, this repository.
export() makes a private copy of a commit's tracked files. Nothing is ever written into the repository."""
import atexit
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PATHS = ("build/tools", "build/rootfs-overlay", "tools/telephony", "tools/platform", "tests")
_made = {}


def export(revision="HEAD"):
    """A private copy of REVISION (only the paths the tests need)."""
    key = revision
    if key in _made:
        return _made[key]
    work = Path(tempfile.mkdtemp(prefix="flight-tree-", dir=os.environ.get("FLIP_FLIGHT_TMP")))
    atexit.register(shutil.rmtree, work, True)
    archive = subprocess.run(["git", "-C", str(REPO), "archive", revision, *PATHS], check=True, capture_output=True)
    subprocess.run(["tar", "-x", "-C", str(work)], input=archive.stdout, check=True)
    _made[key] = work
    return work


def tree():
    chosen = os.environ.get("FLIP_FLIGHT_TREE")
    return Path(chosen).resolve() if chosen else REPO


def build_rild(source_tree, output):
    """The adapter's host build exactly as tests/test_rild.py makes it."""
    subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-pthread",
                    "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined", "-o", str(output),
                    str(source_tree / "build/tools/flip-rild.c"),
                    str(source_tree / "tools/telephony/signal/signal_level.c"),
                    str(source_tree / "tools/telephony/signal/data_registration.c"),
                    str(source_tree / "tools/telephony/sar/wifi_sar.c")], check=True)
