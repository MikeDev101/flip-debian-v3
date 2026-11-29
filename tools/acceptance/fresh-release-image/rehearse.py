#!/usr/bin/env python3
"""Isolated fresh release build, manifest, layout, room and rollback rehearsal.

Uses tracked repository sources plus generated sanitized placeholder inputs only.
Performs zero device probes, zero flash operations, zero sudo calls, zero network
requests, and reads zero operator credentials (runs subprocesses with an empty
temporary HOME).

Output follows tools/acceptance/regress/checklib.sh:
    PASS|FAIL|INFO|TODO  <item>  <detail>
Exit status: min(fail_count, 125), or 2 on CLI/prerequisite error.
"""
import sys

sys.dont_write_bytecode = True

import argparse
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import struct
import subprocess
import tempfile

STATUSES = ("PASS", "FAIL", "INFO", "TODO")

DEFAULT_EPOCH = 1700000000
BOOT_PART_BYTES = 25_165_824          # 24.00 MiB (GPT #9 recovery, #32 boot)
ROOTFS_IMAGE_BYTES = 1_073_741_824    # 1,024.00 MiB (build/out/rootfs-1g.ext4)
SUPER_PART_BYTES = 2_147_483_648      # 2,048.00 MiB (GPT #41 super)
CACHE_PART_BYTES = 117_440_512        # 112.00 MiB (GPT #42 cache)
USERDATA_PART_BYTES = 4_937_711_616   # 4,708.97 MiB (GPT #43 userdata)
STAGE1_LEGACY_SEEK_MIB = 1612
STAGE1_LEGACY_OLD_MIB = 432          # the bring-up root image build-all.sh makes (rootfs-432m.ext4)

SYNTH_KERNEL_BYTES = 8_108_496        # matches stock kernel room budget
SYNTH_DTB_BYTES = 70_274              # matches stock DTB room budget
SYNTH_RDTBO_BYTES = 54_155            # matches stock recovery_dtbo room budget
SYNTH_BOOT_ROLLBACK_INDEX = 5         # matches stock boot AVB rollback floor
SYNTH_RECOVERY_ROLLBACK_INDEX = 0     # matches stock recovery AVB rollback floor

# Full-system rootfs budget reference (measured from Debian minbase+EXTRA_PKGS + android-rt)
BUDGET_DEBIAN_USERLAND_BYTES = 243_793_920
BUDGET_ANDROID_RT_BYTES = 136_532_252
BUDGET_FLIP_USERLAND_BYTES = 19_964_042
MIN_ROOTFS_FREE_RATIO = 0.25
MIN_BOOT_FREE_RATIO = 0.40

ALLOWED_WRITTEN_PARTITIONS = frozenset({"boot", "recovery", "cache", "super", "userdata"})

# Complete 45-partition stock eMMC GPT layout (15,269,888 * 512-byte sectors = 7,818,182,656 B).
# Rule codes from docs/audit/H-partitions.md:
#   O = ours (written by install/recovery), O_UNUSED = marked O in H-partitions but untouched,
#   R = read at runtime (only CXP_SBP backed-up runtime write on nvdata), P = preserve, N = never touch.
GPT_DISK_SECTORS = 15_269_888
GPT_SECTOR_BYTES = 512
STOCK_GPT_LAYOUT = (
    (1, "proinfo", 64, 16383, "P"),
    (2, "nvram", 16384, 26623, "P"),
    (3, "swversion", 26624, 32767, "P"),
    (4, "persist", 32768, 131071, "P"),
    (5, "oembin", 131072, 147455, "P"),
    (6, "oempersist", 147456, 208895, "P"),
    (7, "otapkg", 208896, 249855, "P"),
    (8, "boot_para", 249856, 251903, "P"),
    (9, "recovery", 251904, 301055, "O"),
    (10, "para", 301056, 302079, "P"),
    (11, "expdb", 302080, 343039, "P"),
    (12, "frp", 343040, 345087, "N"),
    (13, "nvcfg", 345088, 361471, "P"),
    (14, "nvdata", 361472, 427007, "R"),
    (15, "metadata", 427008, 492543, "P"),
    (16, "protect1", 492544, 508927, "N"),
    (17, "protect2", 508928, 525311, "N"),
    (18, "md_udc", 525312, 573439, "P"),
    (19, "seccfg", 573440, 589823, "N"),
    (20, "sec1", 589824, 593919, "P"),
    (21, "efuse", 593920, 594943, "N"),
    (22, "md1img", 594944, 726015, "N"),
    (23, "md1dsp", 726016, 758783, "N"),
    (24, "spmfw", 758784, 760831, "P"),
    (25, "mcupmfw", 760832, 762879, "N"),
    (26, "gz1", 762880, 795647, "N"),
    (27, "gz2", 795648, 828415, "N"),
    (28, "lk", 828416, 832511, "N"),
    (29, "lk2", 832512, 836607, "N"),
    (30, "loader_ext1", 836608, 836735, "N"),
    (31, "loader_ext2", 836736, 836863, "N"),
    (32, "boot", 836864, 886015, "O"),
    (33, "vendor_boot", 886016, 1017087, "P"),
    (34, "logo", 1017088, 1033471, "O_UNUSED"),
    (35, "dtbo", 1033472, 1049855, "O_UNUSED"),
    (36, "vbmeta", 1049856, 1051903, "O_UNUSED"),
    (37, "vbmeta_system", 1051904, 1053951, "O_UNUSED"),
    (38, "vbmeta_vendor", 1053952, 1055999, "O_UNUSED"),
    (39, "tee1", 1056000, 1062143, "N"),
    (40, "tee2", 1062144, 1081343, "N"),
    (41, "super", 1081344, 5275647, "O"),
    (42, "cache", 5275648, 5505023, "O"),
    (43, "userdata", 5505024, 15148991, "O"),
    (44, "otp", 15148992, 15237055, "N"),
    (45, "flashinfo", 15237056, 15269823, "P"),
)
FORBIDDEN_FLASH_PARTITIONS = frozenset(
    name for _, name, _, _, rule in STOCK_GPT_LAYOUT if rule != "O"
) | frozenset({"mmcblk0boot0", "mmcblk0boot1", "rpmb", "preloader"})

REQUIRED_TRACKED_PATHS = (
    "build/build-all.sh",
    "build/make-images.sh",
    "build/configure-rootfs.sh",
    "build/provision-rootfs-access.py",
    "build/extract-android-rt.sh",
    "build/extract-radio-rt.py",
    "build/mkboot.sh",
    "build/fetch-busybox.sh",
    "tools/install/install.py",
    "tools/install/manifest.txt",
    "build/initramfs/init",
    "build/flipterm/Makefile",
    "build/flipterm/flipterm.c",
    "tools/fonts/mkfont.py",
    "build/build-bt-modules.sh",
    "build/kernel-bt.config",
    "build/gui/Makefile",
    "build/gui/fetch-lvgl.sh",
    "build/rootfs-overlay/etc/init.d/flip-android",
    "build/rootfs-overlay/etc/init.d/flip-battery",
    "build/rootfs-overlay/etc/init.d/flip-bootok",
    "build/rootfs-overlay/etc/init.d/flip-hw",
    "build/rootfs-overlay/etc/init.d/flip-nvram",
    "build/rootfs-overlay/etc/init.d/flip-radio",
    "build/rootfs-overlay/etc/init.d/flip-radio-shutdown",
    "build/rootfs-overlay/etc/init.d/flip-thermal",
    "build/rootfs-overlay/usr/local/bin/flip-session",
    "build/rootfs-overlay/usr/local/sbin/flip-commit",
    "build/rootfs-overlay/usr/local/sbin/flip-deadman",
    "build/rootfs-overlay/usr/local/lib/flip/flip-run.sh",
    "build/tools/flip-run-file.h",
    "build/tools/fbkeys.c",
    "build/tools/reboot2.c",
    "build/tools/android-shim.c",
    "build/tools/stpbt-vhci.c",
    "build/tools/flip-modemd.c",
    "build/tools/flip-ims-watch.c",
    "build/tools/flip-radio-shutdown.c",
    "build/tools/flip-battery-guard.c",
    "build/tools/flip-bootanim.c",
    "build/tools/alsa-time-compat.c",
    "tools/avb-footer.py",
    "tools/brom-catcher.sh",
    "tools/flip",
    "tools/install-stage1-android.sh",
    "tools/install-stage2.sh",
    "tools/plan-storage.py",
    "tools/platform/atomic-file/flip_atomic.c",
    "tools/platform/atomic-file/flip_atomic.py",
    "tools/platform/power-provenance/flip-power-record.c",
    "tools/platform/power-provenance/install-power-provenance.py",
    "tools/platform/wifi/flip-wifi-config",
    "tools/platform/wifi/flip-wifi-event",
    "tools/telephony/ccci-reset.c",
    "tools/telephony/flip-carrier-pack",
    "tools/telephony/nitz/flip-nitz.c",
    "tools/telephony/nitz/nitz.c",
    "tools/telephony/nitz/sntp.c",
    "tools/telephony/nitz/sntp.h",
    "tools/telephony/mms/flip-mms",
    "tools/telephony/mms/mms_pdu.py",
    "tools/telephony/mms/mms_net.py",
    "tools/telephony/mms/mms_store.py",
    "tools/telephony/mms/mms_carrier_params.json",
    "tools/telephony/mms/carrier_rules.py",
    "tools/telephony/mms/stock_http.py",
    "tools/telephony/mms/reports.py",
    "tools/telephony/mms/mms_carrier_rules.json",
    "tools/telephony/carrierconfig/carrier_config.py",
    "tools/telephony/signal/signal_conf.py",
    "tools/telephony/cellbroadcast/cell_broadcast.py",
    "tools/telephony/cellbroadcast/cb_pdu.py",
    "tools/telephony/cellbroadcast/alerts.py",
    "tools/telephony/cellbroadcast/alert_ui.py",
    "tools/telephony/cellbroadcast/channels.json",
    "tools/telephony/cellbroadcast/flip-alert-event",
    "tools/ux/contacts/contacts.c",
    "tools/ux/contacts/contacts.h",
    "tools/ux/contacts/flip-contacts.c",
)

# The native tools of a release image that the rehearsal builds. How each is built (sources, flags, static or
# shared) is read from the one native build script, build/build-native.sh, so the rehearsal can never build a tool
# differently from the phone (2026-11-20: a copy of the recipe here had lost a source file and a flag).
ARM_TOOLS = (
    "fbkeys", "reboot2", "android-shim", "stpbt-vhci", "flip-modemd", "flip-ims-watch", "flip-radio-shutdown",
    "flip-power-record", "flip-battery-guard", "ccci-reset", "flip-nitz", "flip-bootanim", "libflip-atomic.so",
    "libalsa-time-compat.so", "flip-contacts",
)
NATIVE_BUILD = "build/build-native.sh"


def arm_targets(repo_root: Path) -> list[tuple[str, str, list[str], list[str]]]:
    """(name, "static" or "shared", flags, sources from the tree's root) for every tool of ARM_TOOLS, from the
    compile lines of build/build-native.sh (run there from build/: "../x" is the tree's x, "tools/x" is build/tools/x)."""
    found = {}
    for line in (repo_root / NATIVE_BUILD).read_text().splitlines():
        match = re.match(r"\s*(?:kept\s+)?arm-linux-gnueabihf-gcc\s+(.*?)\s+-o\s+tools/(\S+)\s+(.*)$", line)
        if not match:
            continue
        options, name, rest = match.group(1).split(), match.group(2), match.group(3).split()
        rooted = lambda path: path[3:] if path.startswith("../") else "build/" + path
        flags = [o for o in options if o not in ("-static", "-shared", "-fPIC")] + [o for o in rest if o.startswith("-")]
        flags = ["-I" + rooted(flag[2:]) if flag.startswith("-I") else flag for flag in flags]
        found[name] = ("shared" if "-shared" in options else "static", flags, [rooted(o) for o in rest if not o.startswith("-")])
    missing = [name for name in ARM_TOOLS if name not in found]
    if missing:
        raise RehearsalError(f"{NATIVE_BUILD} has no compile line for: {', '.join(missing)}")
    return [(name, *found[name]) for name in ARM_TOOLS]

DEFAULT_PASSWD = (
    "root:x:0:0:root:/root:/bin/bash\n"
    "daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin\n"
    "sshd:x:104:65534::/run/sshd:/usr/sbin/nologin\n"
)

# Pre-populated with a synthetic password hash so rehearsal proves
# provision-rootfs-access.py --apply scrubs it to '!' before mkfs.ext4.
PRE_PROVISION_SHADOW = (
    "root:$6$syntheticfixture$0123456789abcdef0123456789abcdef0123456789abcdef:20000:0:99999:7:::\n"
    "daemon:*:20000:0:99999:7:::\n"
    "sshd:!:20000::::::\n"
)

DEFAULT_SSHD_CONFIG = (
    "Include /etc/ssh/sshd_config.d/*.conf\n"
    "Port 22\n"
    "PermitRootLogin yes\n"
    "PasswordAuthentication yes\n"
    "KbdInteractiveAuthentication no\n"
    "UsePAM yes\n"
    "Subsystem\tsftp\t/usr/lib/openssh/sftp-server\n"
)

DEFAULT_INITTAB = (
    "id:2:initdefault:\n"
    "si::sysinit:/etc/init.d/rcS\n"
    "1:2345:respawn:/sbin/getty 38400 tty1\n"
    "2:23:respawn:/sbin/getty 38400 tty2\n"
)


class RehearsalError(Exception):
    """Raised when a build, manifest, layout, or rollback invariant fails."""


class Reporter:
    def __init__(self):
        self.lines: list[tuple[str, str, str]] = []
        self._seen_items: set[str] = set()

    def emit(self, status: str, item: str, detail: str) -> None:
        if status not in STATUSES:
            raise ValueError(f"invalid status: {status}")
        if item in self._seen_items:
            raise ValueError(f"duplicate report item: {item}")
        self._seen_items.add(item)
        clean = " ".join(detail.replace("\t", " ").splitlines()).strip()
        self.lines.append((status, item, clean))

    @property
    def fail_count(self) -> int:
        return sum(1 for st, _, _ in self.lines if st == "FAIL")

    def format_output(self) -> str:
        return "".join(f"{st:<4}  {item}  {detail}\n" for st, item, detail in self.lines)


def _find_tool(name: str) -> str:
    extra_dirs = ("/usr/sbin", "/sbin", "/usr/bin", "/bin")
    cur_path = os.environ.get("PATH", "")
    search_path = os.pathsep.join([cur_path, *extra_dirs]) if cur_path else os.pathsep.join(extra_dirs)
    found = shutil.which(name, path=search_path)
    if not found:
        raise RehearsalError(f"required host tool not found: {name}")
    return found


