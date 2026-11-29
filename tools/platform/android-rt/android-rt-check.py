#!/usr/bin/env python3
"""Refuse an incomplete Android runtime (build/android-rt) before it is packaged into an image.

Usage: android-rt-check.py [--extracted] RUNTIME
       android-rt-check.py --publish STAGE RUNTIME

The runtime is valid only when every stock executable and library that our services start or load is present, every
ELF in it has its DT_NEEDED closure resolved inside the runtime, and the decoded stock tones pass their own checks.
Resolution follows the phone: there is no linker configuration under /opt/android, so the bionic linker uses one
default namespace searching LD_LIBRARY_PATH, then its built-in /system/lib:/odm/lib:/vendor/lib; ld-android.so is
the linker itself. RUNTIME is mapped to the phone's / (configure-rootfs.sh links /system, /vendor and /apex to it).

--extracted   the tree as the extractors leave it: skip what build-all.sh compiles into it (libpropshim.so).
--publish     validate STAGE (--extracted), then make it RUNTIME in one rename next to it; the previous runtime stays
              in place, untouched, until then and is removed after. Nothing is replaced when STAGE is incomplete.
Exit 0 when valid (and published); otherwise exit 1 after naming every missing piece on stderr.
The list below states what the services need (the consumers), independently of how the extractors produce it.
"""
import ctypes
import errno
import os
from pathlib import Path
import shutil
import subprocess
import sys

TOOLS = Path(__file__).resolve().parents[2]
DEFAULT_PATHS = ("/system/lib", "/odm/lib", "/vendor/lib")                    # bionic kDefaultLdPaths (32-bit)
PLATFORM = ("/system/lib", "/vendor/lib")                                     # android-run
VENDOR = ("/vendor/lib", "/apex/com.android.vndk.current/lib", "/system/lib")  # android-radio-run, flip-stock-radio,
#                                                                               flip-camera, flip-bt, flip-audio-native
# Files no entry below names (dlopen'd modules, helpers) are checked with the widest search path any service uses.
ANY = VENDOR
LINKER_SONAME = "ld-android.so"

