#!/usr/bin/python3 -IB
"""flip-lock: the phone's screen lock credential (stock TctSettings "Screen lock": PIN or Password).

    flip-lock status                 "none" or "pin" or "password", then "wait SECONDS" while wrong tries lock it
    flip-lock set pin|password       stdin: the current secret (empty line when none is set), then the new one
    flip-lock check                  stdin: the secret; exit 0 right, 1 wrong ("wait N" when that started a wait),
                                     2 waiting ("wait N"), 3 no lock set
    flip-lock clear                  stdin: the current secret; the lock removed

The secret is never stored nor passed in arguments: a PBKDF2-HMAC-SHA256 of it with a random 16-byte salt
(200000 iterations: 0.36 s on the 4058G), compared in constant time. Wrong tries wait as AOSP's GateKeeper
(ComputeRetryTimeout): 30 s after the 5th and 10th, 30 s after each from the 11th to the 29th, then doubling every
10 tries from the 30th, a day from the 140th. The count survives a reboot; a wait in progress at a reboot starts
again in full (never shorter). Files: FLIP_LOCK_DIR (/var/lib/flip/lock), 0700/0600, written whole and durably.
Codes as stock LockPatternUtils: a PIN is 4 to 16 digits; a password 4 to 16 printable characters with a letter."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib/flip"))

ITERATIONS = 200000
DAY = 86400


def directory():
    path = Path(os.environ.get("FLIP_LOCK_DIR", "/var/lib/flip/lock"))
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def write(name, value):
    from flip_atomic import write_bytes
    write_bytes(directory() / name, (json.dumps(value, sort_keys=True) + "\n").encode(), mode=0o600)


def read(name):
    try:
        value = json.loads((directory() / name).read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise RuntimeError("Lock state unreadable") from error   # never read as "no lock"
    if not isinstance(value, dict):
        raise RuntimeError("Lock state unreadable")
    return value


def valid(kind, secret):
    if not 4 <= len(secret) <= 16:
        return False
    if kind == "pin":
        return secret.isascii() and secret.isdigit()
    return secret.isprintable() and any(c.isalpha() for c in secret)


def derive(secret, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", secret.encode(), salt, iterations)


def matches(credential, secret):
    try:
        salt, expected = bytes.fromhex(credential["salt"]), bytes.fromhex(credential["hash"])
        iterations = int(credential["iterations"])
    except (KeyError, ValueError, TypeError) as error:
        raise RuntimeError("Lock state unreadable") from error
    return hmac.compare_digest(derive(secret, salt, iterations), expected)


def retry_timeout(count):
    """AOSP system/gatekeeper ComputeRetryTimeout, in seconds."""
    if count <= 0:
        return 0
    if count <= 10:
        return 30 if count % 5 == 0 else 0
    if count < 30:
        return 30
    if count < 140:
        return 30 << ((count - 30) // 10)
    return DAY


def boot_id():
    return Path(os.environ.get("FLIP_LOCK_BOOT_ID", "/proc/sys/kernel/random/boot_id")).read_text().strip()


def waiting():
    """Seconds left of the wait the wrong tries started (0: none)."""
    failures = read("failures") or {}
    seconds = retry_timeout(int(failures.get("count", 0)))
    if not seconds:
        return 0
    now = time.monotonic()
    if failures.get("boot") != boot_id():          # rebooted during it: the full wait from now, never shorter
        failures.update(boot=boot_id(), since=now)
        write("failures", failures)
    return max(0, int(seconds - (now - float(failures.get("since", now))) + 0.999))


def fail():
    failures = read("failures") or {}
    count = int(failures.get("count", 0)) + 1
    write("failures", {"count": count, "boot": boot_id(), "since": time.monotonic()})
    return retry_timeout(count)


def kind_of():
    credential = read("credential")
    return credential.get("type") if credential else "none"


def main(argv):
    if not argv or argv[0] not in ("status", "set", "check", "clear") or (argv[0] == "set") != (len(argv) == 2) \
            or (argv[0] == "set" and argv[1] not in ("pin", "password")):
        print(__doc__.split("\n\n")[0], file=sys.stderr)
        return 64
    lines = sys.stdin.read(256).split("\n") if argv[0] != "status" else []
    credential = read("credential")
    if argv[0] == "status":
        left = waiting() if credential else 0
        print(kind_of() + (f"\nwait {left}" if left else ""))
        return 0
    if argv[0] == "check" and not credential:
        return 3
    if credential:                                  # check, clear and changing a lock all need the current one
        left = waiting()
        if left:
            print(f"wait {left}")
            return 2
        if not matches(credential, lines[0]):
            seconds = fail()
            if seconds:
                print(f"wait {seconds}")
            return 1
        write("failures", {"count": 0})
    if argv[0] == "check":
        return 0
    if argv[0] == "clear":
        (directory() / "credential").unlink(missing_ok=True)
        return 0
    new = lines[1] if len(lines) > 1 else ""
    if not valid(argv[1], new):
        print("PIN: 4 to 16 digits" if argv[1] == "pin" else "Password: 4 to 16 characters, with a letter",
              file=sys.stderr)
        return 65
    salt = os.urandom(16)
    write("credential", {"version": 1, "type": argv[1], "salt": salt.hex(), "iterations": ITERATIONS,
                         "hash": derive(new, salt, ITERATIONS).hex()})
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (RuntimeError, OSError) as error:
        print(f"Screen lock unavailable: {error}", file=sys.stderr)
        sys.exit(70)
