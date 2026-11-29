#!/usr/bin/env python3
"""Every stock service's identity (system and vendor images), as stock init gives it (docs/platform/privileges.md; owner go 2026-11-22):
user, primary group, supplementary groups and capabilities, from the init files a normal boot reads: the system
image's /system/etc/init/*.rc and hw/init.rc with its /system imports, and in the stock vendor image every
/vendor/etc/init/*.rc, and /vendor/etc/init/hw/init.mt6739.rc (system init.rc's
`import /vendor/etc/init/hw/init.${ro.hardware}.rc`) with what it imports (${ro.vendor.rc} = /vendor/etc/init/hw/).
The META and factory files of hw/ are read only in those boot modes and are left out. A service defined twice with
different identities stops the run. Android init's rules: no `group` line = gid 0; the first group is the primary,
the rest supplementary; `capabilities` sets the permitted, inheritable, ambient and bounding sets; a non-root user
without a `capabilities` line has none; root without one keeps root's.

  stock-identities.py [--image stock/vendor/vendor.img] > build/rootfs-overlay/usr/share/flip/stock-identities

Output (tab separated, sorted by service): service, uid, gid, supplementary gids (comma list or -), capabilities
(setpriv names, comma list, or - for none, or "all" for root's), the names as stock wrote them, the rc file, the
executable.
usr/local/bin/android-as reads it on the phone; test_stock_identities.py holds the table to the image."""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# Android's ids (system/core/libcutils/include/private/android_filesystem_config.h)
AID = {"root": 0, "system": 1000, "radio": 1001, "bluetooth": 1002, "graphics": 1003, "input": 1004, "audio": 1005,
       "camera": 1006, "log": 1007, "compass": 1008, "mount": 1009, "wifi": 1010, "adb": 1011, "install": 1012,
       "media": 1013, "dhcp": 1014, "sdcard_rw": 1015, "vpn": 1016, "keystore": 1017, "usb": 1018, "drm": 1019,
       "mdnsr": 1020, "gps": 1021, "media_rw": 1023, "mtp": 1024, "drmrpc": 1026, "nfc": 1027, "sdcard_r": 1028,
       "clat": 1029, "loop_radio": 1030, "mediadrm": 1031, "package_info": 1032, "sdcard_pics": 1033,
       "sdcard_av": 1034, "sdcard_all": 1035, "logd": 1036, "shared_relro": 1037, "dbus": 1038, "tlsdate": 1039,
       "mediaex": 1040, "audioserver": 1041, "metrics_coll": 1042, "metricsd": 1043, "webserv": 1044,
       "debuggerd": 1045, "mediacodec": 1046, "cameraserver": 1047, "firewall": 1048, "trunks": 1049, "nvram": 1050,
       "dns": 1051, "dns_tether": 1052, "webview_zygote": 1053, "vehicle_network": 1054, "media_audio": 1055,
       "media_video": 1056, "media_image": 1057, "tombstoned": 1058, "media_obb": 1059, "ese": 1060,
       "ota_update": 1061, "automotive_evs": 1062, "lowpan": 1063, "hsm": 1064, "reserved_disk": 1065,
       "statsd": 1066, "incidentd": 1067, "secure_element": 1068, "lmkd": 1069, "llkd": 1070, "iorapd": 1071,
       "gpu_service": 1072, "network_stack": 1073, "gsid": 1074, "fsverity_cert": 1075, "credstore": 1076,
       "external_storage": 1077, "ext_data_rw": 1078, "ext_obb_rw": 1079, "context_hub": 1080, "shell": 2000, "cache": 2001, "diag": 2002, "net_bt_admin": 3001,
       "net_bt": 3002, "inet": 3003, "net_raw": 3004, "net_admin": 3005, "net_bw_stats": 3006, "net_bw_acct": 3007,
       "readproc": 3009, "wakelock": 3010, "uhid": 3011, "everybody": 9997, "misc": 9998, "nobody": 9999}


class Stock(Exception):
    pass


PROPS = {"${ro.vendor.rc}": "/vendor/etc/init/hw/", "${ro.hardware}": "mt6739"}


def listing(image, directory):
    """{path: size} of the .rc files in DIRECTORY of the image."""
    out = subprocess.run(["debugfs", "-R", f"ls -p {directory}", str(image)], capture_output=True, text=True).stdout
    return {f"{directory}/{parts[4]}": int(parts[5]) for parts in (row.strip("/").split("/") for row in out.splitlines())
            if len(parts) >= 6 and parts[4].endswith(".rc") and parts[5].isdigit()}