# (service, phone path or library name, kind, search path). Kinds: exe (ELF executable started by the service),
# lib (ELF library at that path: dlopen or LD_PRELOAD), name (library looked up by name), file (non-empty data),
# built (a library build-all.sh compiles into the runtime; skipped with --extracted).
REQUIRED = [
    ("linker", "/system/bin/linker", "file", None),
    ("properties", "/android-props.defaults", "file", None),                  # configure-rootfs.sh installs it
    ("properties", "libpropshim.so", "built", PLATFORM),                      # LD_PRELOAD of every stock process
    # radio: android-init-services.h, flip-stock-radio, flip-rild.c (dlopen), extract-radio-rt.py (libmtk-rilop)
    *[("radio", "/vendor/bin/" + b, "exe", PLATFORM)
      for b in ("ccci_fsd", "ccci_rpcd", "ccci_mdinit", "gsm0710muxd", "muxreport", "vndservicemanager")],
    ("radio", "/system/bin/hwservicemanager", "exe", PLATFORM),
    ("radio", "/vendor/bin/hw/mtkfusionrild", "exe", VENDOR),
    ("radio", "/apex/com.android.vndk.current/lib/libutils.so", "lib", VENDOR),
    ("radio", "/vendor/lib/libmtk-ril.so", "lib", VENDOR),
    ("radio", "/vendor/lib/libmtk-rilop.so", "lib", VENDOR),
    *[("radio", p, "file", None) for p in (
        "/system/etc/selinux/plat_hwservice_contexts", "/system/etc/selinux/plat_service_contexts",
        "/system/etc/vintf/manifest.xml", "/vendor/etc/selinux/vendor_hwservice_contexts",
        "/vendor/etc/selinux/vendor_service_contexts", "/vendor/etc/selinux/vndservice_contexts",
        "/vendor/etc/vintf/manifest.xml")],
    # emergency numbers and SOS APNs the stock RIL reads itself
    *[("radio", "/vendor/etc/" + f, "file", None) for f in (
        "ecc_list.xml", "ecc_list_preference.xml", "ecc_list_OP01.xml", "ecc_list_OP02.xml", "ecc_list_OP09.xml",
        "ecc_list_OP12.xml", "ecc_list_OP17.xml", "ecc_list_OP18.xml", "ecc_list_OP20.xml", "ecc_list_OP236.xml",
        "vendor-apns-conf.xml")],
    # IMS (flip-ims), NVRAM (flip-nvram), battery (flip-battery), thermal (flip-thermal)
    *[("ims", "/vendor/bin/" + b, "exe", PLATFORM)
      for b in ("volte_md_status", "volte_imsm_93", "volte_stack", "volte_ua", "volte_imcb")],
    ("nvram", "/vendor/bin/nvram_daemon", "exe", PLATFORM),
    ("battery", "/vendor/bin/fuelgauged", "exe", PLATFORM),
    ("battery", "/vendor/lib/libfgauge_gm30.so", "lib", PLATFORM),
    ("thermal", "/vendor/bin/thermal", "exe", PLATFORM),                    # native init "thermal": modem RF temperature
    ("thermal", "/vendor/bin/thermal_manager", "exe", PLATFORM),
    ("thermal", "/vendor/bin/thermalloadalgod", "exe", PLATFORM),
    ("thermal", "/vendor/lib/libmtcloader.so", "lib", PLATFORM),
    ("thermal", "/vendor/lib/libthermalalgo.so", "lib", PLATFORM),
    ("thermal", "/vendor/etc/.tp/thermal.conf", "file", None),
    # Trustonic TEE registry (flip-tee): without it the kernel's RPMB session opener polls every 10 ms
    ("tee", "/vendor/bin/mcDriverDaemon", "exe", PLATFORM),
    *[("tee", "/vendor/app/mcRegistry/" + f, "file", None)
      for f in ("020f0000000000000000000000000000.drbin", "05120000000000000000000000000000.drbin")],
    # Wi-Fi and Bluetooth (flip-wifi, flip-bt, flip-bt-chip.c dlopen)
    *[("wifi", "/vendor/bin/" + b, "exe", PLATFORM) for b in ("wmt_loader", "wmt_launcher", "wlan_assistant")],
    *[("wifi", "/vendor/lib/modules/" + m, "file", None)
      for m in ("wmt_drv.ko", "wmt_chrdev_wifi.ko", "wlan_drv_gen2.ko", "bt_drv.ko")],
    *[("wifi", "/vendor/firmware/" + f, "file", None) for f in ("WMT_SOC.cfg", "BT_FW.cfg")],
    ("bluetooth", "/vendor/lib/libbt-vendor.so", "lib", VENDOR),
    ("bluetooth", "/vendor/lib/libbluetooth_mtk.so", "lib", VENDOR),
    # audio (flip-audiod.c dlopen; the HAL's own dlopen set, extract-stock-audio.py)
    ("audio", "/vendor/lib/hw/audio.primary.mt6739.so", "lib", VENDOR),
    *[("audio", n, "name", VENDOR) for n in (
        "libaudiocustparam_vendor.so", "libaudio_param_parser-vnd.so", "libspeech_enh_lib.so",
        "libaudiocompensationfilter_vendor.so", "libaudiocomponentengine_vendor.so", "libaudiofmtconv.so",
        "libcvsd_mtk.so", "libmsbc_mtk.so", "libbluetooth_mtk_pure.so", "libxml2.so")],
    *[("audio", "/vendor/etc/" + f, "file", None) for f in (
        "audio_device.xml", "audio_policy_configuration.xml", "aurisys_config.xml")],
    # camera (flip-camera.c services and LD paths; flip-camera-probe.c / -session.cpp dlopen)
    *[("camera", "/vendor/bin/hw/" + b, "exe", VENDOR) for b in (
        "android.hardware.graphics.allocator@4.0-service-mediatek", "vendor.mediatek.hardware.mtkpower@1.0-service")],
    *[("camera", "/vendor/lib/hw/" + l, "lib", VENDOR) for l in (
        "android.hardware.camera.provider@2.6-impl-mediatek.so", "android.hardware.graphics.mapper@4.0-impl-mediatek.so",
        "vendor.mediatek.hardware.mtkpower@1.1-impl.so")],
    *[("camera", n, "name", VENDOR) for n in ("libhidlbase.so", "libcamera_metadata.so", "libnativewindow.so")],
    ("camera", "/apex/com.android.tzdata/etc/tz/tzdata", "file", None),
    # GNSS for E911: extracted, not started yet
    *[("gnss", "/vendor/bin/" + b, "exe", PLATFORM) for b in ("mnld", "mtk_agpsd")],
    *[("gnss", "/vendor/etc/" + f, "file", None) for f in ("MNL_Config.xml", "gnss/agps_profiles_conf2.xml")],
    ("gnss", "/vendor/lib/hw/gps.default.so", "lib", VENDOR),     # dlopen'd by the GNSS client
]
TONE_CHECKS = (("extract-alert-tones.py", "media/alerts"), ("extract-ui-tones.py", "media/ui"),
               ("extract-ui-tones.py", "media/notifications", "notifications"),   # the message tones
               ("extract-charger-images.py", "media/charger"),                   # power-off charging pictures
               ("extract-regulatory.py", "media/regulatory"))                    # the E-Label's pictograms (*#07#)


