#!/usr/bin/env python3
"""Read-only acceptance check for GUI-persisted user settings and wallpaper durability.

Follows the PASS|FAIL|INFO|TODO line and exit-code contract of tools/acceptance/regress/regress.py.
Reads /etc/flip, /var/lib/flip and /run/flip-media only; never writes, starts a service, or prints
private content (counts and structural diagnostics only).

    FLIP_ROOT   optional root prefix for host fixture tests (empty on the handset)

Repository sources for every rule:
  - build/gui/platform.c:71-78, tools/platform/atomic-file/flip_write_file.h:58-133
      mode 0600 regular files, staging ".<name>.flipw", symlinks refused.
  - build/rootfs-overlay/usr/local/sbin/flip-person-data
      /etc/flip root:flip-ui mode 3775: atomic replacement requires directory write permission;
      setgid keeps the shared group and sticky protects root-owned entries.
  - build/gui/settings.c:26-29, 44-58, 114-121, 285-305
      13 boolean toggles formatted "%d\\n" ("0\\n" or "1\\n");
      disabling alert_extreme also writes alert_severe=0.
  - build/gui/apps.c:450-459, 511-537, 1934-1950, 2002-2011, 2053-2056
      shortcuts lines from APPS[]; brightness 10..255; screen_timeout in {15,30,60,120,300,0};
      volume 0..100 (matched by build/tools/flip-audiod.c:561).
  - build/gui/shell.c:62-67, 208-215, 323-335
      theme in {"light\\n","dark\\n"}; time_format in {"12\\n","24\\n"} (strictly matched against
      Python strip()=="24" readers in flip-message:29, flip-sms:139, flip-call-log:29, alert_ui.py:138).
  - build/gui/wallpaper.c:12-16, 47-91, 149-150; build/rootfs-overlay/usr/local/sbin/flip-media:109-130
      /var/lib/flip/wallpaper mode 0600: preset "0\\n".."6\\n" (2 bytes) or 261120-byte dimmed BGRA
      raster (each byte value // 4 <= 63); temp dirs /run/flip-media/wallpaper-*.
  - tools/ux/contacts/contacts.c:450-488
      speed dial stored in /var/lib/flip/contacts via mkstemp("/var/lib/flip/contacts.XXXXXX").
"""
import os
from pathlib import Path
import re
import stat
import sys

sys.dont_write_bytecode = True

TOGGLES = (
    "call_vibration",
    "message_vibration",
    "message_preview",
    "alert_master",
    "alert_extreme",
    "alert_severe",
    "alert_amber",
    "alert_public",
    "alert_state_test",
    "alert_test",
    "alert_vibration",
    "predictive_text",
)
TIMEOUTS = {0, 15, 30, 60, 120, 300}
APPS = ("Phone", "Messages", "Contacts", "Terminal", "Files", "Settings", "Camera", "Gallery")
GUI_SETTINGS = TOGGLES + ("call_sound", "brightness", "screen_timeout", "volume", "theme", "time_format", "shortcuts")
WALLPAPER_BYTES = 240 * 272 * 4
CONTACTS_TMP_RE = re.compile(r"^contacts\.[A-Za-z0-9]{6}$")
INT_LINE_RE = re.compile(rb"^-?[0-9]+\n$")


def group_id(etc_flip, name):
    """NAME's group id in the tree's own /etc/group (the phone's, or a fixture's), or None."""
    try:
        with open(os.path.join(os.path.dirname(etc_flip), "group")) as groups:
            for line in groups:
                fields = line.rstrip("\n").split(":")
                if len(fields) >= 3 and fields[0] == name and fields[2].isdigit():
                    return int(fields[2])
    except OSError:
        pass
    return None


def imode(st):
    return stat.S_IMODE(st.st_mode)