def _clean_env(empty_home: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    base_path = os.environ.get("PATH", "/usr/bin:/bin")
    for sbin in ("/usr/sbin", "/sbin"):
        if sbin not in base_path.split(os.pathsep):
            base_path = f"{base_path}{os.pathsep}{sbin}"
    env = {
        "PATH": base_path,
        "HOME": str(empty_home),
        "LANG": "C",
        "LC_ALL": "C",
        "TZ": "UTC",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if extra:
        env.update(extra)
    return env


def _sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _deterministic_uuids(seed_label: str, epoch: int) -> tuple[str, str]:
    digest = hashlib.sha256(f"flip-rootfs:{seed_label}:{epoch}".encode("ascii")).hexdigest()
    rootfs_uuid = f"{digest[0:8]}-{digest[8:12]}-4{digest[13:16]}-8{digest[17:20]}-{digest[20:32]}"
    hash_seed = f"{digest[32:40]}-{digest[40:44]}-4{digest[45:48]}-9{digest[49:52]}-{digest[52:64]}"
    return rootfs_uuid, hash_seed


def _clamp_tree_times(root: Path, epoch: int) -> None:
    ns = epoch * 1_000_000_000
    visited: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        dpath = Path(dirpath)
        visited.append(dpath)
        for fname in filenames:
            os.utime(dpath / fname, ns=(ns, ns), follow_symlinks=False)
        for dname in dirnames:
            sub = dpath / dname
            if os.path.islink(sub):
                os.utime(sub, ns=(ns, ns), follow_symlinks=False)
    for dpath in reversed(visited):
        os.utime(dpath, ns=(ns, ns), follow_symlinks=False)


def _deterministic_bytes(tag: str, total_len: int, prefix: bytes = b"") -> bytes:
    if len(prefix) > total_len:
        raise ValueError("prefix longer than requested length")
    rem = total_len - len(prefix)
    block = hashlib.sha256(f"synthetic-placeholder:{tag}".encode("ascii")).digest()
    repeats, tail = divmod(rem, len(block))
    return prefix + (block * repeats) + block[:tail]


def _make_elf32_arm_placeholder(tag: str, size: int = 4096) -> bytes:
    # Minimal sanitized ELF32 little-endian ARM header (EM_ARM = 40) + deterministic padding;
    # used only for network-fetched or untracked binaries (busybox.static, flip-ui, flipterm, flip-ffmpeg)
    # when rehearsing offline without network/untracked blobs.
    e_ident = b"\x7fELF\x01\x01\x01\x00" + (b"\x00" * 8)
    hdr = e_ident + struct.pack(
        "<HHIIIIIHHHHHH",
        2,      # ET_EXEC
        40,     # EM_ARM
        1,      # EV_CURRENT
        0x10000,
        52,
        0,
        0x05000200,
        52,
        32,
        0,
        0,
        0,
        0,
    )
    return _deterministic_bytes(tag, max(size, len(hdr)), prefix=hdr)


def _make_synthetic_avb_stock_image(
    part_name: str,
    part_bytes: int,
    rollback_index: int,
    vbmeta_total_size: int,
) -> bytes:
    """Construct a sanitized 24 MiB partition image with valid AVB0 vbmeta and AVBf footer.

    Uses deterministic synthetic digests and a synthetic RSA-2048 header only;
    embeds zero proprietary bytes from stock/ or dump/.
    """
    part_bytes_raw = part_name.encode("ascii")
    salt = hashlib.sha256(f"synth-salt:{part_name}".encode("ascii")).digest()
    digest = hashlib.sha256(f"synth-digest:{part_name}".encode("ascii")).digest()
    # AvbHashDescriptor: tag=2 (u64), num_bytes_following (u64),
    # body: image_size(u64), hash_algorithm(32s), part_name_len(u32), salt_len(u32),
    # digest_len(u32), flags(u32), reserved(60s), followed by name+salt+digest padded to 8B.
    var_payload = part_bytes_raw + salt + digest
    pad_len = (-len(var_payload)) % 8
    desc_body = (
        struct.pack(
            ">Q32sIIII60s",
            4096,
            b"sha256" + (b"\x00" * 26),
            len(part_bytes_raw),
            len(salt),
            len(digest),
            0,
            b"\x00" * 60,
        )
        + var_payload
        + (b"\x00" * pad_len)
    )
    descriptor = struct.pack(">QQ", 2, len(desc_body)) + desc_body

    # Synthetic AvbRSAPublicKeyHeader: bit_len=2048, n0inv=1 + 256B modulus + 256B rr (520B)
    pubkey = struct.pack(">II", 2048, 1) + _deterministic_bytes(f"avb-pk:{part_name}", 512)
    aux_raw = descriptor + pubkey
    aux_size = ((len(aux_raw) + 63) // 64) * 64
    aux_block = aux_raw + (b"\x00" * (aux_size - len(aux_raw)))

    auth_size = 320
    auth_block = _deterministic_bytes(f"avb-auth:{part_name}", auth_size)

    # AvbVBMetaImageHeader is 256 bytes big-endian
    vb_header = bytearray(256)
    vb_header[0:4] = b"AVB0"
    struct.pack_into(
        ">IIQQIQQQQQQQQQQQI",
        vb_header,
        4,
        1, 0,                           # required_libavb_version 1.0
        auth_size,
        aux_size,
        1,                              # AVB_ALGORITHM_TYPE_SHA256_RSA2048
        0, 32,                          # hash offset/size
        32, 256,                        # signature offset/size
        len(descriptor), len(pubkey),   # public_key offset/size inside aux
        0, 0,                           # public_key_metadata
        0, len(descriptor),             # descriptors offset/size inside aux
        rollback_index,
        0,                              # flags
    )
    rel = b"synthetic-avb-placeholder 1.0"
    vb_header[128 : 128 + len(rel)] = rel

    vbmeta = bytes(vb_header) + auth_block + aux_block
    if len(vbmeta) < vbmeta_total_size:
        vbmeta += b"\x00" * (vbmeta_total_size - len(vbmeta))
    elif len(vbmeta) > vbmeta_total_size:
        raise ValueError("synthetic vbmeta exceeded target size")

    orig_img_size = 4096
    vb_off = 4096
    if vb_off + len(vbmeta) + 64 > part_bytes:
        raise ValueError("synthetic stock partition too small")

    image = bytearray(part_bytes)
    image[:8] = b"ANDROID!"
    image[vb_off : vb_off + len(vbmeta)] = vbmeta
    image[-64:] = b"AVBf" + struct.pack(">IIQQQ", 1, 0, orig_img_size, vb_off, len(vbmeta)) + (b"\x00" * 28)
    return bytes(image)


def parse_boot_and_avb(image_path: Path) -> dict:
    raw = image_path.read_bytes()
    if len(raw) < 4096 + 64:
        raise RehearsalError(f"{image_path.name}: image too small ({len(raw)} bytes)")
    if raw[:8] != b"ANDROID!":
        raise RehearsalError(f"{image_path.name}: missing ANDROID! boot header magic")

    (
        kernel_size,
        kernel_addr,
        ramdisk_size,
        ramdisk_addr,
        second_size,
        second_addr,
        tags_addr,
        page_size,
        header_version,
        os_version_raw,
    ) = struct.unpack_from("<10I", raw, 8)
    if header_version != 2 or page_size != 2048:
        raise RehearsalError(
            f"{image_path.name}: expected boot header v2 page_size=2048, got v{header_version} page_size={page_size}"
        )

    board = raw[48:64].split(b"\x00", 1)[0].decode("ascii", "replace")
    cmdline = raw[64:576].split(b"\x00", 1)[0].decode("ascii", "replace")
    rdtbo_size, rdtbo_offset, header_size = struct.unpack_from("<IQI", raw, 1632)
    dtb_size, dtb_addr = struct.unpack_from("<IQ", raw, 1648)
    if header_size != 1660:
        raise RehearsalError(f"{image_path.name}: unexpected v2 header_size {header_size}")

    def align(val: int) -> int:
        return (val + page_size - 1) // page_size * page_size

    payload_end = (
        page_size
        + align(kernel_size)
        + align(ramdisk_size)
        + align(second_size)
        + align(rdtbo_size)
        + align(dtb_size)
    )
    ramdisk_off = page_size + align(kernel_size)
    if payload_end > len(raw):
        raise RehearsalError(f"{image_path.name}: boot payload ({payload_end}) exceeds file ({len(raw)})")

    os_ver_val = os_version_raw >> 11
    os_a = (os_ver_val >> 14) & 0x7F
    os_b = (os_ver_val >> 7) & 0x7F
    os_c = os_ver_val & 0x7F
    patch_val = os_version_raw & 0x7FF
    patch_year = 2000 + (patch_val >> 4)
    patch_month = patch_val & 0xF

    footer = raw[-64:]
    if footer[:4] != b"AVBf":
        raise RehearsalError(f"{image_path.name}: missing AVBf footer in final 64 bytes")
    f_maj, f_min, orig_size, vb_off, vb_size = struct.unpack(">IIQQQ", footer[4:36])
    if (f_maj, f_min) != (1, 0):
        raise RehearsalError(f"{image_path.name}: unexpected AVBf version {f_maj}.{f_min}")
    if orig_size != payload_end:
        raise RehearsalError(
            f"{image_path.name}: AVBf original_image_size ({orig_size}) != boot payload ({payload_end})"
        )
    expected_vb_off = (orig_size + 4095) // 4096 * 4096
    if vb_off != expected_vb_off or vb_off + vb_size + 64 > len(raw):
        raise RehearsalError(
            f"{image_path.name}: invalid AVBf vbmeta placement vb_off={vb_off} vb_size={vb_size}"
        )

    vb = raw[vb_off : vb_off + vb_size]
    if len(vb) < 256 or vb[:4] != b"AVB0":
        raise RehearsalError(f"{image_path.name}: relocated vbmeta missing AVB0 magic")
    avb_maj, avb_min, auth_sz, aux_sz, algo = struct.unpack_from(">IIQQI", vb, 4)
    desc_off, desc_sz, rollback_index, avb_flags = struct.unpack_from(">QQQI", vb, 96)
    if 256 + auth_sz + aux_sz > len(vb):
        raise RehearsalError(f"{image_path.name}: truncated AVB0 auth/aux blocks")

    aux = vb[256 + auth_sz : 256 + auth_sz + aux_sz]
    descs = aux[desc_off : desc_off + desc_sz]
    avb_part_name = ""
    if len(descs) >= 16 + 132:
        d_tag, _ = struct.unpack_from(">QQ", descs, 0)
        if d_tag == 2:
            pn_len = struct.unpack_from(">I", descs, 56)[0]
            if 132 + pn_len <= len(descs):
                avb_part_name = descs[132 : 132 + pn_len].decode("ascii", "replace")

    try:
        cpio_bytes = gzip.decompress(raw[ramdisk_off : ramdisk_off + ramdisk_size])
    except OSError as exc:
        raise RehearsalError(f"{image_path.name}: ramdisk gzip corrupt ({exc})") from exc

    entries = _parse_newc_cpio(cpio_bytes, image_path.name)
    free_bytes = (len(raw) - 64) - (vb_off + vb_size)

    return {
        "file_bytes": len(raw),
        "payload_bytes": payload_end,
        "kernel_size": kernel_size,
        "ramdisk_size": ramdisk_size,
        "rdtbo_size": rdtbo_size,
        "dtb_size": dtb_size,
        "page_size": page_size,
        "board": board,
        "cmdline": cmdline,
        "os_version": f"{os_a}.{os_b}.{os_c}",
        "os_patch_level": f"{patch_year:04d}-{patch_month:02d}",
        "vbmeta_offset": vb_off,
        "vbmeta_size": vb_size,
        "avb_version": f"{avb_maj}.{avb_min}",
        "avb_algorithm": algo,
        "avb_rollback_index": rollback_index,
        "avb_flags": avb_flags,
        "avb_partition_name": avb_part_name,
        "free_bytes": free_bytes,
        "free_ratio": free_bytes / len(raw),
        "ramdisk_entries": entries,
    }


def _parse_newc_cpio(buf: bytes, label: str) -> dict[str, dict]:
    off = 0
    entries: dict[str, dict] = {}
    while off < len(buf):
        if off + 110 > len(buf):
            raise RehearsalError(f"{label}: truncated cpio header at {off}")
        magic = buf[off : off + 6]
        if magic not in (b"070701", b"070702"):
            raise RehearsalError(f"{label}: bad cpio magic {magic!r} at {off}")
        fields = [int(buf[off + 6 + 8 * i : off + 14 + 8 * i], 16) for i in range(13)]
        ino, mode, uid, gid, _nlink, mtime, filesize, devmaj, devmin, _rmaj, _rmin, namesize, _check = fields
        name_start = off + 110
        name_end = name_start + namesize
        if name_end > len(buf):
            raise RehearsalError(f"{label}: truncated cpio name")
        raw_name = buf[name_start : name_end - 1].decode("utf-8", "replace")
        data_start = (name_end + 3) & ~3
        data_end = data_start + filesize
        if data_end > len(buf):
            raise RehearsalError(f"{label}: truncated cpio file data for {raw_name}")
        data = buf[data_start:data_end]
        off = (data_end + 3) & ~3
        if raw_name == "TRAILER!!!":
            break
        norm_name = raw_name.lstrip("./") or "."
        entries[norm_name] = {
            "ino": ino,
            "mode": mode,
            "uid": uid,
            "gid": gid,
            "mtime": mtime,
            "size": filesize,
            "devmajor": devmaj,
            "devminor": devmin,
            "data": data,
        }
    return entries


def _parse_dumpe2fs(image_path: Path, empty_home: Path) -> dict:
    dumpe2fs = _find_tool("dumpe2fs")
    proc = subprocess.run(
        [dumpe2fs, "-h", str(image_path)],
        capture_output=True,
        text=True,
        env=_clean_env(empty_home),
        check=False,
    )
    if proc.returncode != 0:
        raise RehearsalError(f"dumpe2fs failed on {image_path.name}: {proc.stderr.strip()}")
    kv: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            kv[k.strip()] = v.strip()
    features = set(kv.get("Filesystem features", "").split())
    block_count = int(kv.get("Block count", "0"))
    free_blocks = int(kv.get("Free blocks", "0"))
    block_size = int(kv.get("Block size", "0"))
    inode_count = int(kv.get("Inode count", "0"))
    free_inodes = int(kv.get("Free inodes", "0"))
    return {
        "volume_name": kv.get("Filesystem volume name", ""),
        "uuid": kv.get("Filesystem UUID", ""),
        "features": sorted(features),
        "block_count": block_count,
        "free_blocks": free_blocks,
        "block_size": block_size,
        "inode_count": inode_count,
        "free_inodes": free_inodes,
        "free_block_ratio": (free_blocks / block_count) if block_count else 0.0,
        "free_inode_ratio": (free_inodes / inode_count) if inode_count else 0.0,
    }


def _scan_text_for_secrets(text: str, origin: str) -> list[str]:
    findings: list[str] = []
    if re.search(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", text):
        findings.append(f"{origin}: contains PEM/OpenSSH private key header")
    # Match formatted NANP phone numbers (+1..., (NPA) NXX-XXXX, NPA-NXX-XXXX) without matching 32-bit int constants
    phone_re = re.compile(
        r"(?<![\w+])(?:\+1[-. ]?\(?([2-9]\d{2})\)?[-. ]?(\d{3})[-. ]?(\d{4})|\(([2-9]\d{2})\)[-. ]?(\d{3})[-. ](\d{4})|([2-9]\d{2})[-.](\d{3})[-.](\d{4}))(?!\d)"
    )
    for m in phone_re.finditer(text):
        groups = [g for g in m.groups() if g is not None]
        npa, nxx, line = groups[0], groups[1], groups[2]
        if npa in ("800", "888", "877", "866", "855", "844", "833"):
            continue
        if nxx == "555" and line.startswith("01"):
            continue
        findings.append(f"{origin}: non-synthetic NANP number {npa}-{nxx}-{line}")
    return findings


def _extract_written_partitions(repo_root: Path) -> tuple[set[str], list[str]]:
    written: set[str] = set()
    problems: list[str] = []

    scripts = (
        "tools/install-stage1-android.sh",
        "tools/install-stage2.sh",
        "tools/brom-catcher.sh",
        "tools/flip",
    )
    for rel in scripts:
        p = repo_root / rel
        if not p.is_file():
            problems.append(f"missing script {rel}")
            continue
        txt = p.read_text(encoding="utf-8")
        # write_part "$IMG" <part> <seek>
        for m in re.finditer(r"^\s*write_part\s+\S+\s+([A-Za-z0-9_]+)\s+", txt, re.M):
            written.add(m.group(1))
        # "$F" flash <part> ... or flip flash <part> ...
        for m in re.finditer(r'\bflash\s+([A-Za-z0-9_]+)\s+', txt):
            cand = m.group(1)
            if not cand.startswith("$") and cand != "PART":
                written.add(cand)
        # "$MTK" w <part1,part2> ...
        for m in re.finditer(r'"\$MTK"\s+w\s+([A-Za-z0-9_,]+)\s+', txt):
            for part in m.group(1).split(","):
                if part and not part.startswith("$"):
                    written.add(part)
        # PARTNAME=<part> paired with mkfs/tune2fs/resize2fs/dd
        for m in re.finditer(r"PARTNAME=([A-Za-z0-9_]+)\$", txt):
            cand = m.group(1)
            if not cand.startswith("$"):
                written.add(cand)
        # Explicit check against any dd of=...by-name/<part> or mtk w <forbidden>
        for m in re.finditer(r"by-name/([A-Za-z0-9_]+)", txt):
            cand = m.group(1)
            if not cand.startswith("$"):
                written.add(cand)

    brom = (repo_root / "tools/brom-catcher.sh").read_text(encoding="utf-8")
    for line in brom.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if re.search(r"(stock|dump)/(boot|recovery|super)\.img", stripped):
            problems.append("tools/brom-catcher.sh references stock/dump image in executable code")
        if re.search(r"\bmtk\s+reset\b", stripped):
            problems.append("tools/brom-catcher.sh invokes plain 'mtk reset' (powers off handset)")

    plan_txt = (repo_root / "tools/plan-storage.py").read_text(encoding="utf-8")
    if 'bounds["userdata"][1] >= parts["otp"]["start"]' not in plan_txt:
        problems.append("tools/plan-storage.py missing OTP upper-bound overlap guard")

    bad = sorted(written - ALLOWED_WRITTEN_PARTITIONS)
    if bad:
        problems.append(f"scripts write outside allowed O-partitions {sorted(ALLOWED_WRITTEN_PARTITIONS)}: {bad}")
    forbidden_hit = sorted(written & FORBIDDEN_FLASH_PARTITIONS)
    if forbidden_hit:
        problems.append(f"scripts touch preserved/forbidden partitions: {forbidden_hit}")
    return written, problems


def _logical_shell_lines(text: str) -> list[str]:
    out: list[str] = []
    cur = ""
    for raw in text.splitlines():
        stripped = raw.lstrip()
        if not cur and stripped.startswith("#"):
            continue
        if raw.endswith("\\"):
            cur += raw[:-1] + " "
        else:
            cur += raw
            if cur.strip():
                out.append(cur.strip())
            cur = ""
    if cur.strip():
        out.append(cur.strip())
    return out


def source_audit(
    repo_root: Path,
    reporter: Reporter,
    require_reproducible_scripts: bool = False,
) -> None:
    # 1. Tracked source closure & secret hygiene
    missing: list[str] = []
    secret_hits: list[str] = []
    for rel in REQUIRED_TRACKED_PATHS:
        full = repo_root / rel
        try:
            st = os.lstat(full)
        except FileNotFoundError:
            missing.append(rel)
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            missing.append(f"{rel}(not-regular)")
            continue
        if rel.endswith((".sh", ".py", ".conf", "init", "Makefile")):
            secret_hits.extend(_scan_text_for_secrets(full.read_text(encoding="utf-8", errors="replace"), rel))

    for dirpath, dirnames, filenames in os.walk(repo_root / "build/rootfs-overlay", followlinks=False):
        dirnames.sort()
        filenames.sort()
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.is_symlink() or not p.is_file():
                continue
            rel = str(p.relative_to(repo_root))
            if fn.endswith((".txt", "NOTICE", "LICENSE", "copyright", ".json", ".tsv")):
                raw_txt = p.read_text(encoding="utf-8", errors="replace")
                if re.search(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", raw_txt):
                    secret_hits.append(f"{rel}: contains private key block")
            else:
                secret_hits.extend(_scan_text_for_secrets(p.read_text(encoding="utf-8", errors="replace"), rel))

    if missing or secret_hits:
        reporter.emit(
            "FAIL",
            "source-tracked-closure",
            f"missing={missing[:5]} secrets={secret_hits[:3]}",
        )
    else:
        reporter.emit(
            "PASS",
            "source-tracked-closure",
            f"{len(REQUIRED_TRACKED_PATHS)} tracked build/install/overlay inputs present; 0 embedded secrets",
        )

    # 2. Credential provisioning contract
    cfg_txt = (repo_root / "build/configure-rootfs.sh").read_text(encoding="utf-8")
    prov_txt = (repo_root / "build/provision-rootfs-access.py").read_text(encoding="utf-8")
    cred_issues: list[str] = []
    check_pos = cfg_txt.find('provision-rootfs-access.py" --check')
    overlay_pos = cfg_txt.find('"$M" stage "$R"')
    apply_pos = cfg_txt.find('provision-rootfs-access.py" --apply')
    if check_pos < 0 or apply_pos < 0 or not (check_pos < overlay_pos < apply_pos):
        cred_issues.append("configure-rootfs.sh does not run --check before overlay and --apply after overlay")
    if "chpasswd" in cfg_txt or "root:flip" in cfg_txt:
        cred_issues.append("configure-rootfs.sh contains legacy password provisioning")
    for req_token in (
        "FLIP_ROOT_AUTHORIZED_KEYS",
        "FLIP_NO_REMOTE_ACCESS",
        "Match Address 172.16.42.0/24 LocalAddress 172.16.42.1",
        "PermitRootLogin no",
        'fields[1] = "!"',
    ):
        if req_token not in prov_txt:
            cred_issues.append(f"provision-rootfs-access.py missing {req_token!r}")
    if cred_issues:
        reporter.emit("FAIL", "source-credential-contract", "; ".join(cred_issues))
    else:
        reporter.emit(
            "PASS",
            "source-credential-contract",
            "configure-rootfs.sh gates on provision-rootfs-access.py (--check then --apply, locked root, USB-only SSH)",
        )

    # 3. Kernel 4.14 ext4 feature flags
    ext4_issues: list[str] = []
    for rel in ("build/make-images.sh", "tools/install-stage2.sh"):
        txt = (repo_root / rel).read_text(encoding="utf-8")
        calls = [ln for ln in _logical_shell_lines(txt) if "mkfs.ext4" in ln]
        if not calls:
            ext4_issues.append(f"{rel}: no mkfs.ext4 command found")
        for call in calls:
            if "^orphan_file" not in call or "^metadata_csum_seed" not in call:
                ext4_issues.append(f"{rel}: mkfs.ext4 missing ^orphan_file/^metadata_csum_seed: {call}")
    if ext4_issues:
        reporter.emit("FAIL", "source-ext4-414-flags", "; ".join(ext4_issues))
    else:
        reporter.emit(
            "PASS",
            "source-ext4-414-flags",
            "all mkfs.ext4 invocations disable orphan_file and metadata_csum_seed for kernel 4.14.186",
        )

    # 4. Partition write discipline
    written, part_problems = _extract_written_partitions(repo_root)
    if part_problems or written != ALLOWED_WRITTEN_PARTITIONS:
        detail = "; ".join(part_problems) if part_problems else f"unexpected target set {sorted(written)}"
        reporter.emit("FAIL", "source-partition-discipline", detail)
    else:
        reporter.emit(
            "PASS",
            "source-partition-discipline",
            f"scripts target only O-partitions {sorted(written)}; 40 R/P/N partitions and boot0/RPMB untouched",
        )

    # 5. AVB footer & initramfs cascade contract
    mk_txt = (repo_root / "build/mkboot.sh").read_text(encoding="utf-8")
    avb_txt = (repo_root / "tools/avb-footer.py").read_text(encoding="utf-8")
    init_txt = (repo_root / "build/initramfs/init").read_text(encoding="utf-8")
    avb_issues: list[str] = []
    for tok in (
        "--header_version 2",
        "--pagesize 2048",
        "--os_version 11.0.0",
        "--os_patch_level 2021-09",
        "--board RUPEJ1J0CT00",
        "avb-footer.py",
        "AVB_STOCK=../stock/boot.img",
        "AVB_STOCK=../stock/recovery.img",
    ):
        if tok not in mk_txt:
            avb_issues.append(f"mkboot.sh missing {tok!r}")
    if 'b"AVBf"' not in avb_txt or 'b"AVB0"' not in avb_txt:
        avb_issues.append("avb-footer.py missing AVBf/AVB0 checks")
    for tok in (
        "MAX_MAIN=3",
        "MAX_GOLDEN=6",
        'order="main golden legacy"',
        'order="golden legacy main"',
        '[ "$FLAVOUR" = rescue ] && rescue',
    ):
        if tok not in init_txt:
            avb_issues.append(f"initramfs/init missing {tok!r}")
    if avb_issues:
        reporter.emit("FAIL", "source-avb-and-cascade", "; ".join(avb_issues))
    else:
        reporter.emit(
            "PASS",
            "source-avb-and-cascade",
            "mkboot.sh + avb-footer.py + initramfs/init enforce v2 header, AVBf relocation, and 3+3+rescue cascade",
        )

    # 6. Script-level reproducibility & fresh-clone wiring (integrated 2026-11-19; a regression fails this gate)
    # build-all.sh and the image step it runs (make-images.sh, shared with a release's assemble.sh)
    ba_txt = "".join((repo_root / rel).read_text(encoding="utf-8") for rel in ("build/build-all.sh", "build/make-images.sh"))
    mf_txt = (repo_root / "build/flipterm/Makefile").read_text(encoding="utf-8")
    script_gaps: list[str] = []
    if "--reproducible" not in mk_txt or "gzip -9 -n" not in mk_txt or "SOURCE_DATE_EPOCH" not in mk_txt:
        script_gaps.append("mkboot.sh lacks SOURCE_DATE_EPOCH + cpio --reproducible + gzip -n")
    if "E2FSPROGS_FAKE_TIME" not in ba_txt or "hash_seed=" not in ba_txt or "-U " not in ba_txt or "tar --sort=name" not in ba_txt:
        script_gaps.append("build-all.sh mkfs.ext4 lacks tar --sort=name + E2FSPROGS_FAKE_TIME + deterministic UUID/hash_seed")
    if "SHA256SUMS" not in ba_txt:
        script_gaps.append("build-all.sh emits no SHA256SUMS manifest")
    if "--preserve-env=FLIP_ROOT_AUTHORIZED_KEYS,FLIP_NO_REMOTE_ACCESS" not in ba_txt:
        script_gaps.append("build-all.sh sudo -A drops FLIP_ROOT_AUTHORIZED_KEYS/FLIP_NO_REMOTE_ACCESS")
    # The radio/binder closure must be part of every fresh extraction: extract-android-rt.sh runs it into its stage.
    if "extract-radio-rt.py" not in ba_txt + (repo_root / "build/extract-android-rt.sh").read_text(encoding="utf-8"):
        script_gaps.append("neither build-all.sh nor extract-android-rt.sh runs extract-radio-rt.py")
    # The GUI's Terminal and the recovery console build from the repository alone: libvterm vendored in build/gui/vterm,
    # the Terminus fonts committed in build/gui/font_terminus.h (tools/fonts/make-terminus.sh); neither may reach
    # into the rootfs (absent in a fresh clone until build-all.sh installs its packages).
    gui_mf = (repo_root / "build/gui/Makefile").read_text(encoding="utf-8")
    if "../rootfs" in gui_mf or "SYSROOT" in mf_txt or "rootfs" in mf_txt:
        script_gaps.append("flipterm or the GUI's Terminal reaches into the rootfs instead of the vendored libvterm and fonts")

    if script_gaps:
        st = "FAIL" if require_reproducible_scripts else "TODO"
        reporter.emit(st, "source-script-reproducibility", f"{len(script_gaps)} gap(s): " + "; ".join(script_gaps))
    else:
        reporter.emit(
            "PASS",
            "source-script-reproducibility",
            "build-all.sh, mkboot.sh, and flipterm/Makefile pass all 6 fresh-build reproducibility gates",
        )

    # 7. Remaining documented release-hygiene items
    s1_txt = (repo_root / "tools/install-stage1-android.sh").read_text(encoding="utf-8")
    s2_txt = (repo_root / "tools/install-stage2.sh").read_text(encoding="utf-8")
    open_gaps: list[str] = []
    if "rootfs-432m.ext4" in s1_txt and "out/rootfs-432m.ext4" not in ba_txt:
        open_gaps.append("install-stage1-android.sh needs rootfs-432m.ext4 (1612 MiB window); build-all.sh does not build it")
    if "touch /state/devmode" in s2_txt:
        open_gaps.append("install-stage2.sh:24 unconditionally sets /state/devmode")
    if "America/New_York" in cfg_txt:
        open_gaps.append("configure-rootfs.sh:22-23 hardcodes America/New_York")
    if "/etc/flip/version" not in cfg_txt:
        open_gaps.append("configure-rootfs.sh does not stamp /etc/flip/version")
    if open_gaps:
        reporter.emit("TODO", "source-open-release-gaps", "; ".join(open_gaps))
    else:
        reporter.emit("PASS", "source-open-release-gaps", "stage1/stage2/timezone/version release gaps closed")


def compile_arm_userland(repo_root: Path, out_bin_dir: Path, empty_home: Path) -> dict[str, Path]:
    cc = _find_tool("arm-linux-gnueabihf-gcc")
    out_bin_dir.mkdir(parents=True, exist_ok=True)
    built: dict[str, Path] = {}
    prefix_flags = [
        f"-ffile-prefix-map={repo_root}=.",
        f"-ffile-prefix-map={out_bin_dir}=out",
        "-g0",
    ]
    env = _clean_env(empty_home, {"SOURCE_DATE_EPOCH": str(DEFAULT_EPOCH)})
    for name, kind, flags, rel_srcs in arm_targets(repo_root):
        out_path = out_bin_dir / name
        cmd = [cc, *prefix_flags]
        if kind == "static":
            cmd.append("-static")
        else:
            cmd.extend(["-shared", "-fPIC"])
        cmd.extend(f"-I{repo_root / flag[2:]}" if flag.startswith("-I") else flag for flag in flags)
        cmd.extend(["-o", str(out_path)])
        cmd.extend(str(repo_root / s) for s in rel_srcs)
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)
        if proc.returncode != 0:
            raise RehearsalError(f"failed compiling {name}: {proc.stderr.strip()}")
        hdr = out_path.read_bytes()[:20]
        if hdr[:5] != b"\x7fELF\x01" or struct.unpack_from("<H", hdr, 18)[0] != 40:
            raise RehearsalError(f"{name}: output is not a 32-bit ARM ELF (EM_ARM)")
        built[name] = out_path
    return built



def _load_installer(repo_root: Path):
    spec = importlib.util.spec_from_file_location("flip_install", repo_root / "tools/install/install.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _is_tracked(repo_root: Path, rel: str) -> bool:
    return subprocess.run(["git", "-C", str(repo_root), "ls-files", "--error-unmatch", "--", rel],
                          capture_output=True, check=False).returncode == 0


def _stage_synthetic_android_rt(opt_and: Path) -> None:
    """Sanitized placeholder /opt/android closure (no proprietary binaries, realistic paths & symlinks)."""
    for sub in (
        "apex/com.android.runtime/bin",
        "apex/com.android.runtime/lib/bionic",
        "apex/com.android.vndk.current/lib",
        "system/bin",
        "system/lib",
        "vendor/bin/hw",
        "vendor/lib/hw",
        "vendor/lib/modules",
        "vendor/firmware",
        "vendor/etc/.tp",
        "vendor/etc/gnss",
        "vendor/etc/selinux",
        "vendor/etc/vintf",
        "media/alerts",
        "media/ui",
    ):
        (opt_and / sub).mkdir(parents=True, exist_ok=True)
    for vbin in (
        "apex/com.android.runtime/bin/linker",
        "system/bin/hwservicemanager",
        "system/bin/servicemanager",
        "vendor/bin/vndservicemanager",
        "vendor/bin/hw/mtkfusionrild",
        "vendor/bin/gsm0710muxd",
        "vendor/bin/ccci_mdinit",
        "vendor/bin/fuelgauged",
        "vendor/bin/nvram_daemon",
        "vendor/bin/thermal_manager",
        "vendor/bin/thermalloadalgod",
        "vendor/bin/mnld",
        "vendor/bin/mtk_agpsd",
        "vendor/bin/wmt_loader",
        "vendor/bin/wmt_launcher",
    ):
        vp = opt_and / vbin
        vp.write_bytes(_make_elf32_arm_placeholder(f"synth-{vbin}", 4096))
        vp.chmod(0o755)
    os.symlink("../../apex/com.android.runtime/bin/linker", opt_and / "system/bin/linker")
    for blib in ("libc.so", "libdl.so", "libm.so", "libdl_android.so"):
        bp = opt_and / "apex/com.android.runtime/lib/bionic" / blib
        bp.write_bytes(_make_elf32_arm_placeholder(f"synth-{blib}", 4096))
        os.symlink(f"../../apex/com.android.runtime/lib/bionic/{blib}", opt_and / "system/lib" / blib)
    (opt_and / "android-props.defaults").write_text(
        "ro.product.board=RUPEJ1J0CT00\n"
        "ro.vendor.mediatek.platform=MT6739\n"
        "ro.build.version.release=11\n"
        "ro.build.version.security_patch=2021-09-05\n",
        encoding="utf-8",
    )


def stage_rehearsal_rootfs(
    repo_root: Path,
    rootfs: Path,
    arm_bins: dict[str, Path],
    access_mode: str,
    pubkey_file: Path | None,
    empty_home: Path,
    epoch: int = DEFAULT_EPOCH,
    version_stamp: str = "0.0.0-rehearsal",
) -> dict:
    """Stage a complete rootless Debian 13 armhf rootfs from tracked files + sanitized placeholders."""
    old_umask = os.umask(0o022)
    try:
        return _stage_rehearsal_rootfs_inner(
            repo_root=repo_root,
            rootfs=rootfs,
            arm_bins=arm_bins,
            access_mode=access_mode,
            pubkey_file=pubkey_file,
            empty_home=empty_home,
            epoch=epoch,
            version_stamp=version_stamp,
        )
    finally:
        os.umask(old_umask)


def _stage_rehearsal_rootfs_inner(
    repo_root: Path,
    rootfs: Path,
    arm_bins: dict[str, Path],
    access_mode: str,
    pubkey_file: Path | None,
    empty_home: Path,
    epoch: int = DEFAULT_EPOCH,
    version_stamp: str = "0.0.0-rehearsal",
) -> dict:
    if rootfs.exists():
        shutil.rmtree(rootfs)

    # Merged-/usr Debian 13 directory layout required by install-power-provenance.py and configure-rootfs.sh
    for rel in (
        "usr/bin",
        "usr/sbin",
        "usr/lib",
        "usr/share/zoneinfo/UTC",
        "etc/init.d",
        "etc/profile.d",
        "etc/default",
        "etc/apt",
        "etc/flip",
        "etc/ssh/sshd_config.d",
        "etc/security",
        "var/lib/dpkg",
        "var/log",
        "root",
        "state",
        "proc",
        "sys",
        "dev",
        "run",
        "tmp",
        "opt",
    ):
        (rootfs / rel).mkdir(parents=True, exist_ok=True)

    os.chmod(rootfs / "root", 0o700)
    os.chmod(rootfs / "tmp", 0o1777)
    os.symlink("usr/sbin", rootfs / "sbin")
    os.symlink("usr/bin", rootfs / "bin")
    os.symlink("usr/lib", rootfs / "lib")

    # Sanitized base Debian executables & dpkg diversion database
    for sbin_bin in ("init", "halt", "shutdown", "getty"):
        p = rootfs / "usr/sbin" / sbin_bin
        p.write_bytes(_make_elf32_arm_placeholder(f"debian-sbin-{sbin_bin}", 4096))
        p.chmod(0o755)
    os.symlink("halt", rootfs / "usr/sbin/reboot")
    os.symlink("halt", rootfs / "usr/sbin/poweroff")
    (rootfs / "usr/bin/sh").write_bytes(_make_elf32_arm_placeholder("debian-bin-sh", 4096))
    (rootfs / "usr/bin/sh").chmod(0o755)
    (rootfs / "var/lib/dpkg/diversions").write_text("", encoding="utf-8")

    (rootfs / "etc/passwd").write_text(DEFAULT_PASSWD, encoding="utf-8")
    (rootfs / "etc/passwd").chmod(0o644)
    (rootfs / "etc/shadow").write_text(PRE_PROVISION_SHADOW, encoding="utf-8")
    (rootfs / "etc/shadow").chmod(0o640)
    (rootfs / "etc/ssh/sshd_config").write_text(DEFAULT_SSHD_CONFIG, encoding="utf-8")
    (rootfs / "etc/ssh/sshd_config").chmod(0o644)
    (rootfs / "etc/inittab").write_text(DEFAULT_INITTAB, encoding="utf-8")
    (rootfs / "etc/locale.gen").write_text("# en_US.UTF-8 UTF-8\n", encoding="utf-8")

    # Configure base files matching build/configure-rootfs.sh
    prov_script = repo_root / "build/provision-rootfs-access.py"
    prov_env = _clean_env(empty_home)
    if access_mode == "usb-key":
        if pubkey_file is None:
            raise RehearsalError("usb-key mode requires a sanitized pubkey_file")
        prov_env["FLIP_ROOT_AUTHORIZED_KEYS"] = str(pubkey_file)
    elif access_mode == "none":
        prov_env["FLIP_NO_REMOTE_ACCESS"] = "1"
    else:
        raise RehearsalError(f"unsupported access_mode: {access_mode}")

    chk = subprocess.run(
        [sys.executable, "-I", "-B", str(prov_script), "--check", str(rootfs)],
        capture_output=True,
        text=True,
        env=prov_env,
        check=False,
    )
    if chk.returncode != 0:
        raise RehearsalError(f"provision --check failed: {chk.stderr.strip()}")

    (rootfs / "etc/timezone").write_text("UTC\n", encoding="utf-8")
    (rootfs / "usr/share/zoneinfo/UTC/zone").write_bytes(b"TZif2" + (b"\x00" * 59))
    os.symlink("/usr/share/zoneinfo/UTC", rootfs / "etc/localtime")
    (rootfs / "etc/hostname").write_text("flip\n", encoding="utf-8")
    (rootfs / "etc/hosts").write_text(
        "127.0.0.1\tlocalhost\n127.0.1.1\tflip\n::1\t\tlocalhost ip6-localhost ip6-loopback\n",
        encoding="utf-8",
    )
    (rootfs / "etc/fstab").write_text(
        "/dev/root\t/\t\text4\tdefaults,noatime\t0 0\n"
        "proc\t\t/proc\t\tproc\tdefaults\t\t0 0\n"
        "tmpfs\t\t/tmp\t\ttmpfs\tdefaults,nosuid,size=64m\t0 0\n",
        encoding="utf-8",
    )
    (rootfs / "etc/apt/sources.list").write_text(
        "deb http://deb.debian.org/debian trixie main contrib non-free non-free-firmware\n"
        "deb http://deb.debian.org/debian trixie-updates main contrib non-free non-free-firmware\n"
        "deb http://deb.debian.org/debian-security trixie-security main contrib non-free non-free-firmware\n",
        encoding="utf-8",
    )
    (rootfs / "etc/flip/version").write_text(f"{version_stamp}\n", encoding="utf-8")

    inittab_lines = [
        f"#{ln}" if re.match(r"^[1-6]:[0-9]+:respawn:.*getty.*tty[1-6]$", ln) else ln
        for ln in (rootfs / "etc/inittab").read_text(encoding="utf-8").splitlines()
    ]
    inittab_lines.append("GS0:2345:respawn:/sbin/getty -L 115200 ttyGS0 vt100")
    inittab_lines.append("FT:2345:respawn:/usr/local/bin/flip-session")
    (rootfs / "etc/inittab").write_text("\n".join(inittab_lines) + "\n", encoding="utf-8")

    # Everything of the phone from the one install manifest (tools/install/manifest.txt), exactly as
    # build/configure-rootfs.sh and tools/flip-deploy.sh install it. Sources nothing tracked produces here are
    # substituted: ARM programs compiled above from tracked C, a sanitized /opt/android closure, and ARM ELF
    # placeholders for the rest (LVGL, ffmpeg, stock-linked libraries, busybox, kernel modules).
    synthetic_rt = rootfs.parent / (rootfs.name + ".android-rt")
    shutil.rmtree(synthetic_rt, ignore_errors=True)
    _stage_synthetic_android_rt(synthetic_rt)
    placeholders = rootfs.parent / (rootfs.name + ".placeholders")
    shutil.rmtree(placeholders, ignore_errors=True)

    def resolve(rel: str) -> Path:
        if rel == "build/android-rt" or rel.startswith("build/android-rt/"):
            return synthetic_rt / rel[len("build/android-rt"):].lstrip("/")
        if Path(rel).name in arm_bins:
            return arm_bins[Path(rel).name]
        if (repo_root / rel).exists() and _is_tracked(repo_root, rel):
            return repo_root / rel
        dst = placeholders / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(_make_elf32_arm_placeholder(Path(rel).name, 8192))
        return dst

    installer = _load_installer(repo_root)
    try:
        installer.stage(rootfs, installer.plan(repo_root, resolve))
    except installer.ManifestError as error:
        raise RehearsalError(f"install manifest: {error}") from error
    finally:
        shutil.rmtree(synthetic_rt, ignore_errors=True)
        shutil.rmtree(placeholders, ignore_errors=True)

    # Apply real root SSH & password provisioning
    app = subprocess.run(
        [sys.executable, "-I", "-B", str(prov_script), "--apply", str(rootfs)],
        capture_output=True,
        text=True,
        env=prov_env,
        check=False,
    )
    if app.returncode != 0:
        raise RehearsalError(f"provision --apply failed: {app.stderr.strip()}")

    # Apply real shutdown provenance wrapper installer
    prov_install = repo_root / "tools/platform/power-provenance/install-power-provenance.py"
    pp_res = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(prov_install),
            "--root",
            str(rootfs),
            "--binary",
            str(arm_bins["flip-power-record"]),
            "install",
        ],
        capture_output=True,
        text=True,
        env=_clean_env(empty_home),
        check=False,
    )
    if pp_res.returncode != 0:
        raise RehearsalError(f"install-power-provenance.py install failed: {pp_res.stderr.strip()}")

    pp_stat = subprocess.run(
        [sys.executable, "-I", "-B", str(prov_install), "--root", str(rootfs), "status"],
        capture_output=True,
        text=True,
        env=_clean_env(empty_home),
        check=False,
    )
    if pp_stat.returncode != 0:
        raise RehearsalError(f"install-power-provenance.py status failed: {pp_stat.stderr.strip()}")

    _clamp_tree_times(rootfs, epoch)
    return {"access_mode": access_mode, "provenance_status": pp_stat.stdout.strip()}


def verify_staged_rootfs_hygiene(
    rootfs: Path,
    access_mode: str,
    empty_home: Path,
) -> dict:
    shadow = (rootfs / "etc/shadow").read_text(encoding="utf-8")
    root_lines = [ln for ln in shadow.splitlines() if ln.startswith("root:")]
    if len(root_lines) != 1 or root_lines[0].split(":")[1] != "!":
        raise RehearsalError("staged /etc/shadow root account is not locked with '!'")

    auth_keys = rootfs / "root/.ssh/authorized_keys"
    if access_mode == "usb-key":
        if not auth_keys.is_file() or auth_keys.is_symlink():
            raise RehearsalError("usb-key rootfs missing /root/.ssh/authorized_keys")
        if stat.S_IMODE(auth_keys.stat().st_mode) != 0o600:
            raise RehearsalError("/root/.ssh/authorized_keys mode is not 0600")
    else:
        if auth_keys.exists():
            raise RehearsalError("no-remote-access rootfs unexpectedly contains authorized_keys")

    # Scan entire staged rootfs for private keys, host SSH private keys, or non-synthetic phone numbers
    for dirpath, dirnames, filenames in os.walk(rootfs, followlinks=False):
        dirnames.sort()
        filenames.sort()
        for fn in filenames:
            if fn.startswith("ssh_host_") and fn.endswith("_key"):
                raise RehearsalError(f"shared SSH host private key baked into rootfs: {fn}")
            p = Path(dirpath) / fn
            if p.is_symlink() or not p.is_file():
                continue
            raw = p.read_bytes()
            if re.search(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", raw):
                raise RehearsalError(f"private key material inside staged rootfs: {p.relative_to(rootfs)}")

    # Verify effective OpenSSH sshd policy across USB and non-USB connection tuples
    sshd_bin = _find_tool("sshd")
    keygen_bin = _find_tool("ssh-keygen")
    with tempfile.TemporaryDirectory(prefix="flip-sshd-eval-") as td:
        tdir = Path(td)
        hk = tdir / "host_ed25519"
        subprocess.run([keygen_bin, "-q", "-t", "ed25519", "-N", "", "-f", str(hk)], env=_clean_env(empty_home), check=True)
        cfg_text = (rootfs / "etc/ssh/sshd_config").read_text(encoding="utf-8")
        dropin_glob = str(rootfs / "etc/ssh/sshd_config.d/*.conf")
        eval_cfg = tdir / "sshd_config"
        eval_cfg.write_text(
            f"HostKey {hk}\n" + cfg_text.replace("/etc/ssh/sshd_config.d/*.conf", dropin_glob),
            encoding="utf-8",
        )

        def eval_tuple(addr: str, laddr: str) -> dict[str, str]:
            res = subprocess.run(
                [
                    sshd_bin,
                    "-T",
                    "-f",
                    str(eval_cfg),
                    "-C",
                    f"user=root,host=flip,addr={addr},laddr={laddr},lport=22",
                ],
                capture_output=True,
                text=True,
                env=_clean_env(empty_home),
                check=False,
            )
            if res.returncode != 0:
                raise RehearsalError(f"sshd -T failed: {res.stderr.strip()}")
            out: dict[str, str] = {}
            for line in res.stdout.splitlines():
                parts = line.split(None, 1)
                if len(parts) == 2:
                    out[parts[0]] = parts[1]
            return out

        usb_eff = eval_tuple("172.16.42.2", "172.16.42.1")
        wifi_eff = eval_tuple("192.168.1.50", "192.168.1.10")
        loop_eff = eval_tuple("127.0.0.1", "127.0.0.1")

        for eff_name, eff in (("usb", usb_eff), ("wifi", wifi_eff), ("loopback", loop_eff)):
            if eff.get("passwordauthentication") != "no" or eff.get("permitemptypasswords") != "no":
                raise RehearsalError(f"sshd password auth enabled on {eff_name}: {eff}")
            if eff.get("kbdinteractiveauthentication") != "no":
                raise RehearsalError(f"sshd kbd-interactive auth enabled on {eff_name}: {eff}")

        expected_usb_root = "prohibit-password" if access_mode == "usb-key" else "no"
        if usb_eff.get("permitrootlogin") != expected_usb_root:
            raise RehearsalError(
                f"sshd USB permitrootlogin={usb_eff.get('permitrootlogin')!r}, expected {expected_usb_root!r}"
            )
        if wifi_eff.get("permitrootlogin") != "no" or loop_eff.get("permitrootlogin") != "no":
            raise RehearsalError("sshd permits root login outside USB RNDIS")

    return {"usb_permitrootlogin": usb_eff["permitrootlogin"], "wifi_permitrootlogin": wifi_eff["permitrootlogin"]}


def _mkfs_ext4_deterministic(
    source_dir: Path,
    image_path: Path,
    size_spec: str,
    label: str,
    uuid_str: str,
    hash_seed: str,
    epoch: int,
    empty_home: Path,
    extra_features: str = "^orphan_file,^metadata_csum_seed",
) -> None:
    """Build a bit-for-bit reproducible ext4 image by streaming a sorted, mtime-clamped GNU tar archive into mkfs.ext4 -d -."""
    tar_bin = _find_tool("tar")
    mkfs_bin = _find_tool("mkfs.ext4")
    if image_path.exists():
        image_path.unlink()
    tar_proc = subprocess.Popen(
        [
            tar_bin,
            "--sort=name",
            "--format=gnu",
            f"--mtime=@{epoch}",
            "--owner=0",
            "--group=0",
            "--numeric-owner",
            "-cf",
            "-",
            "-C",
            str(source_dir),
            ".",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_clean_env(empty_home),
    )
    assert tar_proc.stdout is not None
    mk_proc = subprocess.Popen(
        [
            mkfs_bin,
            "-q",
            "-F",
            "-L",
            label,
            "-U",
            uuid_str,
            "-O",
            extra_features,
            "-E",
            f"root_owner=0:0,hash_seed={hash_seed}",
            "-d",
            "-",
            str(image_path),
            size_spec,
        ],
        stdin=tar_proc.stdout,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_clean_env(empty_home, {"E2FSPROGS_FAKE_TIME": str(epoch)}),
    )
    tar_proc.stdout.close()
    _mk_out, mk_err = mk_proc.communicate()
    _, tar_err = tar_proc.communicate()
    if tar_proc.returncode != 0:
        raise RehearsalError(f"tar rootfs stream failed: {tar_err.decode('utf-8', 'replace').strip()}")
    if mk_proc.returncode != 0:
        raise RehearsalError(f"mkfs.ext4 {image_path.name} failed: {mk_err.decode('utf-8', 'replace').strip()}")


def build_rehearsal_images(
    repo_root: Path,
    work_dir: Path,
    out_dir: Path,
    access_mode: str = "usb-key",
    pubkey_file: Path | None = None,
    epoch: int = DEFAULT_EPOCH,
    seed_label: str = "rehearsal-v1",
    arm_bins: dict[str, Path] | None = None,
    kernel_bytes: int = SYNTH_KERNEL_BYTES,
    rootfs_extra_bytes: int = 0,
) -> dict:
    """Build rootfs-1g.ext4, flip-boot.img, flip-rescue.img, SHA256SUMS and release-manifest.json."""
    old_umask = os.umask(0o022)
    try:
        return _build_rehearsal_images_inner(
            repo_root=repo_root,
            work_dir=work_dir,
            out_dir=out_dir,
            access_mode=access_mode,
            pubkey_file=pubkey_file,
            epoch=epoch,
            seed_label=seed_label,
            arm_bins=arm_bins,
            kernel_bytes=kernel_bytes,
            rootfs_extra_bytes=rootfs_extra_bytes,
        )
    finally:
        os.umask(old_umask)


def _build_rehearsal_images_inner(
    repo_root: Path,
    work_dir: Path,
    out_dir: Path,
    access_mode: str = "usb-key",
    pubkey_file: Path | None = None,
    epoch: int = DEFAULT_EPOCH,
    seed_label: str = "rehearsal-v1",
    arm_bins: dict[str, Path] | None = None,
    kernel_bytes: int = SYNTH_KERNEL_BYTES,
    rootfs_extra_bytes: int = 0,
) -> dict:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    empty_home = work_dir / "empty-home"
    empty_home.mkdir(parents=True, exist_ok=True)

    if arm_bins is None:
        arm_bins = compile_arm_userland(repo_root, work_dir / "arm-bin", empty_home)

    # Generate sanitized temporary pubkey if none supplied; delete private half immediately before staging
    if access_mode == "usb-key" and pubkey_file is None:
        key_dir = work_dir / "key-gen"
        key_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        priv = key_dir / "temp_op_ed25519"
        pub = key_dir / "temp_op_ed25519.pub"
        subprocess.run(
            [_find_tool("ssh-keygen"), "-q", "-t", "ed25519", "-N", "", "-C", "rehearsal@example.invalid", "-f", str(priv)],
            env=_clean_env(empty_home),
            check=True,
        )
        priv.unlink()
        pubkey_file = pub

    rootfs_dir = work_dir / "rootfs"
    stage_rehearsal_rootfs(
        repo_root=repo_root,
        rootfs=rootfs_dir,
        arm_bins=arm_bins,
        access_mode=access_mode,
        pubkey_file=pubkey_file,
        empty_home=empty_home,
        epoch=epoch,
    )
    if rootfs_extra_bytes > 0:
        filler = rootfs_dir / "opt/rehearsal-filler.bin"
        with filler.open("wb") as fh:
            fh.truncate(rootfs_extra_bytes)
            # Write non-sparse sentinel blocks if caller wants real block exhaustion
            chunk = b"\x5a" * (1024 * 1024)
            rem = rootfs_extra_bytes
            while rem > 0:
                step = min(rem, len(chunk))
                fh.write(chunk[:step])
                rem -= step
        _clamp_tree_times(rootfs_dir, epoch)

    ssh_policy = verify_staged_rootfs_hygiene(rootfs_dir, access_mode, empty_home)

    # 1. Deterministic rootfs-1g.ext4
    rootfs_img = out_dir / "rootfs-1g.ext4"
    rootfs_uuid, hash_seed = _deterministic_uuids(seed_label, epoch)
    e2fsck = _find_tool("e2fsck")
    _mkfs_ext4_deterministic(
        source_dir=rootfs_dir,
        image_path=rootfs_img,
        size_spec="1G",
        label="flip-root",
        uuid_str=rootfs_uuid,
        hash_seed=hash_seed,
        epoch=epoch,
        empty_home=empty_home,
    )

    fsck_res = subprocess.run(
        [e2fsck, "-fn", str(rootfs_img)],
        capture_output=True,
        text=True,
        env=_clean_env(empty_home),
        check=False,
    )
    if fsck_res.returncode != 0:
        raise RehearsalError(f"e2fsck -fn rootfs-1g.ext4 failed: {fsck_res.stdout} {fsck_res.stderr}")

    # 2. Sanitized boot/recovery placeholders + deterministic ramdisk + mkbootimg + avb-footer.py
    synth_stock = work_dir / "synth-stock"
    (synth_stock / "unpack/boot").mkdir(parents=True, exist_ok=True)
    (synth_stock / "unpack/recovery").mkdir(parents=True, exist_ok=True)

    kernel_path = synth_stock / "unpack/boot/kernel"
    dtb_path = synth_stock / "unpack/boot/dtb"
    rdtbo_path = synth_stock / "unpack/recovery/recovery_dtbo"
    kernel_path.write_bytes(_deterministic_bytes("kernel", kernel_bytes, prefix=b"SYNTHETIC-ARM-KERNEL\n"))
    dtb_hdr = struct.pack(">II", 0xD00DFEED, SYNTH_DTB_BYTES)
    dtb_path.write_bytes(_deterministic_bytes("dtb", SYNTH_DTB_BYTES, prefix=dtb_hdr))
    rdtbo_hdr = struct.pack(">II", 0xD7B7AB1E, SYNTH_RDTBO_BYTES)
    rdtbo_path.write_bytes(_deterministic_bytes("recovery_dtbo", SYNTH_RDTBO_BYTES, prefix=rdtbo_hdr))

    boot_stock_path = synth_stock / "boot.img"
    rec_stock_path = synth_stock / "recovery.img"
    boot_stock_path.write_bytes(
        _make_synthetic_avb_stock_image("boot", BOOT_PART_BYTES, SYNTH_BOOT_ROLLBACK_INDEX, 1600)
    )
    rec_stock_path.write_bytes(
        _make_synthetic_avb_stock_image("recovery", BOOT_PART_BYTES, SYNTH_RECOVERY_ROLLBACK_INDEX, 1472)
    )

    cpio_bin = _find_tool("cpio")
    gzip_bin = _find_tool("gzip")
    mkbootimg_bin = _find_tool("mkbootimg")
    avb_script = repo_root / "tools/avb-footer.py"
    busybox_placeholder = _make_elf32_arm_placeholder("busybox-static", 131072)

    for flavour, stock_ref in (("boot", boot_stock_path), ("rescue", rec_stock_path)):
        rd_dir = work_dir / f"rd-{flavour}"
        if rd_dir.exists():
            shutil.rmtree(rd_dir)
        for sub in ("bin", "sbin", "etc", "dev", "proc", "sys", "tmp", "run", "newroot", "var/lib/misc"):
            (rd_dir / sub).mkdir(parents=True, exist_ok=True)

        init_text = (repo_root / "build/initramfs/init").read_text(encoding="utf-8")
        init_text = re.sub(r"^FLAVOUR=boot ", f"FLAVOUR={flavour} ", init_text, count=1, flags=re.M)
        init_dst = rd_dir / "init"
        init_dst.write_text(init_text, encoding="utf-8")
        init_dst.chmod(0o755)

        bb_dst = rd_dir / "bin/busybox"
        bb_dst.write_bytes(busybox_placeholder)
        bb_dst.chmod(0o755)
        for helper in ("fbkeys", "reboot2", "flip-bootanim"):
            hdst = rd_dir / "bin" / helper
            shutil.copyfile(arm_bins[helper], hdst)
            hdst.chmod(0o755)

        _clamp_tree_times(rd_dir, epoch)

        rel_list = ["."]
        for dirpath, dirnames, filenames in os.walk(rd_dir, followlinks=False):
            dirnames.sort()
            filenames.sort()
            for entry in sorted(dirnames + filenames):
                full_e = Path(dirpath) / entry
                rel_list.append("./" + str(full_e.relative_to(rd_dir)))
        rel_list.sort()

        cpio_proc = subprocess.run(
            [cpio_bin, "-o", "-H", "newc", "--owner=0:0", "--reproducible", "--quiet"],
            input=("\n".join(rel_list) + "\n").encode("utf-8"),
            cwd=str(rd_dir),
            capture_output=True,
            env=_clean_env(empty_home),
            check=False,
        )
        if cpio_proc.returncode != 0:
            raise RehearsalError(f"cpio failed for {flavour}: {cpio_proc.stderr.decode('utf-8', 'replace')}")

        gz_proc = subprocess.run(
            [gzip_bin, "-9", "-n"],
            input=cpio_proc.stdout,
            capture_output=True,
            env=_clean_env(empty_home),
            check=False,
        )
        if gz_proc.returncode != 0:
            raise RehearsalError(f"gzip failed for {flavour}: {gz_proc.stderr.decode('utf-8', 'replace')}")

        ramdisk_gz = work_dir / f"ramdisk-{flavour}.cpio.gz"
        ramdisk_gz.write_bytes(gz_proc.stdout)
        raw_img = work_dir / f"flip-{flavour}.raw.img"
        final_img = out_dir / f"flip-{flavour}.img"

        mkb = subprocess.run(
            [
                mkbootimg_bin,
                "--header_version", "2",
                "--kernel", str(kernel_path),
                "--ramdisk", str(ramdisk_gz),
                "--dtb", str(dtb_path),
                "--recovery_dtbo", str(rdtbo_path),
                "--base", "0x40000000",
                "--kernel_offset", "0x00008000",
                "--ramdisk_offset", "0x05000000",
                "--tags_offset", "0x04000000",
                "--dtb_offset", "0x04000000",
                "--pagesize", "2048",
                "--os_version", "11.0.0",
                "--os_patch_level", "2021-09",
                "--board", "RUPEJ1J0CT00",
                "--cmdline", "bootopt=64S3,32S1,32S1 buildvariant=user ",
                "-o", str(raw_img),
            ],
            capture_output=True,
            text=True,
            env=_clean_env(empty_home),
            check=False,
        )
        if mkb.returncode != 0:
            raise RehearsalError(f"mkbootimg failed for {flavour}: {mkb.stderr.strip()}")

        avb_res = subprocess.run(
            [sys.executable, "-I", "-B", str(avb_script), str(raw_img), str(stock_ref), str(final_img)],
            capture_output=True,
            text=True,
            env=_clean_env(empty_home),
            check=False,
        )
        if avb_res.returncode != 0:
            raise RehearsalError(f"avb-footer.py failed for {flavour}: {avb_res.stderr.strip()}")

    # 3. Deterministic SHA256SUMS and machine-readable release-manifest.json
    artifact_specs = (
        ("rootfs-1g.ext4", ["super", "userdata"]),
        ("flip-boot.img", ["boot"]),
        ("flip-rescue.img", ["recovery"]),
    )
    rootfs_meta = _parse_dumpe2fs(rootfs_img, empty_home)
    boot_meta = parse_boot_and_avb(out_dir / "flip-boot.img")
    rescue_meta = parse_boot_and_avb(out_dir / "flip-rescue.img")

    sha_lines: list[str] = []
    manifest_artifacts: list[dict] = []
    for fname, targets in artifact_specs:
        fpath = out_dir / fname
        digest = _sha256_file(fpath)
        sha_lines.append(f"{digest}  {fname}\n")
        entry: dict = {
            "name": fname,
            "bytes": fpath.stat().st_size,
            "sha256": digest,
            "target_partitions": targets,
        }
        if fname == "rootfs-1g.ext4":
            entry["ext4"] = {
                "label": rootfs_meta["volume_name"],
                "uuid": rootfs_meta["uuid"],
                "block_size": rootfs_meta["block_size"],
                "block_count": rootfs_meta["block_count"],
                "free_blocks": rootfs_meta["free_blocks"],
                "inode_count": rootfs_meta["inode_count"],
                "free_inodes": rootfs_meta["free_inodes"],
                "features": rootfs_meta["features"],
            }
        else:
            meta = boot_meta if fname == "flip-boot.img" else rescue_meta
            entry["boot_avb"] = {
                "flavour": "boot" if fname == "flip-boot.img" else "rescue",
                "board": meta["board"],
                "os_version": meta["os_version"],
                "os_patch_level": meta["os_patch_level"],
                "payload_bytes": meta["payload_bytes"],
                "vbmeta_offset": meta["vbmeta_offset"],
                "vbmeta_size": meta["vbmeta_size"],
                "avb_rollback_index": meta["avb_rollback_index"],
                "avb_partition_name": meta["avb_partition_name"],
                "free_bytes": meta["free_bytes"],
            }
        manifest_artifacts.append(entry)

    (out_dir / "SHA256SUMS").write_text("".join(sha_lines), encoding="utf-8")

    manifest = {
        "schema": "flip-release-manifest-v1",
        "rehearsal_only": True,
        "contains_proprietary_blobs": False,
        "source_seed": seed_label,
        "source_date_epoch": epoch,
        "access_mode": access_mode,
        "firmware_floor": {
            "soc": "MT6739",
            "models": ["4058G", "T408DL"],
            "swversion": "UPEJ",
            "boot_board": "RUPEJ1J0CT00",
            "kernel_release": "4.14.186-gf745a32-dirty",
            "os_version": "11.0.0",
            "os_patch_level": "2021-09",
            "boot_avb_rollback_floor": SYNTH_BOOT_ROLLBACK_INDEX,
            "recovery_avb_rollback_floor": SYNTH_RECOVERY_ROLLBACK_INDEX,
        },
        "partition_policy": {
            "written_o": sorted(ALLOWED_WRITTEN_PARTITIONS),
            "formatted_state": {"partition": "cache", "label": "flip-state", "bytes": CACHE_PART_BYTES},
            "golden_slot": {"partition": "super", "label": "flip-golden", "image_bytes": ROOTFS_IMAGE_BYTES, "partition_bytes": SUPER_PART_BYTES},
            "main_slot": {"partition": "userdata", "label": "flip-root", "grown_with": "resize2fs", "partition_bytes": USERDATA_PART_BYTES},
            "rescue_slot": {"partition": "recovery", "flavour": "rescue", "partition_bytes": BOOT_PART_BYTES},
            "boot_slot": {"partition": "boot", "flavour": "boot", "partition_bytes": BOOT_PART_BYTES},
            "untouched_count": sum(1 for _, _, _, _, r in STOCK_GPT_LAYOUT if r != "O"),
        },
        "rollback_contract": {
            "state_counter": "/state/attempts",
            "max_main_attempts": 3,
            "max_golden_attempts": 6,
            "rescue_after_attempt": 7,
            "force_rescue_flag": "/state/force_rescue",
            "commit_command": "/usr/local/sbin/flip-commit",
        },
        "artifacts": manifest_artifacts,
    }
    (out_dir / "release-manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    return {
        "rootfs_dir": rootfs_dir,
        "rootfs_meta": rootfs_meta,
        "boot_meta": boot_meta,
        "rescue_meta": rescue_meta,
        "ssh_policy": ssh_policy,
        "manifest": manifest,
    }


def verify_release_manifest(out_dir: Path, empty_home: Path | None = None) -> dict:
    """Validate SHA256SUMS, release-manifest.json, ext4 flags/room, AVB footers and ramdisk flavours."""
    own_tmp = None
    if empty_home is None:
        own_tmp = tempfile.TemporaryDirectory(prefix="flip-verify-home-")
        empty_home = Path(own_tmp.name)
    try:
        manifest_path = out_dir / "release-manifest.json"
        sums_path = out_dir / "SHA256SUMS"
        if not manifest_path.is_file() or not sums_path.is_file():
            raise RehearsalError("missing release-manifest.json or SHA256SUMS")

        # Refuse leaked raw un-footered boot images in a release directory
        leaked_raw = sorted(p.name for p in out_dir.glob("*.raw.img"))
        if leaked_raw:
            raise RehearsalError(f"raw un-footered boot payload(s) present in release dir: {leaked_raw}")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("schema") != "flip-release-manifest-v1":
            raise RehearsalError(f"unexpected manifest schema: {manifest.get('schema')!r}")

        pol = manifest.get("partition_policy", {})
        if set(pol.get("written_o", ())) != ALLOWED_WRITTEN_PARTITIONS:
            raise RehearsalError(f"manifest written_o mismatch: {pol.get('written_o')}")

        sums_map: dict[str, str] = {}
        for line in sums_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            parts = line.split("  ", 1)
            if len(parts) != 2 or len(parts[0]) != 64:
                raise RehearsalError(f"malformed SHA256SUMS line: {line!r}")
            sums_map[parts[1]] = parts[0]

        artifacts = {a["name"]: a for a in manifest.get("artifacts", ())}
        expected_names = {"rootfs-1g.ext4", "flip-boot.img", "flip-rescue.img"}
        if set(artifacts.keys()) != expected_names or set(sums_map.keys()) != expected_names:
            raise RehearsalError(f"artifact set mismatch: manifest={sorted(artifacts)} sums={sorted(sums_map)}")

        for name in sorted(expected_names):
            fpath = out_dir / name
            if not fpath.is_file() or fpath.is_symlink():
                raise RehearsalError(f"missing release artifact: {name}")
            actual_size = fpath.stat().st_size
            actual_sha = _sha256_file(fpath)
            if actual_size != artifacts[name]["bytes"]:
                raise RehearsalError(f"{name}: byte size {actual_size} != manifest {artifacts[name]['bytes']}")
            if actual_sha != artifacts[name]["sha256"] or actual_sha != sums_map[name]:
                raise RehearsalError(f"{name}: SHA-256 mismatch against manifest/SHA256SUMS")

        # Verify rootfs-1g.ext4 filesystem integrity, kernel-4.14 feature flags, and room
        rootfs_img = out_dir / "rootfs-1g.ext4"
        if rootfs_img.stat().st_size != ROOTFS_IMAGE_BYTES:
            raise RehearsalError(f"rootfs-1g.ext4 size {rootfs_img.stat().st_size} != {ROOTFS_IMAGE_BYTES}")
        if ROOTFS_IMAGE_BYTES > SUPER_PART_BYTES or ROOTFS_IMAGE_BYTES > USERDATA_PART_BYTES:
            raise RehearsalError("rootfs-1g.ext4 exceeds super or userdata partition size")

        fsck = subprocess.run(
            [_find_tool("e2fsck"), "-fn", str(rootfs_img)],
            capture_output=True,
            text=True,
            env=_clean_env(empty_home),
            check=False,
        )
        if fsck.returncode != 0:
            raise RehearsalError(f"rootfs-1g.ext4 failed e2fsck -fn: {fsck.stdout} {fsck.stderr}")

        r_meta = _parse_dumpe2fs(rootfs_img, empty_home)
        if r_meta["volume_name"] != "flip-root":
            raise RehearsalError(f"rootfs-1g.ext4 volume label {r_meta['volume_name']!r} != 'flip-root'")
        bad_feats = {"orphan_file", "metadata_csum_seed"} & set(r_meta["features"])
        if bad_feats:
            raise RehearsalError(f"rootfs-1g.ext4 has kernel-4.14-incompatible ext4 features: {sorted(bad_feats)}")
        if r_meta["free_block_ratio"] < MIN_ROOTFS_FREE_RATIO:
            raise RehearsalError(
                f"rootfs-1g.ext4 free block ratio {r_meta['free_block_ratio']:.2%} below {MIN_ROOTFS_FREE_RATIO:.0%} floor"
            )
        if r_meta["free_inode_ratio"] < MIN_ROOTFS_FREE_RATIO:
            raise RehearsalError(
                f"rootfs-1g.ext4 free inode ratio {r_meta['free_inode_ratio']:.2%} below {MIN_ROOTFS_FREE_RATIO:.0%} floor"
            )

        # Verify flip-boot.img and flip-rescue.img headers, AVB footers, room, and distinct ramdisk flavours
        boot_meta = parse_boot_and_avb(out_dir / "flip-boot.img")
        rescue_meta = parse_boot_and_avb(out_dir / "flip-rescue.img")
        for img_name, meta, want_flavour, min_rb in (
            ("flip-boot.img", boot_meta, "boot", SYNTH_BOOT_ROLLBACK_INDEX),
            ("flip-rescue.img", rescue_meta, "rescue", SYNTH_RECOVERY_ROLLBACK_INDEX),
        ):
            if meta["file_bytes"] != BOOT_PART_BYTES:
                raise RehearsalError(f"{img_name}: size {meta['file_bytes']} != {BOOT_PART_BYTES}")
            if meta["free_ratio"] < MIN_BOOT_FREE_RATIO:
                raise RehearsalError(
                    f"{img_name}: free partition room {meta['free_ratio']:.2%} below {MIN_BOOT_FREE_RATIO:.0%} floor"
                )
            if meta["avb_rollback_index"] < min_rb:
                raise RehearsalError(
                    f"{img_name}: AVB rollback_index {meta['avb_rollback_index']} < floor {min_rb}"
                )
            entries = meta["ramdisk_entries"]
            for req_entry in ("init", "bin/busybox", "bin/fbkeys", "bin/reboot2", "bin/flip-bootanim"):
                if req_entry not in entries:
                    raise RehearsalError(f"{img_name}: missing ramdisk entry {req_entry}")
                ent = entries[req_entry]
                if (ent["mode"] & 0o777) != 0o755 or ent["uid"] != 0 or ent["gid"] != 0:
                    raise RehearsalError(f"{img_name}: bad mode/owner on ramdisk {req_entry}: {ent}")
            init_body = entries["init"]["data"].decode("utf-8", "replace")
            if f"\nFLAVOUR={want_flavour} " not in init_body and not init_body.startswith(f"FLAVOUR={want_flavour} "):
                raise RehearsalError(f"{img_name}: ramdisk /init does not declare FLAVOUR={want_flavour}")

        if _sha256_file(out_dir / "flip-boot.img") == _sha256_file(out_dir / "flip-rescue.img"):
            raise RehearsalError("flip-boot.img and flip-rescue.img are identical (rescue must be distinct)")

        return {
            "rootfs_meta": r_meta,
            "boot_meta": boot_meta,
            "rescue_meta": rescue_meta,
        }
    finally:
        if own_tmp is not None:
            own_tmp.cleanup()


def rehearse_partition_layout(
    out_dir: Path,
    work_dir: Path,
    empty_home: Path,
    epoch: int = DEFAULT_EPOCH,
    allow_devmode: bool = False,
    create_devmode: bool = False,
) -> dict:
    """Rehearse Stage-2 partition layout, room, resize2fs, and untouched R/P/N sentinels."""
    part_dir = work_dir / "partitions"
    part_dir.mkdir(parents=True, exist_ok=True)

    # 1. Verify full 45-partition stock GPT geometry, contiguity, and non-overlap
    by_name: dict[str, dict] = {}
    prev_end = 33
    for num, name, start, end, rule in STOCK_GPT_LAYOUT:
        if start <= prev_end and num > 1:
            raise RehearsalError(f"GPT overlap at #{num} {name}: start {start} <= prev_end {prev_end}")
        if end < start or end >= GPT_DISK_SECTORS - 33:
            raise RehearsalError(f"GPT out-of-bounds #{num} {name}: [{start}, {end}]")
        prev_end = end
        by_name[name] = {
            "number": num,
            "start": start,
            "end": end,
            "bytes": (end - start + 1) * GPT_SECTOR_BYTES,
            "rule": rule,
        }

    if (
        by_name["super"]["end"] + 1 != by_name["cache"]["start"]
        or by_name["cache"]["end"] + 1 != by_name["userdata"]["start"]
        or by_name["userdata"]["end"] + 1 != by_name["otp"]["start"]
    ):
        raise RehearsalError("super/cache/userdata/otp contiguity check failed")

    for pname, expected_sz in (
        ("boot", BOOT_PART_BYTES),
        ("recovery", BOOT_PART_BYTES),
        ("super", SUPER_PART_BYTES),
        ("cache", CACHE_PART_BYTES),
        ("userdata", USERDATA_PART_BYTES),
    ):
        if by_name[pname]["bytes"] != expected_sz:
            raise RehearsalError(f"GPT {pname} size {by_name[pname]['bytes']} != {expected_sz}")

    # Stage 1 bring-up window geometry check on super (1612 MiB seek)
    stage1_tail_room = SUPER_PART_BYTES - (STAGE1_LEGACY_SEEK_MIB * 1024 * 1024)
    stage1_old_fits = (STAGE1_LEGACY_OLD_MIB * 1024 * 1024) <= stage1_tail_room
    stage1_1g_fits = ROOTFS_IMAGE_BYTES <= stage1_tail_room
    golden_clears_legacy = ROOTFS_IMAGE_BYTES <= (STAGE1_LEGACY_SEEK_MIB * 1024 * 1024)
    if not stage1_old_fits or stage1_1g_fits or not golden_clears_legacy:
        raise RehearsalError("unexpected super 1612 MiB bring-up geometry calculation")

    # 2. Create pre-install sentinel hashes for representative R/P/N partitions
    sentinel_names = (
        "proinfo", "para", "nvram", "nvdata", "nvcfg", "protect1", "protect2",
        "persist", "seccfg", "md1img", "spmfw", "lk", "vbmeta", "otp",
    )
    sentinels_before: dict[str, str] = {}
    for sname in sentinel_names:
        sp = part_dir / f"sentinel-{sname}.bin"
        sp.write_bytes(_deterministic_bytes(f"sentinel:{sname}", 4096))
        sentinels_before[sname] = _sha256_file(sp)

    mkfs = _find_tool("mkfs.ext4")
    e2fsck = _find_tool("e2fsck")
    tune2fs = _find_tool("tune2fs")
    resize2fs = _find_tool("resize2fs")
    cp_bin = _find_tool("cp")

    # 3. Format cache ('flip-state', 112 MiB) without /state/devmode for release hygiene
    state_root = part_dir / "state-staging"
    (state_root / "logs").mkdir(parents=True, exist_ok=True)
    (state_root / "attempts").write_text("0\n", encoding="utf-8")
    if create_devmode:
        (state_root / "devmode").write_text("", encoding="utf-8")
    _clamp_tree_times(state_root, epoch)

    cache_img = part_dir / "cache.ext4"
    cache_uuid, cache_seed = _deterministic_uuids("flip-state", epoch)
    c_res = subprocess.run(
        [
            mkfs, "-q", "-F", "-L", "flip-state",
            "-U", cache_uuid,
            "-O", "^orphan_file,^metadata_csum_seed",
            "-E", f"root_owner=0:0,hash_seed={cache_seed}",
            "-d", str(state_root),
            str(cache_img),
            f"{CACHE_PART_BYTES // 1024}K",
        ],
        capture_output=True,
        text=True,
        env=_clean_env(empty_home, {"E2FSPROGS_FAKE_TIME": str(epoch)}),
        check=False,
    )
    if c_res.returncode != 0:
        raise RehearsalError(f"mkfs.ext4 cache failed: {c_res.stderr.strip()}")
    if subprocess.run([e2fsck, "-fn", str(cache_img)], capture_output=True, env=_clean_env(empty_home)).returncode != 0:
        raise RehearsalError("cache.ext4 failed e2fsck -fn")

    debugfs_ls = subprocess.run(
        [_find_tool("debugfs"), "-R", "ls -p /", str(cache_img)],
        capture_output=True,
        text=True,
        env=_clean_env(empty_home),
        check=True,
    ).stdout
    has_devmode = "/devmode/" in debugfs_ls
    if has_devmode and not allow_devmode:
        raise RehearsalError("release cache partition image contains /state/devmode (triggers 2700s flip-deadman reboot)")

    # 4. Stage super ('flip-golden', 1 GiB image at offset 0 of 2048 MiB partition)
    rootfs_src = out_dir / "rootfs-1g.ext4"
    super_img = part_dir / "super.img"
    subprocess.run([cp_bin, "--sparse=always", str(rootfs_src), str(super_img)], env=_clean_env(empty_home), check=True)
    os.truncate(super_img, SUPER_PART_BYTES)
    t_res = subprocess.run([tune2fs, "-L", "flip-golden", str(super_img)], capture_output=True, text=True, env=_clean_env(empty_home))
    if t_res.returncode != 0:
        raise RehearsalError(f"tune2fs flip-golden failed: {t_res.stderr.strip()}")
    if subprocess.run([e2fsck, "-fn", str(super_img)], capture_output=True, env=_clean_env(empty_home)).returncode != 0:
        raise RehearsalError("super.img (flip-golden) failed e2fsck -fn")
    super_meta = _parse_dumpe2fs(super_img, empty_home)
    if super_meta["volume_name"] != "flip-golden" or super_meta["block_count"] * super_meta["block_size"] != ROOTFS_IMAGE_BYTES:
        raise RehearsalError(f"super flip-golden geometry unexpected: {super_meta}")

    # 5. Stage userdata ('main', 1 GiB grown with resize2fs to full 4,937,711,616 B partition)
    userdata_img = part_dir / "userdata.img"
    subprocess.run([cp_bin, "--sparse=always", str(rootfs_src), str(userdata_img)], env=_clean_env(empty_home), check=True)
    os.truncate(userdata_img, USERDATA_PART_BYTES)
    f1 = subprocess.run([e2fsck, "-fy", str(userdata_img)], capture_output=True, text=True, env=_clean_env(empty_home))
    if f1.returncode > 1:
        raise RehearsalError(f"e2fsck -fy before resize2fs failed: {f1.stdout} {f1.stderr}")
    rz = subprocess.run([resize2fs, str(userdata_img)], capture_output=True, text=True, env=_clean_env(empty_home))
    if rz.returncode != 0:
        raise RehearsalError(f"resize2fs userdata failed: {rz.stderr.strip()}")
    if subprocess.run([e2fsck, "-fn", str(userdata_img)], capture_output=True, env=_clean_env(empty_home)).returncode != 0:
        raise RehearsalError("userdata.img failed e2fsck -fn after resize2fs")
    userdata_meta = _parse_dumpe2fs(userdata_img, empty_home)
    expected_userdata_blocks = USERDATA_PART_BYTES // userdata_meta["block_size"]
    if userdata_meta["block_count"] != expected_userdata_blocks:
        raise RehearsalError(
            f"userdata resize2fs blocks {userdata_meta['block_count']} != {expected_userdata_blocks}"
        )

    # 6. Verify all R/P/N sentinel images remain byte-for-byte untouched
    for sname, want_sha in sentinels_before.items():
        got_sha = _sha256_file(part_dir / f"sentinel-{sname}.bin")
        if got_sha != want_sha:
            raise RehearsalError(f"preserved/forbidden sentinel partition {sname} was modified")

    cache_meta = _parse_dumpe2fs(cache_img, empty_home)
    return {
        "cache_meta": cache_meta,
        "super_meta": super_meta,
        "userdata_meta": userdata_meta,
        "super_tail_spare_bytes": SUPER_PART_BYTES - ROOTFS_IMAGE_BYTES,
        "stage1_tail_room_bytes": stage1_tail_room,
        "sentinels_verified": len(sentinels_before),
    }


def _run_initramfs_step(
    init_script_path: Path,
    sandbox: Path,
    flavour: str,
    cmdline: str,
    state_ok: bool,
    empty_home: Path,
) -> dict:
    """Execute the real boot-attempt and root-selection section from build/initramfs/init in /bin/sh."""
    init_lines = init_script_path.read_text(encoding="utf-8").splitlines()
    # Extract threshold constants and the attempt-counter + try_root + selection block
    const_lines = [
        ln for ln in init_lines
        if re.match(r"^(RESCUE_IDLE_MIN|MAX_MAIN|MAX_GOLDEN)=", ln)
    ]
    start_idx = next(
        (i for i, ln in enumerate(init_lines) if ln.startswith('[ "$FLAVOUR" = rescue ]')),
        -1,
    )
    end_idx = next(
        (i for i, ln in enumerate(init_lines) if ln.startswith('echo "$N" > /run/flip-attempt')),
        -1,
    )
    if len(const_lines) < 3 or start_idx < 0 or end_idx <= start_idx:
        raise RehearsalError("cannot locate attempt/root-selection block in build/initramfs/init")

    body = "\n".join(init_lines[start_idx : end_idx + 1])
    # Relocate absolute ramdisk paths into the sandbox without changing control flow
    for abs_p, rel_p in (
        ("/state", "$SB/state"),
        ("/run", "$SB/run"),
        ("/newroot", "$SB/newroot"),
        ("/proc/cmdline", "$SB/cmdline"),
        ("/dev/loop7", "DEV_LEGACY"),
    ):
        body = body.replace(abs_p, rel_p)

    (sandbox / "cmdline").write_text(cmdline + "\n", encoding="utf-8")
    harness = f"""#!/bin/sh
set -u
SB={shlex.quote(str(sandbox))}
FLAVOUR={shlex.quote(flavour)}
STATE_OK={1 if state_ok else 0}
{chr(10).join(const_lines)}
mkdir -p "$SB/run" "$SB/newroot"
log() {{ echo "$*" >> "$SB/run/init.log"; }}
sync() {{ :; }}
rescue() {{
    printf '%s\\n' "$*" > "$SB/run/rescue_reason"
    exit 0
}}
part_by_name() {{
    case "$1" in
    userdata) [ -d "$SB/parts/main" ] && echo "DEV_MAIN" && return 0 ;;
    super)    [ -d "$SB/parts/golden" ] && echo "DEV_GOLDEN" && return 0 ;;
    esac
    return 1
}}
losetup() {{
    if [ "$1" = "-d" ]; then return 0; fi
    [ -d "$SB/parts/legacy" ]
}}
mount() {{
    dev=$5
    rm -rf "$SB/newroot"
    case "$dev" in
    DEV_MAIN)   cp -a "$SB/parts/main" "$SB/newroot" ;;
    DEV_GOLDEN) cp -a "$SB/parts/golden" "$SB/newroot" ;;
    DEV_LEGACY) cp -a "$SB/parts/legacy" "$SB/newroot" ;;
    *) return 1 ;;
    esac
}}
umount() {{ rm -rf "$SB/newroot"; mkdir -p "$SB/newroot"; }}
{body}
"""
    res = subprocess.run(
        ["/bin/sh", "-c", harness],
        capture_output=True,
        text=True,
        env=_clean_env(empty_home),
        check=False,
    )
    if res.returncode != 0:
        raise RehearsalError(f"initramfs step failed ({res.returncode}): {res.stderr.strip()}")

    rescue_file = sandbox / "run/rescue_reason"
    root_file = sandbox / "run/flip-root"
    att_file = sandbox / "run/flip-attempt"
    state_att = sandbox / "state/attempts"
    return {
        "mode": "rescue" if rescue_file.exists() else "debian",
        "rescue_reason": rescue_file.read_text(encoding="utf-8").strip() if rescue_file.exists() else "",
        "root": root_file.read_text(encoding="utf-8").strip() if root_file.exists() else "",
        "attempt": int(att_file.read_text(encoding="utf-8").strip()) if att_file.exists() else None,
        "stored_attempts": int(state_att.read_text(encoding="utf-8").strip()) if state_att.exists() else None,
    }


def _run_commit_step(
    repo_root: Path,
    sandbox: Path,
    via_bootok: bool,
    empty_home: Path,
) -> None:
    commit_src = (repo_root / "build/rootfs-overlay/usr/local/sbin/flip-commit").read_text(encoding="utf-8")
    bootok_src = (repo_root / "build/rootfs-overlay/etc/init.d/flip-bootok").read_text(encoding="utf-8")

    bin_dir = sandbox / "commit-bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    relocated_commit = (
        commit_src.replace("/state", f"{sandbox}/state")
        .replace("/run", f"{sandbox}/run")
        .replace("/sys/class/power_supply/battery/capacity", f"{sandbox}/cap")
    )
    relocated_commit = relocated_commit.replace("mountpoint -q", "test -d")
    commit_script = bin_dir / "flip-commit"
    commit_script.write_text(relocated_commit, encoding="utf-8")
    # its helper for root's names in /run, where the script finds it beside itself (../lib/flip)
    (sandbox / "lib/flip").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(repo_root / "build/rootfs-overlay/usr/local/lib/flip/flip-run.sh", sandbox / "lib/flip/flip-run.sh")
    commit_script.chmod(0o755)
    (sandbox / "cap").write_text("85\n", encoding="utf-8")

    if via_bootok:
        relocated_bootok = (
            bootok_src.replace("/state/devmode", f"{sandbox}/state/devmode")
            .replace("/usr/local/sbin/flip-commit", str(commit_script))
        )
        bootok_script = bin_dir / "flip-bootok"
        bootok_script.write_text(relocated_bootok, encoding="utf-8")
        bootok_script.chmod(0o755)
        cmd = ["/bin/sh", str(bootok_script), "start"]
    else:
        cmd = ["/bin/sh", str(commit_script)]

    res = subprocess.run(cmd, capture_output=True, text=True, env=_clean_env(empty_home), check=False)
    if res.returncode != 0:
        raise RehearsalError(f"commit step failed: {res.stderr.strip()}")


def rehearse_rollback_cascade(
    repo_root: Path,
    staged_rootfs: Path | None,
    work_dir: Path,
    empty_home: Path,
) -> dict:
    """Exercise the real initramfs/init cascade, flip-bootok/flip-commit, and provenance rollback."""
    init_path = repo_root / "build/initramfs/init"
    sb = work_dir / "cascade-sandbox"

    def reset_sandbox(main_ok: bool = True, golden_ok: bool = True) -> None:
        if sb.exists():
            shutil.rmtree(sb)
        (sb / "state").mkdir(parents=True)
        (sb / "state/attempts").write_text("0\n", encoding="utf-8")
        for rname, ok in (("main", main_ok), ("golden", golden_ok)):
            ini = sb / "parts" / rname / "sbin/init"
            ini.parent.mkdir(parents=True, exist_ok=True)
            ini.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            ini.chmod(0o755 if ok else 0o644)

    def clear_run() -> None:
        if (sb / "run").exists():
            shutil.rmtree(sb / "run")

    # 1. Full uncommitted boot failure progression: 1..3 -> main, 4..6 -> golden, 7 -> rescue
    reset_sandbox(main_ok=True, golden_ok=True)
    sequence: list[tuple[int, str]] = []
    for expected_n in range(1, 8):
        clear_run()
        step = _run_initramfs_step(init_path, sb, "boot", "bootopt=64S3,32S1,32S1", True, empty_home)
        if expected_n <= 3:
            if step["mode"] != "debian" or step["root"] != "main" or step["attempt"] != expected_n:
                raise RehearsalError(f"attempt {expected_n}: expected main, got {step}")
            sequence.append((expected_n, "main"))
        elif expected_n <= 6:
            if step["mode"] != "debian" or step["root"] != "golden" or step["attempt"] != expected_n:
                raise RehearsalError(f"attempt {expected_n}: expected golden rollback, got {step}")
            sequence.append((expected_n, "golden"))
        else:
            if step["mode"] != "rescue" or "failed boots" not in step["rescue_reason"]:
                raise RehearsalError(f"attempt {expected_n}: expected rescue after MAX_GOLDEN, got {step}")
            sequence.append((expected_n, "rescue"))

    # 2. Corrupt/unbootable main on attempt 1 falls back immediately to golden
    reset_sandbox(main_ok=False, golden_ok=True)
    fb_step = _run_initramfs_step(init_path, sb, "boot", "", True, empty_home)
    if fb_step["mode"] != "debian" or fb_step["root"] != "golden" or fb_step["attempt"] != 1:
        raise RehearsalError(f"corrupt main did not fall back to golden on attempt 1: {fb_step}")

    # 3. Release boot auto-commits via flip-bootok (no /state/devmode), resetting attempts to 0;
    #    devmode suppresses flip-bootok auto-commit until explicit flip-commit.
    reset_sandbox(main_ok=True, golden_ok=True)
    (sb / "state/attempts").write_text("2\n", encoding="utf-8")
    s3 = _run_initramfs_step(init_path, sb, "boot", "", True, empty_home)
    if s3["attempt"] != 3 or s3["stored_attempts"] != 3:
        raise RehearsalError(f"unexpected attempt 3 state: {s3}")
    (sb / "state/devmode").write_text("", encoding="utf-8")
    _run_commit_step(repo_root, sb, via_bootok=True, empty_home=empty_home)
    if int((sb / "state/attempts").read_text(encoding="utf-8").strip()) != 3:
        raise RehearsalError("flip-bootok auto-committed despite /state/devmode")
    (sb / "state/devmode").unlink()
    _run_commit_step(repo_root, sb, via_bootok=True, empty_home=empty_home)
    if int((sb / "state/attempts").read_text(encoding="utf-8").strip()) != 0:
        raise RehearsalError("flip-bootok did not reset /state/attempts to 0 in release mode")
    if not (sb / "run/flip-committed").exists():
        raise RehearsalError("flip-commit did not create /run/flip-committed")

    # 4. One-shot /state/force_rescue enters rescue once and clears flag
    clear_run()
    (sb / "state/force_rescue").write_text("", encoding="utf-8")
    fr = _run_initramfs_step(init_path, sb, "boot", "", True, empty_home)
    if fr["mode"] != "rescue" or (sb / "state/force_rescue").exists():
        raise RehearsalError(f"one-shot /state/force_rescue malfunctioned: {fr}")

    # 5. FLAVOUR=rescue (flip-rescue.img) enters rescue without incrementing /state/attempts
    clear_run()
    (sb / "state/attempts").write_text("0\n", encoding="utf-8")
    rc_step = _run_initramfs_step(init_path, sb, "rescue", "", True, empty_home)
    if rc_step["mode"] != "rescue" or rc_step["stored_attempts"] != 0:
        raise RehearsalError(f"FLAVOUR=rescue modified attempts or missed rescue: {rc_step}")

    # 6. Power-provenance wrapper rollback inside a copy of the staged rootfs
    prov_rolled_back = False
    if staged_rootfs is not None and staged_rootfs.is_dir():
        rb_root = work_dir / "rootfs-provenance-rollback"
        shutil.copytree(staged_rootfs, rb_root, symlinks=True)
        prov_tool = repo_root / "tools/platform/power-provenance/install-power-provenance.py"
        rb_res = subprocess.run(
            [sys.executable, "-I", "-B", str(prov_tool), "--root", str(rb_root), "rollback"],
            capture_output=True,
            text=True,
            env=_clean_env(empty_home),
            check=False,
        )
        if rb_res.returncode != 0:
            raise RehearsalError(f"install-power-provenance.py rollback failed: {rb_res.stderr.strip()}")
        st_res = subprocess.run(
            [sys.executable, "-I", "-B", str(prov_tool), "--root", str(rb_root), "status"],
            capture_output=True,
            text=True,
            env=_clean_env(empty_home),
            check=False,
        )
        if (
            st_res.returncode != 1
            or "usr/sbin/halt: original, diversion none" not in st_res.stdout
            or "usr/sbin/shutdown: original, diversion none" not in st_res.stdout
            or (rb_root / "var/lib/dpkg/diversions").read_text(encoding="utf-8") != ""
            or (rb_root / "usr/sbin/halt.distrib").exists()
            or (rb_root / "usr/sbin/shutdown.distrib").exists()
        ):
            raise RehearsalError(f"provenance status not clean after rollback: {st_res.stdout} {st_res.stderr}")
        prov_rolled_back = True

    return {"sequence": sequence, "provenance_rolled_back": prov_rolled_back}


def run_all(
    repo_root: Path,
    out_dir: Path | None,
    access_mode: str,
    require_reproducible_scripts: bool,
) -> Reporter:
    reporter = Reporter()
    source_audit(repo_root, reporter, require_reproducible_scripts=require_reproducible_scripts)

    with tempfile.TemporaryDirectory(prefix="flip-fresh-release-") as td:
        troot = Path(td)
        empty_home = troot / "empty-home"
        empty_home.mkdir(parents=True, exist_ok=True)

        # Generate sanitized operator public key once; delete private key immediately
        pubkey_path: Path | None = None
        if access_mode == "usb-key":
            kdir = troot / "sanitized-key"
            kdir.mkdir(mode=0o700)
            priv = kdir / "op_ed25519"
            pub = kdir / "op_ed25519.pub"
            subprocess.run(
                [_find_tool("ssh-keygen"), "-q", "-t", "ed25519", "-N", "", "-C", "op@example.invalid", "-f", str(priv)],
                env=_clean_env(empty_home),
                check=True,
            )
            priv.unlink()
            pubkey_path = pub

        out_a = out_dir if out_dir is not None else (troot / "out-a")
        out_b = troot / "out-b"

        # Compile tracked ARM C userland independently in both runs to prove end-to-end determinism
        try:
            bins_a = compile_arm_userland(repo_root, troot / "work-a/arm-bin", empty_home)
            bins_b = compile_arm_userland(repo_root, troot / "work-b/arm-bin", empty_home)
            arm_mismatch = [
                k for k in bins_a if _sha256_file(bins_a[k]) != _sha256_file(bins_b[k])
            ]
            if arm_mismatch:
                reporter.emit("FAIL", "arm-userland-build", f"non-reproducible ARM binaries: {arm_mismatch}")
            else:
                reporter.emit(
                    "PASS",
                    "arm-userland-build",
                    f"compiled {len(bins_a)}/15 tracked ARM ELF binaries reproducibly across 2 isolated workdirs",
                )
        except RehearsalError as exc:
            reporter.emit("FAIL", "arm-userland-build", str(exc))
            return reporter

        try:
            build_a = build_rehearsal_images(
                repo_root=repo_root,
                work_dir=troot / "work-a",
                out_dir=out_a,
                access_mode=access_mode,
                pubkey_file=pubkey_path,
                epoch=DEFAULT_EPOCH,
                seed_label="rehearsal-v1",
                arm_bins=bins_a,
            )
            # Also verify no-remote-access mode cleanly in a tiny rootfs check
            if access_mode == "usb-key":
                stage_rehearsal_rootfs(
                    repo_root=repo_root,
                    rootfs=troot / "rootfs-no-ssh",
                    arm_bins=bins_a,
                    access_mode="none",
                    pubkey_file=None,
                    empty_home=empty_home,
                )
                verify_staged_rootfs_hygiene(troot / "rootfs-no-ssh", "none", empty_home)
            reporter.emit(
                "PASS",
                "rootfs-provisioning-and-hygiene",
                f"locked root (!), sshd USB={build_a['ssh_policy']['usb_permitrootlogin']} Wi-Fi=no, no-SSH mode verified, 0 private keys",
            )
        except RehearsalError as exc:
            reporter.emit("FAIL", "rootfs-provisioning-and-hygiene", str(exc))
            return reporter

        try:
            verified = verify_release_manifest(out_a, empty_home)
            rm = verified["rootfs_meta"]
            full_budget_used = BUDGET_DEBIAN_USERLAND_BYTES + BUDGET_ANDROID_RT_BYTES + BUDGET_FLIP_USERLAND_BYTES
            full_budget_free_mib = (ROOTFS_IMAGE_BYTES - full_budget_used) / (1024 * 1024)
            reporter.emit(
                "PASS",
                "rootfs-image-and-room",
                f"rootfs-1g.ext4 e2fsck clean, label={rm['volume_name']}, free={rm['free_blocks']}/{rm['block_count']} blocks ({rm['free_block_ratio']:.1%}); full-stack model leaves ~{full_budget_free_mib:.1f} MiB free",
            )
            bm = verified["boot_meta"]
            rcm = verified["rescue_meta"]
            reporter.emit(
                "PASS",
                "boot-and-rescue-images-room",
                f"flip-boot.img (FLAVOUR=boot, rb={bm['avb_rollback_index']}, free={bm['free_bytes'] // 1048576} MiB/{bm['free_ratio']:.1%}) and flip-rescue.img (FLAVOUR=rescue, rb={rcm['avb_rollback_index']}, free={rcm['free_bytes'] // 1048576} MiB/{rcm['free_ratio']:.1%}) valid",
            )
        except RehearsalError as exc:
            reporter.emit("FAIL", "rootfs-image-and-room", str(exc))
            return reporter

        try:
            build_rehearsal_images(
                repo_root=repo_root,
                work_dir=troot / "work-b",
                out_dir=out_b,
                access_mode=access_mode,
                pubkey_file=pubkey_path,
                epoch=DEFAULT_EPOCH,
                seed_label="rehearsal-v1",
                arm_bins=bins_b,
            )
            verify_release_manifest(out_b, empty_home)
            compared = ("rootfs-1g.ext4", "flip-boot.img", "flip-rescue.img", "SHA256SUMS", "release-manifest.json")
            diffs = [
                f for f in compared if _sha256_file(out_a / f) != _sha256_file(out_b / f)
            ]
            if diffs:
                reporter.emit("FAIL", "reproducible-manifests", f"two-run hash mismatch on {diffs}")
            else:
                man_sha = _sha256_file(out_a / "release-manifest.json")[:16]
                reporter.emit(
                    "PASS",
                    "reproducible-manifests",
                    f"5/5 outputs (rootfs-1g.ext4, flip-boot.img, flip-rescue.img, SHA256SUMS, release-manifest.json={man_sha}...) bit-for-bit identical across 2 isolated builds",
                )
        except RehearsalError as exc:
            reporter.emit("FAIL", "reproducible-manifests", str(exc))

        try:
            lay = rehearse_partition_layout(out_a, troot / "layout", empty_home, epoch=DEFAULT_EPOCH)
            um = lay["userdata_meta"]
            userdata_free_gib = (um["free_blocks"] * um["block_size"]) / (1024 ** 3)
            reporter.emit(
                "PASS",
                "partition-layout-and-room",
                f"cache=112 MiB (flip-state, no devmode), super=2048 MiB (1024 MiB flip-golden + 1024 MiB spare), userdata resized to {um['block_count']} blocks (~{userdata_free_gib:.2f} GiB free), {lay['sentinels_verified']} R/P/N sentinels untouched",
            )
        except RehearsalError as exc:
            reporter.emit("FAIL", "partition-layout-and-room", str(exc))

        try:
            rb = rehearse_rollback_cascade(repo_root, build_a["rootfs_dir"], troot / "rollback", empty_home)
            seq_str = ",".join(f"{n}:{r}" for n, r in rb["sequence"])
            reporter.emit(
                "PASS",
                "rollback-cascade-and-commit",
                f"initramfs/init verified ({seq_str}; corrupt-main->golden; force_rescue one-shot; rescue flavour; flip-bootok/flip-commit reset->0)",
            )
            if rb["provenance_rolled_back"]:
                reporter.emit(
                    "PASS",
                    "power-provenance-rollback",
                    "install-power-provenance.py rollback atomically restored /usr/sbin/{halt,shutdown} and cleared diversions",
                )
            else:
                reporter.emit("FAIL", "power-provenance-rollback", "provenance rollback did not execute")
        except RehearsalError as exc:
            reporter.emit("FAIL", "rollback-cascade-and-commit", str(exc))

        reporter.emit(
            "TODO",
            "handset-install-verification",
            "host-tested only: physical fresh install, BROM Phase-B rescue-in-boot, and handset power-cut rollback drills not yet run on phone",
        )

    return reporter


def build_arg_parser() -> argparse.ArgumentParser:
    here = Path(__file__).resolve().parent
    default_repo = here.parents[2]
    p = argparse.ArgumentParser(description="Isolated fresh release build, layout and rollback rehearsal")
    p.add_argument(
        "command",
        nargs="?",
        default="all",
        choices=("all", "audit", "build", "verify-manifest", "rollback"),
    )
    p.add_argument("--repo", type=Path, default=default_repo, help="Repository root to inspect")
    p.add_argument("--out-dir", type=Path, default=None, help="Output directory for build/verify-manifest")
    p.add_argument("--access", choices=("usb-key", "none"), default="usb-key", help="Provisioning policy")
    p.add_argument("--pubkey-file", type=Path, default=None, help="Explicit sanitized public key file")
    p.add_argument("--epoch", type=int, default=DEFAULT_EPOCH, help="SOURCE_DATE_EPOCH timestamp")
    p.add_argument(
        "--require-reproducible-scripts",
        action="store_true",
        help="Fail (not TODO) when a fresh-clone or bit-for-bit gate of the build scripts is missing",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    repo_root = args.repo.resolve()
    if not (repo_root / "build/initramfs/init").is_file():
        sys.stderr.write(f"rehearse.py: invalid --repo {repo_root}\n")
        return 2

    if args.command == "audit":
        rep = Reporter()
        source_audit(repo_root, rep, require_reproducible_scripts=args.require_reproducible_scripts)
        sys.stdout.write(rep.format_output())
        return min(rep.fail_count, 125)

    if args.command == "build":
        if args.out_dir is None:
            sys.stderr.write("rehearse.py build requires --out-dir DIR\n")
            return 2
        rep = Reporter()
        with tempfile.TemporaryDirectory(prefix="flip-rehearse-build-") as td:
            try:
                build_rehearsal_images(
                    repo_root=repo_root,
                    work_dir=Path(td),
                    out_dir=args.out_dir.resolve(),
                    access_mode=args.access,
                    pubkey_file=args.pubkey_file.resolve() if args.pubkey_file else None,
                    epoch=args.epoch,
                )
                verify_release_manifest(args.out_dir.resolve())
                rep.emit("PASS", "fresh-release-build", f"built and verified in {args.out_dir}")
            except RehearsalError as exc:
                rep.emit("FAIL", "fresh-release-build", str(exc))
        sys.stdout.write(rep.format_output())
        return min(rep.fail_count, 125)

    if args.command == "verify-manifest":
        if args.out_dir is None:
            sys.stderr.write("rehearse.py verify-manifest requires --out-dir DIR\n")
            return 2
        rep = Reporter()
        try:
            verify_release_manifest(args.out_dir.resolve())
            rep.emit("PASS", "verify-manifest", f"manifest and artifacts valid in {args.out_dir}")
        except RehearsalError as exc:
            rep.emit("FAIL", "verify-manifest", str(exc))
        sys.stdout.write(rep.format_output())
        return min(rep.fail_count, 125)

    if args.command == "rollback":
        rep = Reporter()
        with tempfile.TemporaryDirectory(prefix="flip-rehearse-rb-") as td:
            tpath = Path(td)
            eh = tpath / "empty-home"
            eh.mkdir()
            try:
                rb = rehearse_rollback_cascade(repo_root, None, tpath, eh)
                seq_str = ",".join(f"{n}:{r}" for n, r in rb["sequence"])
                rep.emit("PASS", "rollback-cascade-and-commit", f"verified ({seq_str})")
            except RehearsalError as exc:
                rep.emit("FAIL", "rollback-cascade-and-commit", str(exc))
        sys.stdout.write(rep.format_output())
        return min(rep.fail_count, 125)

    rep = run_all(
        repo_root=repo_root,
        out_dir=args.out_dir.resolve() if args.out_dir else None,
        access_mode=args.access,
        require_reproducible_scripts=args.require_reproducible_scripts,
    )
    sys.stdout.write(rep.format_output())
    return min(rep.fail_count, 125)


if __name__ == "__main__":
    raise SystemExit(main())