def locate(root, path):
    """The file a phone path names inside the runtime, resolving symlinks as the phone would; None if absent."""
    pending, resolved, hops = [p for p in path.split("/") if p], [], 0
    while pending:
        part = pending.pop(0)
        if part in (".", ""):
            continue
        if part == "..":
            resolved = resolved[:-1]
            continue
        candidate = root.joinpath(*resolved, part)
        if candidate.is_symlink():
            hops += 1
            if hops > 40:
                return None
            target = os.readlink(candidate)
            if target.startswith("/"):
                resolved = []
            pending = target.split("/") + pending
        elif candidate.exists():
            resolved.append(part)
        else:
            return None
    return root.joinpath(*resolved)


def parse_elf(text, size):
    """(intact 32-bit ARM executable or shared object, interpreter, NEEDED names) from one file's readelf -W -h -l -d
    output. Intact: every program segment and the section header table lie inside the file (a cut-short copy
    or dump fails this)."""
    lines = text.splitlines()
    fields = {key.strip(): value.strip() for key, _, value in (line.partition(":") for line in lines)
              if key.startswith("  ") and value and "[" not in key}
    number = lambda key: int(fields.get(key, "0").split()[0], 0)
    try:
        end = number("Start of section headers") + number("Size of section headers") * number(
            "Number of section headers")
        for line in lines:
            words = line.split()
            if words[:1] == ["LOAD"]:
                end = max(end, int(words[1], 16) + int(words[4], 16))
    except (ValueError, IndexError):
        end = size + 1
    ok = (fields.get("Class") == "ELF32" and fields.get("Machine") == "ARM"
          and fields.get("Type", "").split()[:1] in (["EXEC"], ["DYN"]) and 0 < end <= size)
    interp = next((line.split(":", 1)[1].strip(" ]") for line in lines if "Requesting program interpreter:" in line),
                  None)
    needed = [line.rsplit("[", 1)[1].rstrip("]") for line in lines if "(NEEDED)" in line]
    return ok, interp, needed