def read_regular(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("not a regular file")
        return stream.read(limit + 1)


def validate_setting_bytes(name, raw):
    if name in TOGGLES:
        return raw in (b"0\n", b"1\n"), "expected '0\\n' or '1\\n'"
    if name == "call_sound":
        return raw in (b"0\n", b"1\n", b"2\n", b"3\n"), "expected a ringtone index from 0 through 3"
    if name == "brightness":
        if not INT_LINE_RE.match(raw):
            return False, "not a single integer line"
        value = int(raw.strip())
        return 10 <= value <= 255, "brightness %d outside 10..255" % value
    if name == "screen_timeout":
        if not INT_LINE_RE.match(raw):
            return False, "not a single integer line"
        value = int(raw.strip())
        return value in TIMEOUTS, "screen_timeout %d not in {0,15,30,60,120,300}" % value
    if name == "volume":
        if not INT_LINE_RE.match(raw):
            return False, "not a single integer line"
        value = int(raw.strip())
        return 0 <= value <= 100, "volume %d outside 0..100" % value
    if name == "theme":
        return raw in (b"light\n", b"dark\n"), "expected 'light\\n' or 'dark\\n'"
    if name == "time_format":
        return raw in (b"12\n", b"24\n"), "expected '12\\n' or '24\\n'"
    if name == "shortcuts":
        if len(raw) > 1024 or b"\x00" in raw:
            return False, "exceeds 1024-byte buffer or contains NUL"
        if not raw:
            return True, ""
        if not raw.endswith(b"\n"):
            return False, "missing trailing newline"
        try:
            lines = raw.decode("utf-8").splitlines()
        except UnicodeDecodeError:
            return False, "invalid UTF-8"
        seen = set()
        for entry in lines:
            if entry not in APPS or entry in seen:
                return False, "invalid or duplicate app entry"
            seen.add(entry)
        return True, ""
    return True, ""


def run_checks(root_prefix=""):
    results = []

    def say(status, item, text):
        results.append((status, item, text))

    def rel(path):
        return Path(root_prefix + path) if root_prefix else Path(path)

    etc_flip = rel("/etc/flip")
    # On the phone (no prefix) /etc/flip must be root's. A fixture tree (a prefix) on an ordinary host cannot hold a
    # root-owned directory: only there, FLIP_FIXTURE_ROOT_UID names the uid that stands for root. Without a prefix the
    # variable is ignored, so the phone's rule never changes.
    override = os.environ.get("FLIP_FIXTURE_ROOT_UID", "")
    root_uid = int(override) if root_prefix and override.isdigit() else 0
    parsed = {}
    try:
        est = os.lstat(etc_flip)
    except FileNotFoundError:
        say("FAIL", "settings-dir", "/etc/flip missing")
        est = None
    except OSError as exc:
        say("FAIL", "settings-dir", "/etc/flip unreadable: %s" % exc.strerror)
        est = None

    if est is not None:
        if not stat.S_ISDIR(est.st_mode):
            say("FAIL", "settings-dir", "/etc/flip is not a real directory")
            est = None
        elif est.st_uid != root_uid or est.st_gid != group_id(etc_flip, "flip-ui") or imode(est) != 0o3775:
            say("FAIL", "settings-dir", "/etc/flip owner %d:%d mode %o, want root:flip-ui 3775"
                % (est.st_uid, est.st_gid, imode(est)))
        else:
            say("PASS", "settings-dir", "/etc/flip root:flip-ui 3775 (GUI replacements permitted)")

    if est is None:
        for item in ("settings-staging", "settings-files", "settings-values", "alert-coupling"):
            say("TODO", item, "not checked: /etc/flip unavailable")
    else:
        staging = []
        try:
            for entry in os.scandir(etc_flip):
                if entry.name.startswith(".") and entry.name.endswith(".flipw"):
                    staging.append(entry.name)
        except OSError as exc:
            say("FAIL", "settings-staging", "cannot scan /etc/flip: %s" % exc.strerror)
            staging = None
        if staging is not None:
            if staging:
                say("FAIL", "settings-staging", "%d leftover .flipw staging file(s) in /etc/flip" % len(staging))
            else:
                say("PASS", "settings-staging", "no leftover staging files in /etc/flip")

        bad_files = []
        bad_values = []
        present = 0
        for name in GUI_SETTINGS:
            path = etc_flip / name
            try:
                fst = os.lstat(path)
            except FileNotFoundError:
                continue
            except OSError:
                bad_files.append("%s(unstatable)" % name)
                continue
            present += 1
            if not stat.S_ISREG(fst.st_mode):
                bad_files.append("%s(not-regular)" % name)
                continue
            if imode(fst) != 0o600:
                bad_files.append("%s(mode=%o)" % (name, imode(fst)))
            if fst.st_size > 4096:
                bad_values.append("%s(oversized)" % name)
                continue
            try:
                raw = read_regular(path, 4096)
            except OSError:
                bad_values.append("%s(unreadable)" % name)
                continue
            if len(raw) > 4096:
                bad_values.append("%s(oversized)" % name)
                continue
            ok, reason = validate_setting_bytes(name, raw)
            if not ok:
                bad_values.append("%s(%s)" % (name, reason))
            else:
                parsed[name] = raw

        if bad_files:
            say("FAIL", "settings-files", "non-regular or non-0600 setting file(s): " + ", ".join(bad_files))
        elif present == 0:
            say("INFO", "settings-files", "no user settings saved yet under /etc/flip (defaults active)")
        else:
            say("PASS", "settings-files", "%d setting file(s) regular and private (0600)" % present)

        if bad_values:
            say("FAIL", "settings-values", "invalid setting content: " + "; ".join(bad_values))
        elif present == 0:
            say("INFO", "settings-values", "no user settings saved yet under /etc/flip")
        else:
            say("PASS", "settings-values", "%d setting file(s) within writer format and range" % len(parsed))

        if parsed.get("alert_extreme") == b"0\n" and parsed.get("alert_severe") == b"1\n":
            say("FAIL", "alert-coupling", "alert_extreme is 0 but alert_severe is 1 on disk (incomplete coupled write)")
        else:
            say("PASS", "alert-coupling", "emergency-alert coupled preference files consistent")

    wp = rel("/var/lib/flip/wallpaper")
    try:
        wst = os.lstat(wp)
    except FileNotFoundError:
        say("INFO", "wallpaper-record", "no saved wallpaper yet (Default preset)")
        wst = None
    except OSError as exc:
        say("FAIL", "wallpaper-record", "/var/lib/flip/wallpaper cannot be inspected: %s" % exc.strerror)
        wst = None

    if wst is not None:
        if not stat.S_ISREG(wst.st_mode):
            say("FAIL", "wallpaper-record", "/var/lib/flip/wallpaper is not a regular file")
        elif imode(wst) != 0o600:
            say("FAIL", "wallpaper-record", "/var/lib/flip/wallpaper mode %o, want 600" % imode(wst))
        elif wst.st_size == 2:
            try:
                data = read_regular(wp, 2)
            except OSError:
                say("FAIL", "wallpaper-record", "/var/lib/flip/wallpaper unreadable")
            else:
                if data[1:] == b"\n" and b"0" <= data[:1] <= b"6":
                    say("PASS", "wallpaper-record", "private (0600) preset wallpaper")
                else:
                    say("FAIL", "wallpaper-record", "/var/lib/flip/wallpaper invalid 2-byte preset")
        elif wst.st_size == WALLPAPER_BYTES:
            try:
                data = read_regular(wp, WALLPAPER_BYTES)
            except OSError:
                say("FAIL", "wallpaper-record", "/var/lib/flip/wallpaper unreadable")
            else:
                if len(data) != WALLPAPER_BYTES:
                    say("FAIL", "wallpaper-record", "/var/lib/flip/wallpaper size changed while reading")
                elif max(data) > 63:
                    say("FAIL", "wallpaper-record", "/var/lib/flip/wallpaper exceeds dimmed channel ceiling (63)")
                else:
                    say("PASS", "wallpaper-record", "private (0600) dimmed photo raster (%d bytes)" % WALLPAPER_BYTES)
        else:
            say("FAIL", "wallpaper-record", "/var/lib/flip/wallpaper invalid byte length (%d)" % wst.st_size)

    leftovers = []
    var_flip = rel("/var/lib/flip")
    try:
        if os.path.exists(var_flip) and not os.path.islink(var_flip):
            for entry in os.scandir(var_flip):
                if (entry.name.startswith(".") and entry.name.endswith(".flipw")) or CONTACTS_TMP_RE.match(entry.name):
                    leftovers.append("/var/lib/flip/" + entry.name)
    except OSError as exc:
        say("FAIL", "state-staging", "cannot scan /var/lib/flip: %s" % exc.strerror)
        leftovers = None

    if leftovers is not None:
        run_media = rel("/run/flip-media")
        try:
            if os.path.exists(run_media) and not os.path.islink(run_media):
                for entry in os.scandir(run_media):
                    if entry.name.startswith("wallpaper-"):
                        leftovers.append("/run/flip-media/" + entry.name)
        except OSError:
            pass
        if leftovers:
            say("FAIL", "state-staging", "%d leftover staging entry/entries in state/cache dirs" % len(leftovers))
        else:
            say("PASS", "state-staging", "no leftover staging files in /var/lib/flip or /run/flip-media")

    return results


def main():
    root = os.environ.get("FLIP_ROOT", "")
    results = run_checks(root)
    fails = 0
    for status, item, text in results:
        print("%-5s %-22s %s" % (status, item, text))
        if status == "FAIL":
            fails += 1
    return fails


if __name__ == "__main__":
    sys.exit(main())
