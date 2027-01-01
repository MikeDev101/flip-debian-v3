#!/usr/bin/env python3
"""Bring the phone's interface programs and their services to what the image would install, without a flash.

  deploy-userspace.py BUILT [--only TEXT]... [--dry-run]

BUILT: the arm64 programs (rootfs/compile-userspace.sh's output). The files are the root filesystem manifest's own
(rootfs/manifest.txt through stage.py), limited to the interface's part: /usr/local, the systemd units, tmpfiles and
sysusers entries, ModemManager's plugin, D-Bus's policies and services, the kernel settings (sysctl.d), and the ALSA, NetworkManager, firewall, file transfer and BlueZ configuration, the
stock carrier settings, the system's sounds, the licence texts (Settings > About phone > Legal info). Only files that differ from the phone's are
sent; each one replaced is kept under /var/backups/vortex-userspace-<time>/, with rollback.sh to put all of them back.
Then ModemManager again if its plugin changed, the manifest's users, the units it enables and the restarted services. The phone's kernel, modules and data are
never touched. --only: just the files with TEXT in their path (such as vortex-modem) and the units among them; nothing else is
restarted, and programs that are not sent need not be built. A new vortex-adb-gadget is started at the end, and the phone itself
puts the old one back after 90 s unless ADB has answered through the new one by then. Refused at a battery of 30 % or less. Phone: adb serial VORTEXV3-DIAG (VORTEX_ADB_SERIAL).
"""
import argparse
import datetime
import hashlib
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "rootfs"))
import stage                                            # noqa: E402  (the manifest's resolver and installer)

ADB = ["adb", "-s", os.environ.get("VORTEX_ADB_SERIAL", "VORTEXV3-DIAG")]
PLACES = ("/usr/local/", "/etc/systemd/system/", "/usr/lib/tmpfiles.d/", "/usr/lib/sysusers.d/", "/etc/asound.conf",
          "/etc/NetworkManager/", "/etc/nftables.conf", "/etc/umtprd/", "/etc/bluetooth/", "/etc/udev/rules.d/", "/usr/lib/aarch64-linux-gnu/ModemManager/",
          "/etc/sysctl.d/", "/etc/dbus-1/system.d/", "/usr/share/dbus-1/system-services/", "/usr/share/doc/", "/usr/share/flip/models/", "/usr/share/flip/sounds/", "/usr/share/flip/carrierconfig/", "/usr/share/flip/web/", "/usr/lib/firefox-esr/", "/usr/lib/flip/")
SERVICES = ("vortex-audio.socket", "flip-hookd.service", "flip-ui.service", "vortex-bt-handsfree.service", "vortex-modem-status.service", "vortex-mobile-data.path",
            "vortex-volte.path", "vortex-wifi-calling.path", "vortex-voicemail-sync.path")

GADGET = "/usr/local/sbin/vortex-adb-gadget"
# a moment later, so that the ADB command that asks for it can end first
RESTART_GADGET = ("systemd-run -q --collect --on-active=1 --timer-property=AccuracySec=100ms "
                  "systemctl restart vortex-adbd.service")


def shell(command, timeout=60):
    """COMMAND by the phone's sh, sent on its input: one argument holds 128 KiB, less than the stock carrier settings' 535
    files need. The braces have all of it read before any of it runs, so no program in it can take the rest."""
    return subprocess.run(ADB + ["shell", "sh"], input="{\nset -e\numask 022\n%s\n} </dev/null\n" % command, check=True,
                          capture_output=True, text=True, timeout=timeout).stdout


def change_gadget(kept):
    """Start the new vortex-adb-gadget, which carries this very connection. True when ADB answers through it."""
    back = "cp -p %s %s.new && mv -f %s.new %s" % (kept, GADGET, GADGET, GADGET)
    shell("systemctl daemon-reload\n"
          "systemd-run -q --collect --unit=vortex-gadget-back --on-active=90 --timer-property=AccuracySec=1 "
          "sh -c %s\n%s" % (shlex.quote(back + "; systemctl restart vortex-adbd.service"), RESTART_GADGET))
    time.sleep(5)
    for _ in range(15):
        try:
            # the program that runs is the one on the disk, not one from before; then nothing has to be put back
            shell("[ \"$(readlink /proc/$(systemctl show -P MainPID vortex-adbd.service)/exe)\" = %s ]\n"
                  "systemctl stop vortex-gadget-back.timer" % GADGET, timeout=10)
            return True
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            time.sleep(3)
    return False


