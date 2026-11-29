#!/usr/bin/env python3
"""Refresh stock thermal helpers, dlopen libraries and dependency closure offline."""
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
# build/extract-android-rt.sh points these at its stage and at the partitions of the super it extracts from.
RT = Path(os.environ.get('FLIP_ANDROID_RT', ROOT / 'build/android-rt'))
VENDOR = Path(os.environ.get('FLIP_STOCK_VENDOR', ROOT / 'stock/vendor/vendor.img'))
SYSTEM = Path(os.environ.get('FLIP_STOCK_SYSTEM', ROOT / 'stock/system/system.img'))


def dump(image, source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    # debugfs can report a missing source while returning exit0. Never mistake
    # an older destination for a successful extraction.
    with tempfile.TemporaryDirectory(prefix='thermal-', dir=target.parent) as tmp:
        staged = Path(tmp) / 'object'
        subprocess.run(['debugfs', '-R', f'dump {source} {staged}', str(image)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        if not staged.exists() or not staged.stat().st_size:
            return False
        staged.replace(target)
        return True


def main():
    pending = []
    for source, destination in (
            ('/bin/thermal', 'vendor/bin/thermal'),                   # modem RF temperature bridge (rild-oem)
            ('/bin/thermal_manager', 'vendor/bin/thermal_manager'),
            ('/bin/thermalloadalgod', 'vendor/bin/thermalloadalgod'),
            ('/lib/libmtcloader.so', 'vendor/lib/libmtcloader.so'),
            ('/lib/libthermalalgo.so', 'vendor/lib/libthermalalgo.so'),
            ('/etc/.tp/thermal.conf', 'vendor/etc/.tp/thermal.conf')):
        target = RT / destination
        if not dump(VENDOR, source, target):
            raise SystemExit(f'Missing stock thermal component: {source}')
        if '/bin/' in destination:
            target.chmod(0o755)
        if target.read_bytes()[:4] == b'\x7fELF':
            pending.append(target)
    seen = set()
    while pending:
        needed = re.findall(r'\(NEEDED\).*?\[(.*?)\]', subprocess.check_output(
            ['readelf', '-d', str(pending.pop())], text=True))
        for name in needed:
            if name in seen:
                continue
            seen.add(name)
            found = next((RT / directory / name for directory in
                          ('vendor/lib', 'system/lib')
                          if (RT / directory / name).is_file()), None)
            if found is None:
                for image, source, target in (
                        (VENDOR, '/lib/' + name, RT / 'vendor/lib' / name),
                        (SYSTEM, '/system/lib/' + name, RT / 'system/lib' / name)):
                    if dump(image, source, target):
                        found = target
                        break
            if found is None:
                raise SystemExit(f'Missing stock thermal dependency: {name}')
            pending.append(found)
    print(f'Extracted thermal helpers/policy and checked {len(seen)} dependencies')


if __name__ == '__main__':
    main()
