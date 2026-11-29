#!/usr/bin/env python3
"""Extract the phone's audio HAL/config/dependency closure; no firmware writes."""
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
# build/extract-android-rt.sh points these at its stage and at the partitions of the super it extracts from.
RT = Path(os.environ.get("FLIP_ANDROID_RT", ROOT / "build/android-rt"))
VENDOR = Path(os.environ.get("FLIP_STOCK_VENDOR", ROOT / "stock/vendor/vendor.img"))
SYSTEM = Path(os.environ.get("FLIP_STOCK_SYSTEM", ROOT / "stock/system/system.img"))


def dump(image, source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["debugfs", "-R", f"dump {source} {target}", str(image)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return target.exists() and target.stat().st_size > 0


hal = RT / "vendor/lib/hw/audio.primary.mt6739.so"
if not dump(VENDOR, "/lib/hw/audio.primary.mt6739.so", hal):
    raise SystemExit("stock audio HAL missing")
for name in ("audio_device.xml", "audio_em.xml", "audio_policy_configuration.xml",
             "audio_policy_volumes.xml", "default_volume_tables.xml", "aurisys_config.xml"):
    dump(VENDOR, "/etc/" + name, RT / "vendor/etc" / name)
for name in ("audio_param", "aurisys_param"):
    subprocess.run(["debugfs", "-R", f"rdump /etc/{name} {RT / 'vendor/etc'}", str(VENDOR)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
subprocess.run(["debugfs", "-R", f"rdump /system/apex/com.android.i18n {RT / 'apex'}", str(SYSTEM)],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

alias = RT / "system/vendor"
if not alias.exists():
    alias.symlink_to("../vendor", target_is_directory=True)
pending, visited = [hal], set()
# These are loaded with dlopen by the stock HAL, so ELF NEEDED misses them.
# The parameter API is called through function pointers during first playback.
for name in ("libaudiocustparam_vendor.so", "libaudio_param_parser-vnd.so",
             "libspeech_enh_lib.so", "libaudiocompensationfilter_vendor.so",
             "libaudiocomponentengine_vendor.so", "libaudiofmtconv.so",
             "libcvsd_mtk.so", "libmsbc_mtk.so", "libbluetooth_mtk_pure.so", "libxml2.so"):
    target = RT / "vendor/lib" / name
    if not dump(VENDOR, "/lib/" + name, target):
        target = RT / "system/lib" / name
        if not dump(SYSTEM, "/system/lib/" + name, target):
            raise SystemExit(f"Missing dynamically loaded audio dependency: {name}")
    pending.append(target)
for source in re.findall(r'\blib_path="(/vendor/lib/[^"\s]+)"',
                         (RT / "vendor/etc/aurisys_config.xml").read_text()):
    target = RT / source.lstrip("/")
    if not dump(VENDOR, source.removeprefix("/vendor"), target):
        raise SystemExit(f"Missing configured audio effect: {source}")
    pending.append(target)
while pending:
    library = pending.pop()
    needed = re.findall(r"\(NEEDED\).*?\[(.*?)\]", subprocess.check_output(
        ["readelf", "-d", str(library)], text=True))
    for name in needed:
        if name in visited:
            continue
        visited.add(name)
        existing = [RT / directory / name for directory in
                    ("vendor/lib", "apex/com.android.vndk.current/lib", "system/lib")]
        found = next((p for p in existing if p.exists() and p.stat().st_size), None)
        if found is None:
            for image, source, destination in (
                    (VENDOR, "/lib/" + name, RT / "vendor/lib" / name),
                    (SYSTEM, "/system/lib/" + name, RT / "system/lib" / name),
                    (SYSTEM, "/system/apex/com.android.art.release/lib/" + name, RT / "system/lib" / name)):
                if dump(image, source, destination):
                    found = destination
                    break
        if found is None:
            raise SystemExit(f"Missing stock audio dependency: {name}")
        pending.append(found)
print(f"Extracted audio HAL/config and checked {len(visited)} dependencies")