class Runtime:
    def __init__(self, root, readelf):
        self.root, self.readelf, self.elf, self.found = root, readelf, {}, {}

    def read(self, paths):
        """readelf every path not seen yet, in a few batched runs, into the cache."""
        paths = sorted({path for path in paths if path not in self.elf})
        for first in range(0, len(paths), 256):
            batch = paths[first:first + 256]
            output = subprocess.run([self.readelf, "-W", "-h", "-l", "-d", *map(str, batch)], capture_output=True,
                                    text=True, env=dict(os.environ, LC_ALL="C")).stdout
            # With several files readelf starts each one with "File: <path>"; with one it does not.
            sections, current = {}, str(batch[0]) if len(batch) == 1 else None
            for line in output.splitlines():
                if line.startswith("File: "):
                    current = line[6:]
                elif current is not None:
                    sections.setdefault(current, []).append(line)
            for path in batch:
                self.elf[path] = parse_elf("\n".join(sections.get(str(path), [])), path.stat().st_size)

    def info(self, path):
        self.read([path])
        return self.elf[path]

    def find(self, name, search):
        """Where the linker finds a library by name with this LD_LIBRARY_PATH; cached."""
        if (name, search) not in self.found:
            self.found[name, search] = next((found for found in (
                locate(self.root, directory + "/" + name) for directory in search + DEFAULT_PATHS)
                if found and found.is_file() and found.stat().st_size), None)
        return self.found[name, search]

    def closure(self, start, search, what):
        """Problems loading start and its whole NEEDED closure with this search path, as (library, chain)."""
        problems, todo, seen = [], [(start, what)], set()
        while todo:
            path, chain = todo.pop()
            if path in seen:
                continue
            seen.add(path)
            ok, _, needed = self.info(path)
            if not ok:
                problems.append((f"damaged {chain}: not an intact 32-bit ARM ELF executable or library", None))
                continue
            for name in needed:
                found = None if name == LINKER_SONAME else self.find(name, search)
                if found is not None:
                    todo.append((found, f"{chain} -> {name}"))
                elif name != LINKER_SONAME:
                    problems.append((name, f"{chain} (search {':'.join(dict.fromkeys(search + DEFAULT_PATHS))})"))
        return problems

    def check(self, entry, extracted):
        service, path, kind, search = entry
        what = f"{service}: {path}"
        if kind == "built":
            if extracted:
                return []
            kind = "name"
        found = self.find(path, search) if kind == "name" else locate(self.root, path)
        if found is None or not found.is_file() or not found.stat().st_size:
            return [(f"missing {what}", None)]
        if kind == "file":
            return []
        problems = self.closure(found, search, what)
        if kind == "exe":
            if not os.access(found, os.X_OK):
                problems.append((f"not executable: {what}", None))
            interp = self.info(found)[1]
            target = interp and locate(self.root, interp)
            if not target or not target.is_file():
                problems.append((f"missing program interpreter {interp} of {what}", None))
        return problems

    def elf_files(self):
        """Every ELF file under a bin/ or lib/ directory of the runtime, kernel modules aside."""
        found = []
        for top in ("system", "vendor", "apex"):
            for path in (self.root / top).rglob("*"):
                parts = path.relative_to(self.root).parts[:-1]
                if path.is_symlink() or not path.is_file() or not {"bin", "lib"} & set(parts) or "modules" in parts:
                    continue
                with open(path, "rb") as handle:
                    if handle.read(4) == b"\x7fELF":
                        found.append(path)
        return sorted(found)

    def every_elf(self, paths):
        """Problems of every ELF program and library in the runtime, dlopen'd modules no entry names included: a
        damaged or foreign ELF, or a NEEDED library found nowhere the linker looks. Each library is itself one of
        these files, so checking the direct NEEDED of all of them covers every closure."""
        problems = []
        for path in paths:
            what = "/" + str(path.relative_to(self.root))
            ok, _, needed = self.info(path)
            if not ok:
                problems.append((f"damaged {what}: not an intact 32-bit ARM ELF executable or library", None))
            problems += [(name, f"{what} (search {':'.join(dict.fromkeys(ANY + DEFAULT_PATHS))})")
                         for name in needed if name != LINKER_SONAME and self.find(name, ANY) is None]
        return problems


def find_readelf():
    for tool in ("readelf", "arm-linux-gnueabihf-readelf", "llvm-readelf"):
        if shutil.which(tool):
            return tool
    raise SystemExit("android-rt-check: readelf not found (install binutils)")


