#!/usr/bin/env python3
"""Add stock radio binaries and their library closure to android-rt.

build/extract-android-rt.sh runs it into its stage; on its own it refreshes build/android-rt
in place. Uses locally backed-up partition images only; proprietary outputs remain ignored. Frozen VNDK libraries are kept separate
from platform libraries so radio experiments can choose the correct ABI.
"""
import os
from pathlib import Path
import re
import subprocess

BUILD = Path(__file__).resolve().parent
# build/extract-android-rt.sh points these at its stage and at the partitions of the super it extracts from.
ROOT = Path(os.environ.get("FLIP_ANDROID_RT", BUILD / "android-rt"))
SYSTEM = Path(os.environ.get("FLIP_STOCK_SYSTEM", BUILD.parent / "stock/system/system.img"))
VENDOR = Path(os.environ.get("FLIP_STOCK_VENDOR", BUILD.parent / "stock/vendor/vendor.img"))
VNDK = "apex/com.android.vndk.current/lib"


def extract(image, source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".extract")
    temporary.unlink(missing_ok=True)
    subprocess.run(["debugfs", "-R", f"dump {source} {temporary}", str(image)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    if not temporary.exists() or not temporary.stat().st_size:
        temporary.unlink(missing_ok=True)
        return False
    temporary.replace(destination)
    return True


def dependencies(path):
    output = subprocess.check_output(["readelf", "-d", str(path)], text=True)
    return re.findall(r"Shared library: \[(.*?)\]", output)


def resolve(todo, platform=False):
    seen = set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        if (ROOT / "apex/com.android.runtime/lib/bionic" / name).exists():
            continue
        locations = ((VENDOR, "/lib/", "vendor/lib"),
                     (SYSTEM, "/system/" + VNDK + "/", VNDK),
                     (SYSTEM, "/system/lib/", "system/lib"))
        if platform:
            locations = (locations[2], locations[0])
        for image, source, target in locations:
            destination = ROOT / target / name
            if extract(image, source + name, destination):
                todo.update(dependencies(destination))
                break
        else:
            raise SystemExit("Missing radio dependency: " + name)
    return len(seen)


def main():
    if not (ROOT / "apex/com.android.runtime/lib/bionic/libc.so").exists():
        raise SystemExit("Extract the base Android runtime first")
    binaries = ("hw/mtkfusionrild", "gsm0710muxd", "muxreport", "vndservicemanager",
                "volte_md_status", "volte_imsm_93", "volte_stack", "volte_ua", "volte_imcb")
    todo = set()
    for binary in binaries:
        destination = ROOT / "vendor/bin" / binary
        if not extract(VENDOR, "/bin/" + binary, destination):
            raise SystemExit("Missing stock binary: " + binary)
        destination.chmod(0o755)
        todo.update(dependencies(destination))
    # These implementations are loaded with dlopen rather than DT_NEEDED.
    todo.update(("libmtk-ril.so", "libmtk-rilop.so", "libutils.so"))
    count = resolve(todo)
    todo = set()
    for binary in ("hwservicemanager", "servicemanager"):
        destination = ROOT / "system/bin" / binary
        if not extract(SYSTEM, "/system/bin/" + binary, destination):
            raise SystemExit("Missing platform service manager: " + binary)
        destination.chmod(0o755)
        todo.update(dependencies(destination))
    count += resolve(todo, platform=True)
    for side, image, prefix, names in (
        ("system", SYSTEM, "/system/", ("plat_hwservice_contexts", "plat_service_contexts")),
        ("vendor", VENDOR, "/", ("vendor_hwservice_contexts", "vendor_service_contexts", "vndservice_contexts")),
    ):
        for name in names:
            relative = "etc/selinux/" + name
            if not extract(image, prefix + relative, ROOT / side / relative):
                raise SystemExit("Missing service context file: " + name)
        relative = "etc/vintf/manifest.xml"
        if not extract(image, prefix + relative, ROOT / side / relative):
            raise SystemExit("Missing VINTF manifest: " + side)
    print(f"Extracted radio/service managers and resolved {count} library dependencies")


if __name__ == "__main__":
    main()
