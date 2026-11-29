#!/usr/bin/python3 -B
"""Does a fresh clone build the very files this checkout built (and deployed)?

    tools/acceptance/fresh-clone-build/check.py [--keep]

Clones the committed tree into a temporary folder and runs its build/build-native.sh, the very script build-all.sh
and flip-deploy.sh run: the interface (build/gui, with the pinned LVGL), every one-command tool, and (with the
extracted stock runtime and the pinned bionic headers copied in as inputs) the libraries built against bionic.
Each result is compared, byte for byte, with the same file of this checkout. With tools/acceptance/phone-drift (this checkout's build equals the phone) that makes the chain
"fresh clone = this build = the phone".

FAIL names every file that differs (2026-11-20: the interface did, because its Makefile linked the toolkit's
objects in the directory's own order). Refuses to judge while tracked build inputs have uncommitted changes: the
clone would not hold them. Not covered (they need the stock images, root or hours): the Debian root, the extraction
of the Android runtime tree, the Bluetooth kernel modules, the media helper, flipterm, the boot images; those are
covered by tools/acceptance/fresh-release-image as far as it goes.
"""
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
COMPILE = re.compile(r"^arm-linux-gnueabihf-gcc .* -o (tools/[A-Za-z0-9_.-]+) ")
RUNTIME = ("tools/libflip-rild.so", "tools/libflip-audiod.so", "tools/libflip-bt-chip.so", "tools/libflip-hwservice.so",
           "tools/flip-camera", "tools/libflip-camera-probe.so", "android-rt/system/lib/libpropshim.so")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tool_outputs():
    """What build-native.sh's one-line compiles write, relative to build/."""
    lines = (ROOT / "build/build-native.sh").read_text().splitlines()
    return [match.group(1) for match in map(COMPILE.match, lines) if match]


def main(argv):
    keep = "--keep" in argv
    if not shutil.which("arm-linux-gnueabihf-gcc"):
        print("SKIP  no ARM cross compiler on this host")
        return 0
    dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no", "--", "build", "tools"],
                           capture_output=True, text=True, check=True).stdout.strip()
    if dirty:
        print("FAIL  tracked build inputs have uncommitted changes; commit first:")
        print("\n".join("      " + line for line in dirty.splitlines()[:10]))
        return 1
    work = Path(tempfile.mkdtemp(prefix="fresh-clone-build-"))
    failed, checked = [], 0
    try:
        clone = work / "clone"
        subprocess.run(["git", "clone", "-q", str(ROOT), str(clone)], check=True)
        build = clone / "build"
        if (ROOT / "build/gui/lvgl").is_dir():
            # the pinned release fetch-lvgl.sh downloads and checks: a copy saves the download
            shutil.copytree(ROOT / "build/gui/lvgl", build / "gui/lvgl", symlinks=True)
        outputs = ["gui/flip-ui"] + tool_outputs()
        stages = [("tools", outputs)]
        runtime = ROOT / "build/android-rt"
        if runtime.is_dir() and (ROOT / "build/dl/bionic-headers").is_dir():
            # the extracted stock runtime and the pinned bionic headers are inputs, not products: copied in
            shutil.copytree(runtime, build / "android-rt", symlinks=True)
            (build / "android-rt/system/lib/libpropshim.so").unlink(missing_ok=True)    # a product: built below
            (build / "dl").mkdir(exist_ok=True)
            shutil.copytree(ROOT / "build/dl/bionic-headers", build / "dl/bionic-headers", symlinks=True)
            stages.append(("runtime", list(RUNTIME)))
        else:
            print("  -   runtime libraries: no extracted runtime or bionic headers here, not compared")
        for stage, names in stages:
            done = subprocess.run([str(build / "build-native.sh"), stage], capture_output=True, text=True)
            if done.returncode:
                failed.append(stage); print(f"FAIL  build-native.sh {stage} fails in the fresh clone: {(done.stderr or done.stdout).strip().splitlines()[-1][:160]}")
                continue
            for output in names:
                mine, fresh = ROOT / "build" / output, build / output
                if not fresh.is_file():
                    failed.append(output); print(f"FAIL  {output}: the fresh clone does not build it")
                elif not mine.is_file():
                    print(f"  -   {output}: not built in this checkout, nothing to compare")
                elif sha(mine) != sha(fresh):
                    failed.append(output); print(f"FAIL  {output}: differs from this checkout's build")
                else:
                    checked += 1; print(f"  ok  {output}  {sha(fresh)[:12]}")
    finally:
        if keep:
            print(f"kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    print(f"{'FAIL' if failed else 'PASS'}  fresh clone of {head}: {checked} files identical, {len(failed)} not")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
