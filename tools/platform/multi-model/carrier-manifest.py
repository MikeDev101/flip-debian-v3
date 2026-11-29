#!/usr/bin/env python3
"""Manifest of the carrier data inside one stock `super` image, for the all-models union check (README §4).

    carrier-manifest.py SUPER WORKDIR > manifest.json

Reads SUPER through tools/lpsuper.py (LP metadata, any layout), pulls only the carrier tables the phone uses into
WORKDIR/files/ (private, outside Git: stock data), deletes the partition images again, and prints a JSON manifest:
sha256 + size of every file, the operator map of CarrierExpress.apk (via aapt) and the USP pack list. Nothing here
reads per-device partitions. Requires debugfs and aapt.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
import lpsuper  # noqa: E402

# (partition, directory in that image, file-name pattern)  -- the tables our stack consumes (docs/audit/E-carrier-data.md)
WANT = [
    ("system", "/system/usp", r".*"),
    ("product", "/etc", r"apns-conf\.xml|plmn-list\.conf|cdma_call_conf\.xml"),
    ("vendor", "/etc", r"ecc_list.*\.xml|vendor-apns-conf\.xml|.*spn-conf.*\.xml"),
]
APKS = {  # apk path in the system image -> what we take from it
    "/system/priv-app/CarrierExpress/CarrierExpress.apk": "operator_map_list",
    "/system/system_ext/priv-app/MtkCarrierConfig/MtkCarrierConfig.apk": "carrier_config_assets",
}


def debugfs(image, request):
    return subprocess.run(["debugfs", "-R", request, str(image)], capture_output=True, text=True).stdout


def listdir(image, directory):
    names = []
    for line in debugfs(image, f"ls -p {directory}").splitlines():
        parts = line.strip().strip("/").split("/")      # inode/mode/uid/gid/name/size
        if len(parts) >= 5 and parts[1].startswith("10"):        # regular files only (mode 10xxxx)
            names.append(parts[4])
    return names


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main(super_path, work):
    work = Path(work)
    files = work / "files"
    files.mkdir(parents=True, exist_ok=True)
    images = {}
    manifest = {"files": {}, "operator_map": None, "carrier_config_assets": {}}
    try:
        for part in ("system", "vendor", "product"):
            images[part] = work / f"{part}.img"
            lpsuper.extract(super_path, part, str(images[part]))
        for part, directory, pattern in WANT:
            for name in sorted(listdir(images[part], directory)):
                if not re.fullmatch(pattern, name):
                    continue
                out = files / part / directory.strip("/").replace("/", "_") / name
                out.parent.mkdir(parents=True, exist_ok=True)
                debugfs(images[part], f"dump {directory}/{name} {out}")
                manifest["files"][f"{part}:{directory}/{name}"] = {"sha256": sha(out), "bytes": out.stat().st_size}
        for apk_path, what in APKS.items():
            out = files / "apk" / Path(apk_path).name
            out.parent.mkdir(parents=True, exist_ok=True)
            debugfs(images["system"], f"dump {apk_path} {out}")
            if not out.exists() or not out.stat().st_size:
                manifest[what if what != "operator_map_list" else "operator_map"] = "missing"
                continue
            if what == "operator_map_list":
                text = subprocess.run(["aapt", "dump", "--values", "resources", str(out)],
                                      capture_output=True, text=True).stdout
                bag = text.split("array/operator_map_list: <bag>", 1)
                rows = re.findall(r'^\s+#\d+ \(Key=0x[0-9a-f]+\): \(string8\) "([^"]*)"$',
                                  bag[1].split("resource 0x", 1)[0], re.M) if len(bag) > 1 else []
                if not rows:
                    raise SystemExit(f"{apk_path}: array operator_map_list not found")
                manifest["operator_map"] = {"rows": len(rows), "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest()}
                (files / "operator_map_list.txt").write_text("\n".join(rows) + "\n")
            else:
                with zipfile.ZipFile(out) as z:
                    for n in sorted(z.namelist()):
                        if n.startswith("assets/carrier_config_") and n.endswith(".xml"):
                            data = z.read(n)
                            manifest["carrier_config_assets"][n[7:]] = hashlib.sha256(data).hexdigest()
                            target = files / "carrier_config" / n[7:]
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(data)
    finally:
        for image in images.values():
            if image.exists():
                image.unlink()
    json.dump(manifest, sys.stdout, indent=1, sort_keys=True)
    print()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
