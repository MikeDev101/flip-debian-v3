#!/usr/bin/env python3
"""Take a packed Vortex V3 boot image apart and check what the boot loader, the kernel and the recovery rely on.

  check-boot-image.py IMAGE [--extract DIR]

It reads the finished file, not the build's folders. --extract writes the two ramdisks, unpacked (kernel.cpio,
ramdisk.cpio), which test-rootfs-boot.sh starts in the emulator. It cannot say whether the kernel runs on the phone."""
import gzip
import struct
import sys
import zlib
from hashlib import sha1, sha256
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1]
PARTITION, PAGE, KERNEL, RAMDISK, TAGS = 0x1800000, 2048, 0x40200000, 0x45000000, 0x44000000
SCRIPTS = {"init": "init", "bin/vortex-arm64-emmc": "vortex-arm64-emmc", "bin/vortex-arm64-sd": "vortex-arm64-sd",
           "bin/vortex-recovery": "vortex-recovery", "bin/vortex-boot-class": "vortex-boot-class"}
# The labels the overlay in the phone's dtbo partition refers to (read from a phone, 2026-12-31): one missing, and the
# boot loader gives up the device tree and stops
LABELS = set("""accdet apuart0 apuart1 audgpio auxadc camera_flashlight_enable chosen consys gpio_usage_mapping i2c0 i2c1 i2c2
    i2c3 i2c4 i2c5 kd_camera_hw1 keypad main_pmic mhall mt_pmic_vcama_ldo_reg mt_pmic_vcamd_ldo_reg mt_pmic_vcamio_ldo_reg
    mt_pmic_vldo28_ldo_reg mt_pmic_vsim1_ldo_reg mt_pmic_vsim2_ldo_reg mtkfb odm otg_iddig pio pmic_clock_buffer_ctrl
    touch""".split())
PROGRAMS = ("bin/busybox", "sbin/e2fsck", "bin/vortex-recovery-ui", "bin/vortex-keycheck", "bin/vortex-restart2")


def check(what, good, detail=""):
    if not good:
        sys.exit("FAIL %s%s" % (what, ": %s" % detail if detail else ""))
    print("PASS " + what)


def up(size, to):
    return (size + to - 1) // to * to


def cpio(data):
    """{name: (mode, content)} of a newc archive, and its end."""
    files, at = {}, 0
    while True:
        if data[at:at + 6] != b"070701":
            raise ValueError("no cpio header at %d" % at)
        field = [int(data[at + 6 + 8 * n:at + 14 + 8 * n], 16) for n in range(13)]
        name = data[at + 110:at + 110 + field[11] - 1].decode()
        start = up(at + 110 + field[11], 4)
        at = up(start + field[6], 4)
        if name == "TRAILER!!!":
            return files, at
        files[name[2:] if name.startswith("./") else name.lstrip("/")] = (field[1], data[start:start + field[6]])


def program(content):
    """A static arm64 program: no interpreter segment."""
    if content[:5] != b"\x7fELF\x02" or struct.unpack_from("<H", content, 18)[0] != 183:
        return False
    offset, = struct.unpack_from("<Q", content, 32)
    size, count = struct.unpack_from("<2H", content, 54)
    return all(struct.unpack_from("<I", content, offset + n * size)[0] != 3 for n in range(count))


def properties(fdt):
    """(node path, property name, value) of a flattened device tree."""
    _, _, structure, strings = struct.unpack_from(">4I", fdt)
    at, path = structure, []
    while True:
        token, = struct.unpack_from(">I", fdt, at)
        at += 4
        if token == 1:
            end = fdt.index(b"\0", at)
            path.append(fdt[at:end].decode())
            at = up(end + 1, 4)
        elif token == 2:
            path.pop()
        elif token == 3:
            length, name = struct.unpack_from(">2I", fdt, at)
            begin = strings + name
            yield "/".join(path) or "/", fdt[begin:fdt.index(b"\0", begin)].decode(), fdt[at + 8:at + 8 + length]
            at = up(at + 8 + length, 4)
        elif token == 9:
            return


def built_in_ramdisk(image):
    """The kernel's own initramfs: a gzip stream (or plain archive) that is a cpio archive with /init."""
    for magic in (b"\x1f\x8b\x08", b"070701"):
        at = image.find(magic)
        while at >= 0:
            try:
                data = zlib.decompressobj(31).decompress(image[at:]) if magic[0] == 0x1f else image[at:]
                files, end = cpio(data)
                if "init" in files:
                    return files, data[:end]
            except (ValueError, zlib.error, UnicodeDecodeError):
                pass
            at = image.find(magic, at + 1)
    return None, None


