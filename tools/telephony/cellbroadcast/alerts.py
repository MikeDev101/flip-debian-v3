"""Turn the alert pages flip-rild saved (URC 1021, one hex page per *.cb file) into stored alerts.

    new = process(root)        # -> list of alerts appended to <root>/alerts.jsonl by this call

Stock rules (cb_pdu): multi-page reassembly, 24 h duplicate suppression, category from the per-network channel
table. Pages are removed only after the alert they belong to is on disk; an incomplete multi-page alert keeps its
pages for an hour. Never raises on network input; raises OSError when storage fails, having changed nothing
that cannot be retried (pages are kept). No network identity, cell or subscriber data is stored.

Ages (the 24 h and the 1 h) are never read off the system clock alone: that clock is set by the network while
alerts arrive (2010 -> now on a phone without a saved clock), and can be moved either way later. Every stored
time carries the boot it was taken in and the boot-time clock (which counts suspend):
  same boot            age = difference of the boot-time clock: exact, whatever the system clock did
  another boot         age = difference of the calendar times, only if both are plausible and not reversed
  otherwise unknown    a duplicate entry is forgotten (the alert may be shown twice: the safe error);
                       a waiting page is kept and its hour starts again (an alert is never lost to a guess)
The calendar time shown to the user ("received") is still the system clock at reception.
"""
import errno
import fcntl
import json
import os
import time
from pathlib import Path

import cb_pdu
import cell_broadcast

HISTORY_MAX = 200
PLAUSIBLE = 1735689600        # 2025-01-01, the floor used for network time: an earlier clock is an unset clock


def _clock():
    """(calendar seconds, id of this boot, seconds on the boot-time clock)."""
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        boot = ""
    return time.time(), boot, time.clock_gettime(time.CLOCK_BOOTTIME)


def _age(clock, wall, boot=None, uptime=None):
    """Seconds since a stored instant, or None when it cannot be known (see the module text)."""
    now_wall, now_boot, now_uptime = clock
    if boot and boot == now_boot and isinstance(uptime, (int, float)):
        return max(0.0, now_uptime - uptime)
    if isinstance(wall, (int, float)) and PLAUSIBLE <= wall <= now_wall:
        return now_wall - wall
    return None


def _network(carrier_file):
    try:
        operator = str(json.loads(Path(carrier_file).read_text()).get("operator", ""))
    except (OSError, ValueError):
        operator = ""
    return (operator[:3], operator[3:]) if operator.isdigit() and len(operator) in (5, 6) else ("", "")


def _load_seen(path, clock):
    """Duplicate state on a timeline where now is 0 and an entry seen `age` seconds ago is at -age.
    Rows are [serial, msg_id, plmn, lac, cid, calendar, boot, uptime]; rows written before boots were recorded
    have the calendar time only and are judged as from another boot."""
    dedup = cb_pdu.Dedup()
    try:
        for row in json.loads(path.read_text()):
            if not isinstance(row, list) or len(row) not in (6, 8):
                continue
            age = _age(clock, *row[5:])
            if age is not None and age <= dedup.ttl:
                dedup.seen_at[tuple(row[:5])] = -age
    except (OSError, ValueError, TypeError):
        pass
    return dedup


def _load_pages(path):
    try:
        pages = json.loads(path.read_text())
        return pages if isinstance(pages, dict) else {}
    except (OSError, ValueError):
        return {}


