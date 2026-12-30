#!/usr/bin/env python3
"""Install this phone's own Wi-Fi and Bluetooth NVRAM (factory addresses + radio settings) from its stock nvdata backup.

With --output the records go to a folder of this computer instead, for the image (VORTEX_PHONE_NVRAM of build-rootfs.sh).
The backup is only read. The records identify the phone: they are never printed, logged or put in Git.
"""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

ADB = ['adb', '-s', 'VORTEXV3-DIAG']
DUMP = Path.home() / 'Documents/VORTEXV3_LINUX/firmware/v3-magisk-full-dump'
SOURCE = '/APCFG/APRDEB'
REMOTE = '/etc/firmware/nvram'
# Record: file size (data + 0xaa marker + checksum), offset of the address, and an address that means "not set".
RECORDS = {'WIFI': (1026, 4, None),
           'BT_Addr': (440, 0, bytes.fromhex('000046000001'))}


def checksum(data):
    """MediaTek NVRAM checksum: add at even offsets, XOR at odd ones."""
    value = 0
    for index, byte in enumerate(data):
        value = value ^ byte if index % 2 else (value + byte) & 0xff
    return value


def verify(image, sums):
    expected = next((line.split()[0] for line in sums.read_text().splitlines()
                     if line.split()[-1].lstrip('*./') == image.name), None)
    with image.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise SystemExit(f'{image.name} does not match {sums.name}: not used')


def extract(image, name):
    size, offset, default = RECORDS[name]
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / name
        subprocess.run(['/sbin/debugfs', '-R', f'dump {SOURCE}/{name} {target}', str(image)],
                       check=True, capture_output=True)
        data = target.read_bytes() if target.exists() else b''
    if len(data) != size or data[-2] != 0xaa or data[-1] != checksum(data[:-2]):
        raise SystemExit(f'{SOURCE}/{name}: wrong size or checksum: not used')
    address = data[offset:offset + 6]
    if not any(address) or address[0] & 1 or address == default:
        raise SystemExit(f'{SOURCE}/{name}: no valid address: not used')
    return data


def shell(command, **kwargs):
    return subprocess.run(ADB + ['shell', command], check=True, capture_output=True, timeout=20, **kwargs).stdout


def install(name, record):
    with tempfile.NamedTemporaryFile() as local:
        local.write(record)
        local.flush()
        subprocess.run(ADB + ['push', local.name, f'{REMOTE}/{name}.new'], check=True, capture_output=True, timeout=20)
    digest = shell(f'cd {REMOTE} && chown root:root {name}.new && chmod 600 {name}.new && sha256sum {name}.new')
    if digest.split()[0].decode() != hashlib.sha256(record).hexdigest():
        raise SystemExit(f'{name}: the copy on the phone does not match: not installed')
    shell(f'cd {REMOTE} && mv {name}.new {name} && sync')
    print(f'Installed {REMOTE}/{name} ({len(record)} bytes, checksum valid, address not shown)')


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--dump', type=Path, default=DUMP, help='folder with nvdata.img and SHA256SUMS')
parser.add_argument('--output', type=Path, help='write the records to this folder; no phone is touched')
args = parser.parse_args()
nvdata = args.dump / 'nvdata.img'
verify(nvdata, args.dump / 'SHA256SUMS')
records = {name: extract(nvdata, name) for name in RECORDS}  # both must be good before anything is written
if args.output:
    os.umask(0o077)
    args.output.mkdir(parents=True, exist_ok=True)
    for name, record in records.items():
        (args.output / name).write_bytes(record)
    print(f'Wrote {" and ".join(records)} to {args.output}: keep them out of Git')
    raise SystemExit
shell(f'umask 077; mkdir -p {REMOTE}')
for item in records.items():
    install(*item)