def validate(root, extracted=False):
    """(problems, what was checked). Problems: one line each, a missing or damaged entry, or a missing library with
    the first load that needs it and how many other loads need it too. No problems: the runtime is complete."""
    root = Path(root)
    if not root.is_dir():
        return [f"missing runtime {root}"], ""
    runtime = Runtime(root.resolve(), find_readelf())
    elf_files = runtime.elf_files()
    runtime.read(elf_files)
    found = [p for entry in REQUIRED for p in runtime.check(entry, extracted)] + runtime.every_elf(elf_files)
    problems, libraries = [], {}
    for subject, chain in found:
        if chain is None:
            problems.append(subject)
        else:
            libraries.setdefault(subject, []).append(chain)
    for name, chains in libraries.items():
        more = f" and {len(chains) - 1} other load(s)" if len(chains) > 1 else ""
        problems.append(f"missing {name}, needed by {chains[0]}{more}")
    for script, directory, *tone_set in TONE_CHECKS:
        if subprocess.run([sys.executable, "-I", str(TOOLS / script), "--check", str(root / directory), *tone_set]).returncode:
            problems.append(f"missing or invalid stock media in {directory} ({script} --check)")
    links = sum(len(runtime.elf[path][2]) for path in elf_files)
    return list(dict.fromkeys(problems)), (f"{len(REQUIRED)} required entries, {len(elf_files)} ELF files, "
                                           f"{links} NEEDED links resolved")


def exchange(first, second):
    """Swap two directory entries in one step (renameat2 RENAME_EXCHANGE); False where libc or the filesystem
    cannot, so the caller falls back to two renames."""
    renameat2 = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if renameat2 is None:
        return False
    at_fdcwd, rename_exchange = -100, 2
    if renameat2(at_fdcwd, os.fsencode(first), at_fdcwd, os.fsencode(second), rename_exchange) == 0:
        return True
    code = ctypes.get_errno()
    if code in (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP):
        return False
    raise OSError(code, os.strerror(code), str(first))


def publish(stage, runtime):
    """Replace runtime by the stage once it is proven complete. Until the swap the previous runtime is untouched; a
    failed second rename puts it back. Returns the problems that kept the stage from being published."""
    stage, runtime = Path(stage), Path(runtime)
    if stage.resolve().parent != runtime.parent.resolve():
        return [f"stage {stage} is not next to {runtime}; it must be renamed on one filesystem"]
    problems, _ = validate(stage, extracted=True)
    if problems:
        return problems
    stage.chmod(0o755)   # mktemp -d made it private; it becomes /opt/android
    if not os.path.lexists(runtime):
        os.rename(stage, runtime)
        return []
    previous = stage
    if not exchange(stage, runtime):
        previous = stage.with_name(stage.name + ".old")
        os.rename(runtime, previous)
        try:
            os.rename(stage, runtime)
        except OSError:
            os.rename(previous, runtime)
            raise
    try:
        previous.unlink() if previous.is_symlink() else shutil.rmtree(previous)
    except OSError as error:
        print(f"android-rt-check: the previous runtime could not be removed: {error}", file=sys.stderr)
    return []


def report(name, problems, outcome):
    if problems:
        print(f"android-rt-check: {name} REFUSED ({outcome}), {len(problems)} problem(s):", file=sys.stderr)
        for problem in problems:
            print("  " + problem, file=sys.stderr)
    return bool(problems)


def main(argv):
    if argv[:1] == ["--publish"] and len(argv) == 3:
        if report(argv[1], publish(argv[1], argv[2]), f"{argv[2]} left as it was"):
            return 1
        print(f"android-rt-check: {argv[2]} replaced by a complete runtime")
        return 0
    extracted = argv[:1] == ["--extracted"]
    if len(argv) != 1 + extracted or argv[-1].startswith("--"):
        raise SystemExit(__doc__)
    problems, checked = validate(argv[-1], extracted)
    if report(argv[-1], problems, "incomplete Android runtime; build/extract-android-rt.sh rebuilds it"):
        return 1
    print(f"android-rt-check: {argv[-1]} complete ({checked})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