def read(image, path, size):
    text = subprocess.run(["debugfs", "-R", f"cat {path}", str(image)], capture_output=True, text=True).stdout
    if size and not text:
        raise Stock(f"{path} could not be read")
    return text


def rc_files(image, system=False):
    """{path in the image: text} of the init files a normal boot reads from one image (see the header): the vendor
    image's /etc/init/*.rc and hw/init.mt6739.rc with its imports, or the system image's /system/etc/init/*.rc and
    hw/init.rc with its imports under /system."""
    base, entry, prefix = (("/system/etc/init", "/system/etc/init/hw/init.rc", "/system/") if system else
                           ("/etc/init", "/etc/init/hw/init.mt6739.rc", "/vendor/"))
    present = {**listing(image, base), **listing(image, base + "/hw")}
    if not present:
        raise Stock(f"no init files listed in {image} (debugfs missing, or not the {'system' if system else 'vendor'} image)")
    queue = sorted(p for p in present if p.count("/") == base.count("/") + 1) + [entry]
    files = {}
    while queue:
        path = queue.pop(0)
        if path in files or path not in present:
            continue                                 # imported but absent (init skips it) or read already
        files[path] = read(image, path, present[path])
        for line in files[path].splitlines():
            words = line.split("#", 1)[0].split()
            if len(words) == 2 and words[0] == "import":
                target = words[1]
                for key, value in PROPS.items():
                    target = target.replace(key, value)
                if target.startswith(prefix):
                    queue.append(target if system else target[len("/vendor"):])
    return files


def parse(files):
    """{service: [user, [groups], [capabilities] or None, rc path, executable]}."""
    services, defined = {}, []
    for path in sorted(files):
        current = None
        for raw in files[path].splitlines():
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            words = line.split()
            if not raw[:1].isspace():
                current = None
                if words[0] == "service" and len(words) >= 3:
                    current = (words[1], path)
                    executable = re.sub(r"^/system/vendor/", "/vendor/", words[2])   # a link to /vendor there
                    defined.append([words[1], "root", [], None, path, executable])
                continue
            if current is None:
                continue
            if words[0] == "user" and len(words) == 2:
                defined[-1][1] = words[1]
            elif words[0] == "group":
                defined[-1][2] = words[1:]
            elif words[0] == "capabilities":
                defined[-1][3] = words[1:]
    for name, *definition in defined:
        if name in services and services[name][:3] != definition[:3]:
            raise Stock(f"service {name} defined with two identities: {services[name][3]} and {definition[3]}")
        services.setdefault(name, definition)
    return services


def row(name, user, groups, caps, path, executable):
    for word in [user] + groups:
        if word not in AID:
            raise Stock(f"{path}: service {name}: unknown Android id {word!r}")
    uid = AID[user]
    gid = AID[groups[0]] if groups else 0
    extra = ",".join(str(AID[g]) for g in groups[1:]) or "-"
    if caps is None:
        capabilities = "all" if uid == 0 else "-"
    else:
        capabilities = ",".join(c.lower() for c in caps) or "-"
    names = f"{user}:{' '.join(groups) or '-'}:{' '.join(caps) if caps else '-'}"
    return "\t".join([name, str(uid), str(gid), extra, capabilities, names, path, executable])


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--image", default=str(ROOT / "stock/vendor/vendor.img"))
    parser.add_argument("--system", default=str(ROOT / "stock/system/system.img"))
    parser.add_argument("--ids", action="store_true", help="print Android's ids instead (usr/share/flip/android-ids)")
    args = parser.parse_args()
    if args.ids:
        print("# name\tid  -- Android's ids (android_filesystem_config.h), made Debian users and groups aid_NAME by "
              "flip-android-ids; generated by tools/platform/privileges/stock-identities.py --ids")
        for name, number in sorted(AID.items(), key=lambda item: item[1]):
            if number:
                print(f"{name}\t{number}")
        return 0
    try:
        services = parse({**rc_files(Path(args.system), system=True), **rc_files(Path(args.image))})
        print("# service\tuid\tgid\tgroups\tcapabilities\tstock (user:groups:capabilities)\trc file\texecutable"
              "  -- generated by tools/platform/privileges/stock-identities.py from the stock system and vendor images")
        for name in sorted(services):
            print(row(name, *services[name]))
    except Stock as error:
        print(f"stock-identities: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