def main(argv):
    if len(argv) not in (1, 3) or len(argv) == 3 and argv[1] != "--extract":
        sys.exit(__doc__)
    boot = Path(argv[0]).read_bytes()
    check("fills boot_a exactly (24 MiB)", len(boot) == PARTITION, len(boot))
    check("Android boot header 2", boot[:8] == b"ANDROID!")
    kernel_size, kernel_at, ramdisk_size, ramdisk_at, second, _, tags, page, version = struct.unpack_from("<9I", boot, 8)
    recovery, _, header_size, table_size, table_at = struct.unpack_from("<IQIIQ", boot, 1632)
    check("header fields", (kernel_at, ramdisk_at, second, tags, page, version, recovery, header_size, table_at)
          == (KERNEL, RAMDISK, 0, TAGS, PAGE, 2, 0, 1660, TAGS))
    command = boot[64:576].split(b"\0")[0].split()
    check("64-bit boot option, once", [w for w in command if w.startswith(b"bootopt=")] == [b"bootopt=64S3,32S1,64S1"], command)
    parts, at = [], PAGE
    for size in (kernel_size, ramdisk_size, table_size):
        parts.append(boot[at:at + size])
        at += up(size, PAGE)
    kernel, ramdisk, table = parts
    digest = sha1()
    for part in (kernel, ramdisk, b"", b"", table):
        digest.update(part + struct.pack("<I", len(part)))
    check("image id", boot[576:608] == digest.digest().ljust(32, b"\0"))
    magic, whole, _, entry, count, entries = struct.unpack_from(">6I", table)
    check("device tree table with one tree", (magic, whole, entry, count) == (0xd7b7ab1e, len(table), 32, 1))
    size, begin = struct.unpack_from(">2I", table, entries)
    loader = table[begin:begin + size]
    check("boot loader's device tree is whole", loader[:4] == b"\xd0\x0d\xfe\xed" and struct.unpack_from(">I", loader, 4)[0] == size)
    known = {(node, name): value for node, name, value in properties(loader)}
    nodes = {node for node, _ in known}
    missing = sorted(label for label in LABELS if ("/__symbols__", label) not in known)
    check("boot loader's device tree has every label of the phone's overlay", not missing, " ".join(missing))
    check("boot loader's device tree has the nodes it writes to", {"/chosen", "/memory", "/reserved-memory"} <= nodes)

    footer = boot[-64:]
    data_size, meta_at, meta_size = struct.unpack_from(">3Q", footer, 12)
    check("signature footer points to its block behind the data",
          footer[:4] == b"AVBf" and data_size == at <= meta_at and boot[meta_at:meta_at + 4] == b"AVB0"
          and meta_at + meta_size <= PARTITION - 64)
    if boot[meta_at + 28:meta_at + 32] == bytes(4):       # ours, without a signature; a stock one is for the stock image
        name, salt, length = struct.unpack_from(">3I", boot, meta_at + 256 + 56)
        at = meta_at + 256 + 132
        check("signature block has the hash of the data", boot[at:at + name] == b"boot" and length == 32 and
              boot[at + name + salt:at + name + salt + 32] == sha256(boot[at + name:at + name + salt] + boot[:data_size]).digest())

    stream = zlib.decompressobj(31)
    image = stream.decompress(kernel)
    check("kernel: whole gzip stream, then the same device tree", stream.eof and stream.unused_data[:size] == loader)
    offset, memory = struct.unpack_from("<2Q", image, 8)
    check("kernel: arm64 Image, below the boot loader's own memory", image[56:60] == b"ARM\x64" and
          (KERNEL - offset) % 0x200000 == 0 and KERNEL + max(memory, len(image)) <= 0x41e00000, hex(memory))
    check("second ramdisk fits below 0x48000000", RAMDISK + len(ramdisk) <= 0x48000000)

    trees, begin = [], image.find(b"\xd0\x0d\xfe\xed")
    while begin >= 0:
        size, = struct.unpack_from(">I", image, begin + 4)
        if 1000 < size < 1 << 20:
            try:
                tree = {(node, name): value for node, name, value in properties(image[begin:begin + size])}
                if ("/chosen", "linux,initrd-start") in tree:
                    trees.append(tree)
            except (struct.error, ValueError, UnicodeDecodeError, IndexError):
                pass
        begin = image.find(b"\xd0\x0d\xfe\xed", begin + 1)
    check("one device tree with the ramdisk's place inside the kernel", len(trees) == 1, len(trees))
    tree = trees[0]
    start = int.from_bytes(tree["/chosen", "linux,initrd-start"], "big")
    end = int.from_bytes(tree["/chosen", "linux,initrd-end"], "big")
    check("device tree names exactly this ramdisk", (start, end - start) == (RAMDISK, len(ramdisk)), (hex(start), end - start))
    arguments = tree["/chosen", "bootargs"].rstrip(b"\0").decode().split()
    check("kernel command line starts Debian from the internal storage", "vortex.arm64_emmc=1" in arguments)

    files, archive = built_in_ramdisk(image)
    check("recovery ramdisk inside the kernel", files is not None)
    for name, source in SCRIPTS.items():
        check("  /%s is this repository's" % name, files.get(name) == (0o100755, (TARGET / "initramfs" / source).read_bytes()))
    for name in PROGRAMS:
        mode, content = files.get(name, (0, b""))
        check("  /%s: static arm64 program" % name, mode == 0o100755 and program(content))
    check("  /bin/sh", [files["bin/sh"][0], files["bin/sh"][1].rstrip(b"\0")] == [0o120777, b"/bin/busybox"])
    check("  /dev/console and /dev/null", all(files.get(n, (0,))[0] == m for n, m in (("dev/console", 0o020600), ("dev/null", 0o020666))))
    extra_archive = gzip.decompress(ramdisk)
    extra, _ = cpio(extra_archive)
    check("second ramdisk: marker", extra["etc/vortex-extrd-marker"][1].startswith(b"VORTEX_EXTRD_MARKER"))
    check("second ramdisk: Dropbear, static arm64", program(extra["usr/sbin/dropbearmulti"][1]))
    key = extra.get("root/.ssh/authorized_keys", (0, b""))[1]
    check("no private key inside", b"PRIVATE KEY" not in key)
    print("     recovery SSH key: %s; outer screen's start-up commands: %s" % (
        "yes" if key else "none", "yes" if b"MIPI DBI" + bytes(7) + b"\1" in image else "no, the outer screen stays dark"))
    if len(argv) == 3:
        out = Path(argv[2])
        out.mkdir(parents=True, exist_ok=True)
        (out / "kernel.cpio").write_bytes(archive)
        (out / "ramdisk.cpio").write_bytes(extra_archive)
    print("PASS: the boot image is complete")


main(sys.argv[1:])