def _atomic(path, text):
    """Durable replace: every byte written (short writes are continued), file fsync, rename, directory fsync.
    Any failure removes the temporary file and raises OSError; the previous file is untouched."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    data = text.encode()
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o660)
    try:
        # 0660 whatever the umask: the alert history is shared by the radio's receiver, root's hook and the GUI,
        # which acknowledges and deletes (group radio; the directory is setgid radio, privileges.md step 3)
        os.fchmod(fd, 0o660)
        try:
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise OSError(errno.EIO, "short write")
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temporary, path)
    except OSError:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _history(path):
    try:
        return path.read_text().splitlines()
    except OSError:
        return []


def process(root="/var/lib/flip/alerts", carrier_file="/etc/flip/carrier.json", now=None,
            preference_dir="/etc/flip", language="en", clock=None):
    """clock: (calendar, boot id, boot-time seconds), for tests. `now` alone (older callers) is a calendar time
    on a single boot whose boot-time clock runs with it."""
    from alert_ui import preferences, should_present
    root = Path(root)
    root.mkdir(mode=0o770, parents=True, exist_ok=True)       # its mode on the phone: flip-stock-radio's (2770)
    if clock is None:
        clock = _clock() if now is None else (now, "-", now)
    now, boot, uptime = clock
    mcc, mnc = _network(carrier_file)
    try:
        config = cell_broadcast.for_network(cell_broadcast.load(), mcc, mnc)
    except (OSError, ValueError, KeyError):
        config = {}
    prefs = preferences(preference_dir)
    new, consumed = [], []
    with open(root / "alerts.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        dedup = _load_seen(root / "seen.json", clock)
        lines = _history(root / "alerts.jsonl")
        for line in lines:                                  # the history is the authority: an alert already
            try:                                            # stored is never stored twice, even if the
                old = json.loads(line)                      # duplicate state could not be saved last time
                age = _age(clock, old["received"], old.get("boot"), old.get("uptime"))
                if age is not None and age <= dedup.ttl:
                    dedup.seen_at.setdefault((old["serial"], old["msg_id"], mcc + mnc, -1, -1), -age)
            except (ValueError, KeyError, TypeError):
                continue
        assembler, waiting = cb_pdu.Assembler(), {}
        known, stamps = _load_pages(root / "pages.json"), {}
        for path in sorted(root.glob("*.cb")):
            try:
                page = bytes.fromhex(path.read_text().strip())
                received = path.stat().st_mtime
                header = cb_pdu.parse(page)
            except (OSError, ValueError, IndexError, cb_pdu.CbError):
                consumed.append(path)                       # unreadable or malformed: nothing to keep
                continue
            # When did this page arrive? Its stamp from the first time it was seen, if that was in this boot;
            # else its file time when that is believable; else now (the hour starts again, the page is kept).
            stamp = known.get(path.name)
            age = _age(clock, None, *stamp[1:3]) if isinstance(stamp, list) and len(stamp) == 3 else None
            if age is None:
                age = _age(clock, received) or 0.0
                stamp = [now - age, boot, uptime - age]
            stamps[path.name] = stamp
            arrived = -age                                  # on the timeline where now is 0
            group = (header["serial"], header["msg_id"])
            waiting.setdefault(group, []).append((path, age))
            message = assembler.add(page, mcc + mnc, now=arrived)
            single = header.get("etws_primary") or header["format"] == "umts" or header["pages"] == 1
            if message is None and not single:
                continue                                    # more pages expected
            consumed += [p for p, _ in waiting.pop(group)]
            if message is None or dedup.seen(message, mcc + mnc, now=arrived):
                continue
            if not should_present(config, message, prefs, language):
                continue
            new.append(dict(received=int(received), boot=boot, uptime=round(uptime - age, 3), category=cb_pdu.category(message["msg_id"], config) or "other",
                            msg_id=message["msg_id"], serial=message["serial"], language=message.get("language"),
                            text=message.get("text", ""), etws=message.get("warning_type") if message.get("etws_primary") else None,
                            read=False))
        for pages in waiting.values():                      # incomplete multi-page alerts
            consumed += [p for p, age in pages if age > cb_pdu.CONCAT_TTL]
        # Order matters for power loss and full storage: history first (an OSError here leaves pages, history
        # and duplicate state exactly as they were, to be retried on the next page or boot), then the duplicate
        # state, and only then are the source pages removed.
        if new:
            lines += [json.dumps(a, ensure_ascii=False, sort_keys=True) for a in new]
            _atomic(root / "alerts.jsonl", "\n".join(lines[-HISTORY_MAX:]) + "\n")
        _atomic(root / "seen.json", json.dumps([[*k, now + t, boot, uptime + t] for k, t in dedup.seen_at.items()]) + "\n")
        gone = {p.name for p in consumed}
        remaining = {n: s for n, s in stamps.items() if n not in gone}
        if remaining != known:                              # only pages still waiting; usually nothing to write
            _atomic(root / "pages.json", json.dumps(remaining) + "\n")
        for path in consumed:                               # only after the history is durable
            try:
                path.unlink()
            except OSError:
                pass
    return new