def restart_users(changed):
    """A shell line that restarts the running services started from a changed program (with --only), so that nothing
    keeps running the replaced copy. A program left running from a deleted file is not the interface to flip-hookd
    (gui_executable reads /proc/PID/exe): on 2026-12-23 an --only install of flip-ui left the old one running, and
    hookd refused its calls and its restart, so the owner had to force the phone off. ModemManager and the ADB gadget
    have their own steps."""
    programs = [name for name in changed if name.startswith(("/usr/local/bin/", "/usr/local/sbin/", "/usr/bin/", "/usr/sbin/"))
                and name != GADGET]
    if "/etc/asound.conf" in changed:                # alsa-lib reads it once: the audio service kept the old one (2026-12-30)
        programs.append("/usr/local/sbin/flip-audiod")
    if not programs:
        return ":"
    patterns = " ".join("-e %s" % shlex.quote(name) for name in programs)
    return ("units=$(grep -l -F %s /etc/systemd/system/*.service /usr/lib/systemd/system/*.service 2>/dev/null | "
            "xargs -r -n1 basename | grep -v -x -e ModemManager.service | sort -u); "
            "[ -z \"$units\" ] || systemctl try-restart $units" % patterns)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("built")
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    built, dry, only = Path(args.built).resolve(), args.dry_run, args.only
    # the radios' launcher is built with the kernel's modules (build-wireless.sh), not with the interface
    want = lambda destination: destination.startswith(PLACES) and (not only or any(text in destination for text in only)) and destination != "/usr/local/sbin/mtk_stp_launcher"
    items = stage.install.plan(resolve=stage.resolver(built, "/nonexistent", "/nonexistent"),
                               manifest=stage.MANIFEST, want=want)
    with tempfile.TemporaryDirectory() as root:
        stage.install.stage(root, items)
        local = {}
        for path in sorted(Path(root).rglob("*")):
            if path.is_file() and not path.is_symlink():
                local["/" + str(path.relative_to(root))] = (path, hashlib.sha256(path.read_bytes()).hexdigest(),
                                                            path.stat().st_mode & 0o7777)
        quoted = " ".join(shlex.quote(name) for name in local)
        remote = {}
        for line in shell("for f in %s; do [ -f \"$f\" ] && echo \"$(stat -c %%a \"$f\") $(sha256sum < \"$f\" | cut -c1-64) $f\" "
                          "|| true; done" % quoted).splitlines():
            mode, digest, name = line.split(" ", 2)
            remote[name] = (digest, int(mode, 8))
        changed = [name for name, (_, digest, mode) in local.items() if remote.get(name) != (digest, mode)]
        for name in changed:
            print(("new     " if name not in remote else "changed ") + name)
        if dry or not changed:
            print("nothing sent" if dry else "the phone already has these files")
            return 0
        if int(shell("cat /sys/class/power_supply/battery/capacity").strip()) <= 30:
            sys.exit("battery at or below 30 %: charge before deploying")
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup, staging = "/var/backups/vortex-userspace-" + stamp, "/run/vortex-userspace-" + stamp
        shell("mkdir -m 0700 %s %s" % (backup, staging))
        rollback = ["#!/bin/sh", "# Puts back what deploy-userspace.py replaced at " + stamp, "set -eu"]
        try:
            install = []
            for number, name in enumerate(changed):
                path, _, mode = local[name]
                subprocess.run(ADB + ["push", str(path), "%s/%d" % (staging, number)], check=True, capture_output=True)
                target = shlex.quote(name)
                if name in remote:
                    rollback.append("cp -p %s/%d %s.new && mv -f %s.new %s" % (backup, number, target, target, target))
                    install.append("cp -p %s %s/%d" % (target, backup, number))
                else:
                    rollback.append("rm -f %s" % target)
                install.append("install -D -m %o %s/%d %s.new && mv -f %s.new %s" % (mode, staging, number, target,
                                                                                    target, target))
            rollback.append("systemctl daemon-reload")
            if not only:
                rollback.append("systemctl restart %s" % " ".join(SERVICES))
            else:
                rollback.append(restart_users(changed))
            if GADGET in changed:
                rollback.append(RESTART_GADGET)
            install.append("printf '%%s\\n' %s > %s/rollback.sh && chmod 0700 %s/rollback.sh"
                           % (" ".join(shlex.quote(line) for line in rollback), backup, backup))
            shell("\n".join(install), timeout=300)
        finally:
            shell("rm -rf %s" % staging)
        if any(name.startswith("/etc/NetworkManager/") for name in changed) and only:
            shell("systemctl reload NetworkManager.service\nnmcli connection reload")
        if any(name.startswith("/etc/sysctl.d/") for name in changed):
            shell("systemctl restart systemd-sysctl.service")      # applied at boot otherwise
        if "/etc/nftables.conf" in changed:
            shell("systemctl enable nftables.service\nsystemctl restart nftables.service")
        if any("/ModemManager/" in name for name in changed):
            shell("systemctl try-restart ModemManager.service")     # it reads its plugins at its start only
        enabled = [args for args in stage.install.lines("run", stage.MANIFEST) if args[:2] == ["systemctl", "enable"]]
        if only:
            units = [os.path.basename(name) for name in local if name.startswith("/etc/systemd/system/")]
            units = [u for u in units if any(u in args for args in enabled)]
            shell("systemctl daemon-reload\nudevadm control --reload\n%s\n%s\nsync"
                  % ("systemctl enable " + " ".join(units) if units else ":", restart_users(changed)), timeout=120)
        else:
            shell("systemd-sysusers\nsystemd-tmpfiles --create\nsystemctl daemon-reload\n%s\n"
                  "systemctl restart NetworkManager.service bluetooth.service\n"
                  "systemctl stop flip-ui.service vortex-audio.service\nsystemctl restart %s\nsync"
                  % ("\n".join(" ".join(args) for args in enabled), " ".join(SERVICES)), timeout=120)
        print("installed %d files; rollback: %s/rollback.sh" % (len(changed), backup))
        if GADGET in changed and GADGET in remote and not change_gadget("%s/%d" % (backup, changed.index(GADGET))):
            sys.exit("ADB did not come back through the new vortex-adb-gadget: the phone puts the old one back by itself")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
