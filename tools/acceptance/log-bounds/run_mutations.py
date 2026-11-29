#!/usr/bin/python3 -B
"""Mutation pass for the log bounds: each mutation breaks one rule in the production code; the named check must fail.
The file is restored after each run (also on error or Ctrl-C). Run alone: it edits the tree it is in.
Not listed, because it is equivalent: creating the journal 0644 (the same writer narrows any group/other bit with
fchmod before its first byte, which J4 covers).

    python3 -B tools/acceptance/log-bounds/run_mutations.py [NAME...]
"""
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SUITE = ["python3", "-B", str(HERE / "test_log_bounds.py")]
MUTATIONS = [
    ("J1 no identity re-check under the lock", "build/tools/flip-journal.h",
     "if (stat(path, &named) || named.st_dev != opened.st_dev || named.st_ino != opened.st_ino) {", "if (0 && stat(path, &named)) {",
     SUITE + ["-k", "test_c_writer"]),
    ("J2 never rotates", "build/tools/flip-journal.h",
     "opened.st_size + (off_t)left > FLIP_JOURNAL_LIMIT", "opened.st_size + (off_t)left > 2 * FLIP_JOURNAL_LIMIT * 1024",
     SUITE + ["-k", "test_c_writer"]),
    ("J4 legacy journal not narrowed", "build/tools/flip-journal.h",
     "if ((opened.st_mode & 077) && fchmod(fd, 0600))", "if (0 && fchmod(fd, 0600))", SUITE + ["-k", "test_c_writer"]),
    ("J5 legacy journal retired before it is narrowed", "build/tools/flip-journal.h",
     "        if ((opened.st_mode & 077) && fchmod(fd, 0600)) return flip_journal_fail(fd, errno);\n"
     "        char last = '\\n';",
     "        if ((opened.st_mode & 077) && opened.st_size + size <= FLIP_JOURNAL_LIMIT && fchmod(fd, 0600))\n"
     "            return flip_journal_fail(fd, errno);\n"
     "        char last = '\\n';", SUITE + ["-k", "test_c_writer"]),
    ("J6 writes without the lock", "build/tools/flip-journal.h",
     "if (locked) return flip_journal_fail(fd, errno);", "(void)locked;", SUITE + ["-k", "test_c_writer"]),
    ("J7 next record not on a fresh line", "build/tools/flip-journal.h",
     "const char *data = last == '\\n' ? record : buffer;", "const char *data = record;",
     SUITE + ["-k", "test_c_writer"]),
    ("J8 a short write is not continued", "build/tools/flip-journal.h",
     "if (written > 0) { data += written; left -= (size_t)written; }", "if (written > 0) error = EIO;",
     SUITE + ["-k", "test_c_writer"]),
    ("P1 Python writer skips the identity check", "build/rootfs-overlay/usr/local/lib/flip/flip_journal.py",
     "if (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):", "if False:",
     SUITE + ["-k", "test_c_and_python"]),
    ("P2 Python writer retires a legacy journal before narrowing it",
     "build/rootfs-overlay/usr/local/lib/flip/flip_journal.py",
     "            if opened.st_mode & 0o077:\n                os.fchmod(fd, 0o600)\n",
     "            if opened.st_mode & 0o077 and opened.st_size + len(record) <= LIMIT:\n                os.fchmod(fd, 0o600)\n",
     SUITE + ["-k", "test_python_writer_retires"]),
    ("P3 Python record not on a fresh line", "build/rootfs-overlay/usr/local/lib/flip/flip_journal.py",
     "data = DAMAGED + record", "data = record", SUITE + ["-k", "test_python_writer_keeps"]),
    ("U1 interface drops the retired journal", "build/gui/apps.c",
     "modem_events_retired(event_device,event_inode,pos,event_anchor,event_anchor_size,&discard_line);", ";",
     [str(HERE / "run-ui-rotation.sh")]),
    ("U2 interface rereads the retired journal from its start", "build/gui/apps.c",
     "if(same)modem_events_read(f,pos,discard_line);", "if(same)modem_events_read(f,0,discard_line);",
     [str(HERE / "run-ui-rotation.sh")]),
    ("C1 call history ignores the retired journal", "build/rootfs-overlay/usr/local/lib/flip/call_store.py",
     "            self._ingest(file, offset, source)\n            return True", "            return False",
     SUITE + ["-k", "CallHistory"]),
    ("C2 call history trusts a journal that is gone", "build/rootfs-overlay/usr/local/lib/flip/call_store.py",
     "                if not self._retired(path, old.get('source'), offset):", "                if False:",
     SUITE + ["-k", "CallHistory"]),
    ("R1 call snapshot under the umask", "build/tools/flip-rild.c",
     "FILE *f = snapshot_fd >= 0 && !fchmod(snapshot_fd, 0600) ?", "FILE *f = snapshot_fd >= 0 && !fchmod(snapshot_fd, 0644) ?",
     SUITE + ["-k", "Radio"]),
    ("M1 modem frontend journals the PDU", "build/tools/flip-modemd.c",
     "\tif (pdu_follows) pdu_follows = 0;\n\telse {", "\tif (0) pdu_follows = 0;\n\telse {", SUITE + ["-k", "ModemFrontend"]),
    ("V1 collector leaves its staging file", "build/tools/android-logs.h",
     "\tvendor_log_sweep(path);\n", "", SUITE + ["-k", "VendorCollector"]),
    ("S1 bounded_log never rotates", "build/rootfs-overlay/usr/local/lib/flip/bounded-log.sh",
     'then mv -f "$1" "$1.1" || return 1; fi', "then :; fi", SUITE + ["-k", "test_bounded_log"]),
    ("S2 logged keeps the caller's pipe", "build/rootfs-overlay/usr/local/lib/flip/bounded-log.sh",
     'exec "$@" > /dev/null 2>&1', 'exec "$@"', SUITE + ["-k", "test_logged"]),
    ("S3 logged runs as a child (wrong pid)", "build/rootfs-overlay/usr/local/lib/flip/bounded-log.sh",
     '[ ! -x "$shim" ] || exec "$shim" --log-exec "$@"', '[ ! -x "$shim" ] || { "$shim" --log-exec "$@"; exit; }',
     SUITE + ["-k", "test_logged"]),
    ("S4 a boot start appends to a file again", "build/rootfs-overlay/etc/init.d/flip-radio",
     "\t\tlogged flip-modem up &\n", "\t\tflip-modem up >> /var/log/flip-radio.log 2>&1 &\n",
     SUITE + ["-k", "test_no_script"]),
    ("S5 deadman appends without its bound", "build/rootfs-overlay/usr/local/sbin/flip-deadman",
     '{ bounded_log "$STATE/logs/battery.log" &&', "{ true &&", SUITE + ["-k", "test_no_script"]),
]


def run(name, path, old, new, command):
    target = ROOT / path
    original = target.read_text()
    if original.count(old) != 1:
        return f"{name}: SETUP ({old!r} found {original.count(old)} times)"
    target.write_text(original.replace(old, new))
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=900)
    finally:
        target.write_text(original)
    return f"{name}: {'caught' if result.returncode else 'SURVIVED'}"


def main():
    wanted = sys.argv[1:]
    lines = [run(*m) for m in MUTATIONS if not wanted or m[0].split()[0] in wanted]
    print("\n".join(lines))
    survived = [line for line in lines if not line.endswith("caught")]
    print(f"{len(lines) - len(survived)}/{len(lines)} mutations caught")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
