#!/usr/bin/env python3
"""Validate and apply root SSH/account provisioning in a Debian rootfs tree.

Environment contract (mutually exclusive):
  FLIP_ROOT_AUTHORIZED_KEYS=<path>   OpenSSH public-key file for root over USB RNDIS
  FLIP_NO_REMOTE_ACCESS=1            Explicit opt-out: install no SSH authorized_keys

Modes:
  provision-rootfs-access.py --check <rootfs-dir>   validate inputs and target tree only
  provision-rootfs-access.py --apply <rootfs-dir>   validate first, then update rootfs
"""
import base64
import binascii
import errno
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tempfile

MAX_AUTHORIZED_KEYS_BYTES = 65536
SSH_KEYGEN_TIMEOUT_SECONDS = 3.0
ENV_KEYS = "FLIP_ROOT_AUTHORIZED_KEYS"
ENV_OPTOUT = "FLIP_NO_REMOTE_ACCESS"

ACCEPTED_KEY_TYPES = frozenset({
    "ssh-ed25519",
    "sk-ssh-ed25519@openssh.com",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "sk-ecdsa-sha2-nistp256@openssh.com",
    "ssh-rsa",
})

ECDSA_COORD_BYTES = {
    "nistp256": 32,
    "nistp384": 48,
    "nistp521": 66,
}

SSHD_DROPIN_GLOB = "/etc/ssh/sshd_config.d/*.conf"

SSHD_STRIP_DIRECTIVES = frozenset({
    "listenaddress",
    "permitrootlogin",
    "pubkeyauthentication",
    "passwordauthentication",
    "kbdinteractiveauthentication",
    "challengeresponseauthentication",
    "permitemptypasswords",
})


class ProvisioningError(Exception):
    """Raised when input or target rootfs validation fails before any write."""


def _write_all(fd: int, payload: bytes) -> None:
    remaining = memoryview(payload)
    while remaining:
        written = os.write(fd, remaining)
        if written == 0:
            raise OSError(errno.EIO, "short write with no progress")
        remaining = remaining[written:]


def _read_ssh_string(blob: bytes, offset: int) -> tuple[bytes, int]:
    if offset + 4 > len(blob):
        raise ProvisioningError("truncated OpenSSH key structure")
    (length,) = struct.unpack(">I", blob[offset : offset + 4])
    end = offset + 4 + length
    if end > len(blob):
        raise ProvisioningError("truncated OpenSSH key field")
    return blob[offset + 4 : end], end


def _read_positive_mpint(blob: bytes, offset: int) -> tuple[int, int]:
    raw, end = _read_ssh_string(blob, offset)
    if not raw or (raw[0] & 0x80):
        raise ProvisioningError("invalid OpenSSH mpint sign encoding")
    if raw[0] == 0 and (len(raw) == 1 or (raw[1] & 0x80) == 0):
        raise ProvisioningError("non-minimal OpenSSH mpint encoding")
    return int.from_bytes(raw, "big"), end


def _validate_ecdsa_point(point: bytes, coord_len: int) -> None:
    if len(point) == 1 + 2 * coord_len and point[0] == 0x04:
        return
    if len(point) == 1 + coord_len and point[0] in (0x02, 0x03):
        return
    raise ProvisioningError("invalid ECDSA public point encoding")


def _validate_pubkey_blob(key_type: str, blob_b64: str) -> tuple[int, str, str]:
    try:
        blob = base64.b64decode(blob_b64.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error) as exc:
        raise ProvisioningError("invalid base64 key payload") from exc
    if not blob or base64.b64encode(blob).decode("ascii") != blob_b64:
        raise ProvisioningError("non-canonical base64 key payload")

    raw_type, off = _read_ssh_string(blob, 0)
    try:
        blob_type = raw_type.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ProvisioningError("non-ASCII key type inside key blob") from exc
    if blob_type != key_type:
        raise ProvisioningError("key blob type does not match line header")

    if key_type == "ssh-ed25519":
        pk, off = _read_ssh_string(blob, off)
        if len(pk) != 32:
            raise ProvisioningError("invalid ssh-ed25519 public key length")
        expected_bits, expected_tag = 256, "ED25519"
    elif key_type == "sk-ssh-ed25519@openssh.com":
        pk, off = _read_ssh_string(blob, off)
        app, off = _read_ssh_string(blob, off)
        if len(pk) != 32 or not (1 <= len(app) <= 1024):
            raise ProvisioningError("invalid sk-ssh-ed25519 public key")
        expected_bits, expected_tag = 256, "ED25519-SK"
    elif key_type.startswith("ecdsa-sha2-"):
        curve = key_type[len("ecdsa-sha2-") :]
        coord_len = ECDSA_COORD_BYTES[curve]
        raw_curve, off = _read_ssh_string(blob, off)
        point, off = _read_ssh_string(blob, off)
        if raw_curve != curve.encode("ascii"):
            raise ProvisioningError("ECDSA curve mismatch in key blob")
        _validate_ecdsa_point(point, coord_len)
        expected_bits = {"nistp256": 256, "nistp384": 384, "nistp521": 521}[curve]
        expected_tag = "ECDSA"
    elif key_type == "sk-ecdsa-sha2-nistp256@openssh.com":
        raw_curve, off = _read_ssh_string(blob, off)
        point, off = _read_ssh_string(blob, off)
        app, off = _read_ssh_string(blob, off)
        if raw_curve != b"nistp256" or not (1 <= len(app) <= 1024):
            raise ProvisioningError("invalid sk-ecdsa public key")
        _validate_ecdsa_point(point, 32)
        expected_bits, expected_tag = 256, "ECDSA-SK"
    elif key_type == "ssh-rsa":
        exponent, off = _read_positive_mpint(blob, off)
        modulus, off = _read_positive_mpint(blob, off)
        if exponent < 3 or exponent % 2 == 0:
            raise ProvisioningError("invalid RSA public exponent")
        if modulus % 2 == 0 or modulus.bit_length() < 2048:
            raise ProvisioningError("RSA key modulus must be at least 2048 bits")
        expected_bits, expected_tag = modulus.bit_length(), "RSA"
    else:
        raise ProvisioningError("unsupported OpenSSH public key type")

    if off != len(blob):
        raise ProvisioningError("trailing bytes in OpenSSH public key blob")

    fp_b64 = base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
    return expected_bits, expected_tag, f"SHA256:{fp_b64}"


def _find_ssh_keygen() -> str:
    env_path = os.environ.get("PATH")
    resolved = shutil.which("ssh-keygen", path=env_path)
    if not resolved:
        raise ProvisioningError(
            "ssh-keygen is required on the host to validate OpenSSH public keys"
        )
    return resolved


def _verify_ssh_keygen_output(
    lineno: int,
    stdout: bytes,
    stderr: bytes,
    expected_bits: int,
    expected_tag: str,
    expected_fp: str,
) -> None:
    if stderr:
        raise ProvisioningError(
            f"{ENV_KEYS}:{lineno}: unexpected stderr output from ssh-keygen -l"
        )
    if b"\x00" in stdout:
        raise ProvisioningError(
            f"{ENV_KEYS}:{lineno}: unexpected NUL byte in ssh-keygen -l output"
        )
    try:
        text_out = stdout.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ProvisioningError(
            f"{ENV_KEYS}:{lineno}: unexpected non-ASCII ssh-keygen -l output"
        ) from exc
    if not text_out.endswith("\n") or "\n" in text_out[:-1] or "\r" in text_out:
        raise ProvisioningError(
            f"{ENV_KEYS}:{lineno}: unexpected line count in ssh-keygen -l output"
        )
    parts = text_out[:-1].split(" ", 2)
    if len(parts) != 3:
        raise ProvisioningError(
            f"{ENV_KEYS}:{lineno}: malformed ssh-keygen -l output"
        )
    bits_str, fp_str, comment_and_type = parts
    if not (bits_str.isascii() and bits_str.isdigit()) or int(bits_str) != expected_bits:
        raise ProvisioningError(
            f"{ENV_KEYS}:{lineno}: unexpected key bit length in ssh-keygen -l output"
        )
    if fp_str != expected_fp:
        raise ProvisioningError(
            f"{ENV_KEYS}:{lineno}: key fingerprint mismatch in ssh-keygen -l output"
        )
    suffix = f" ({expected_tag})"
    if not comment_and_type.endswith(suffix) or len(comment_and_type) <= len(suffix):
        raise ProvisioningError(
            f"{ENV_KEYS}:{lineno}: unexpected key type in ssh-keygen -l output"
        )


def _validate_records_with_ssh_keygen(
    records: list[tuple[int, int, str, str, str]],
) -> None:
    ssh_keygen = _find_ssh_keygen()
    run_env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "LC_ALL": "C",
    }
    with tempfile.TemporaryDirectory(prefix="flip-keycheck-") as tmp_dir:
        os.chmod(tmp_dir, 0o700)
        tmp_root = Path(tmp_dir)
        for idx, (lineno, expected_bits, expected_tag, expected_fp, record_line) in enumerate(records):
            rec_path = tmp_root / f"record-{idx}.pub"
            open_flags = (
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0)
            )
            fd = os.open(rec_path, open_flags, 0o600)
            try:
                os.fchmod(fd, 0o600)
                _write_all(fd, record_line.encode("utf-8"))
            except BaseException:
                os.close(fd)
                try:
                    rec_path.unlink()
                except OSError:
                    pass
                raise
            else:
                os.close(fd)

            try:
                proc = subprocess.run(
                    [ssh_keygen, "-l", "-f", str(rec_path)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=SSH_KEYGEN_TIMEOUT_SECONDS,
                    env=run_env,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise ProvisioningError(
                    f"{ENV_KEYS}:{lineno}: ssh-keygen timed out validating public key"
                ) from exc
            except OSError as exc:
                raise ProvisioningError(
                    f"cannot execute ssh-keygen to validate {ENV_KEYS} ({exc.strerror})"
                ) from exc
            finally:
                try:
                    rec_path.unlink()
                except OSError:
                    pass

            if proc.returncode != 0:
                raise ProvisioningError(
                    f"{ENV_KEYS}:{lineno}: rejected by OpenSSH ssh-keygen (exit {proc.returncode})"
                )
            _verify_ssh_keygen_output(
                lineno=lineno,
                stdout=proc.stdout,
                stderr=proc.stderr,
                expected_bits=expected_bits,
                expected_tag=expected_tag,
                expected_fp=expected_fp,
            )


def _reject_key_path_symlinks(key_path: str) -> None:
    if not os.path.isabs(key_path):
        cur = Path.cwd()
        for part in Path(key_path).parts[:-1]:
            if part in ("", "."):
                continue
            cur = cur / part
            try:
                pst = os.lstat(cur)
            except OSError as exc:
                raise ProvisioningError(
                    f"{ENV_KEYS} parent path cannot be inspected ({exc.strerror})"
                ) from exc
            if stat.S_ISLNK(pst.st_mode):
                raise ProvisioningError(
                    f"refusing symlink directory in {ENV_KEYS} path"
                )

    parent = os.path.dirname(os.path.abspath(key_path))
    try:
        parent_st = os.lstat(parent)
    except OSError as exc:
        raise ProvisioningError(
            f"{ENV_KEYS} directory does not exist ({exc.strerror})"
        ) from exc
    if stat.S_ISLNK(parent_st.st_mode):
        raise ProvisioningError(f"refusing symlink parent directory for {ENV_KEYS}")
    if not stat.S_ISDIR(parent_st.st_mode):
        raise ProvisioningError(f"{ENV_KEYS} parent is not a directory")


def _load_and_validate_keys(key_path: str, rootfs_real: str) -> bytes:
    if "\x00" in key_path:
        raise ProvisioningError(f"{ENV_KEYS} path contains NUL byte")
    if not key_path.strip():
        raise ProvisioningError(f"{ENV_KEYS} is empty")

    _reject_key_path_symlinks(key_path)

    try:
        st = os.lstat(key_path)
    except FileNotFoundError as exc:
        raise ProvisioningError(f"{ENV_KEYS} file does not exist") from exc
    except OSError as exc:
        raise ProvisioningError(
            f"cannot stat {ENV_KEYS} ({exc.strerror})"
        ) from exc

    if stat.S_ISLNK(st.st_mode):
        raise ProvisioningError(f"refusing symlink for {ENV_KEYS}")
    if stat.S_ISDIR(st.st_mode):
        raise ProvisioningError(f"{ENV_KEYS} names a directory, expected a regular file")
    if not stat.S_ISREG(st.st_mode):
        raise ProvisioningError(f"{ENV_KEYS} must be a regular file")

    resolved_key = os.path.realpath(key_path)
    if resolved_key == rootfs_real or resolved_key.startswith(rootfs_real + os.sep):
        raise ProvisioningError(f"{ENV_KEYS} must not point inside the target rootfs")

    open_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(key_path, open_flags)
    except OSError as exc:
        raise ProvisioningError(
            f"cannot read {ENV_KEYS} ({exc.strerror})"
        ) from exc

    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino):
            raise ProvisioningError(f"{ENV_KEYS} changed while opening")
        if fst.st_size == 0:
            raise ProvisioningError(f"{ENV_KEYS} is empty")
        if fst.st_size > MAX_AUTHORIZED_KEYS_BYTES:
            raise ProvisioningError(
                f"{ENV_KEYS} exceeds {MAX_AUTHORIZED_KEYS_BYTES}-byte limit"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 16384)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_AUTHORIZED_KEYS_BYTES:
                raise ProvisioningError(
                    f"{ENV_KEYS} exceeds {MAX_AUTHORIZED_KEYS_BYTES}-byte limit"
                )
            chunks.append(chunk)
        raw = b"".join(chunks)
    finally:
        os.close(fd)

    if not raw:
        raise ProvisioningError(f"{ENV_KEYS} is empty")
    if b"\x00" in raw:
        raise ProvisioningError(f"{ENV_KEYS} contains NUL byte")

    lower_raw = raw.lower()
    if b"private key" in lower_raw or b"-----begin " in lower_raw:
        raise ProvisioningError(
            f"refusing private key material in {ENV_KEYS}; supply an OpenSSH public-key (.pub) file"
        )

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProvisioningError(f"{ENV_KEYS} is not valid UTF-8 text") from exc

    for ch in text:
        code = ord(ch)
        if (code < 32 and ch not in ("\n", "\t")) or code == 127:
            raise ProvisioningError(f"{ENV_KEYS} contains disallowed control characters")

    records: list[tuple[int, int, str, str, str]] = []
    for lineno, line in enumerate(text.split("\n"), 1):
        stripped = line.strip(" \t")
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(None, 2)
        if len(parts) < 2:
            raise ProvisioningError(
                f"{ENV_KEYS}:{lineno}: expected '<key-type> <base64-key> [comment]'"
            )
        key_type, blob_b64 = parts[0], parts[1]
        if key_type not in ACCEPTED_KEY_TYPES:
            raise ProvisioningError(
                f"{ENV_KEYS}:{lineno}: unsupported or invalid OpenSSH public-key type"
            )
        try:
            expected_bits, expected_tag, expected_fp = _validate_pubkey_blob(
                key_type, blob_b64
            )
        except ProvisioningError as exc:
            raise ProvisioningError(f"{ENV_KEYS}:{lineno}: {exc}") from exc

        if len(parts) == 3:
            record_line = f"{key_type} {blob_b64} {parts[2]}\n"
        else:
            record_line = f"{key_type} {blob_b64}\n"
        records.append((lineno, expected_bits, expected_tag, expected_fp, record_line))

    if not records:
        raise ProvisioningError(f"{ENV_KEYS} contains no OpenSSH public keys")

    _validate_records_with_ssh_keygen(records)

    return "".join(rec[4] for rec in records).encode("utf-8")


def _resolve_input_policy(rootfs_real: str) -> bytes | None:
    raw_keys = os.environ.get(ENV_KEYS)
    raw_optout = os.environ.get(ENV_OPTOUT, "")

    if raw_optout not in ("", "0", "1"):
        raise ProvisioningError(f"{ENV_OPTOUT} must be '1' when set")
    if raw_optout == "1":
        if raw_keys is not None and raw_keys != "":
            raise ProvisioningError(
                f"{ENV_KEYS} and {ENV_OPTOUT}=1 are mutually exclusive"
            )
        return None

    if raw_keys is None or not raw_keys.strip():
        raise ProvisioningError(
            f"missing {ENV_KEYS}: set {ENV_KEYS}=/path/to/authorized_keys.pub "
            f"(or {ENV_OPTOUT}=1 to build an image with no SSH keys)"
        )
    return _load_and_validate_keys(raw_keys, rootfs_real)


def _assert_not_symlink(path: Path, label: str) -> os.stat_result | None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ProvisioningError(f"cannot inspect {label} ({exc.strerror})") from exc
    if stat.S_ISLNK(st.st_mode):
        raise ProvisioningError(f"refusing symlink at target {label}")
    return st


def _read_target_text(path: Path, label: str) -> tuple[str, os.stat_result]:
    st = _assert_not_symlink(path, label)
    if st is None:
        raise ProvisioningError(f"target rootfs missing required {label}")
    if not stat.S_ISREG(st.st_mode):
        raise ProvisioningError(f"target {label} is not a regular file")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ProvisioningError(f"cannot read target {label} ({exc.strerror})") from exc
    if b"\x00" in raw:
        raise ProvisioningError(f"target {label} contains NUL byte")
    try:
        return raw.decode("utf-8"), st
    except UnicodeDecodeError as exc:
        raise ProvisioningError(f"target {label} is not valid UTF-8") from exc


def _prepare_passwd(text: str) -> bytes:
    lines = text.splitlines()
    out: list[str] = []
    root_count = 0
    for line in lines:
        if line.startswith("root:"):
            fields = line.split(":")
            if len(fields) != 7:
                raise ProvisioningError("malformed root entry in target /etc/passwd")
            fields[1] = "x"
            out.append(":".join(fields))
            root_count += 1
        else:
            out.append(line)
    if root_count != 1:
        raise ProvisioningError("target /etc/passwd must contain exactly one root entry")
    return ("\n".join(out) + "\n").encode("utf-8")


def _prepare_shadow(text: str, label: str, require_root: bool) -> bytes:
    lines = text.splitlines()
    out: list[str] = []
    root_count = 0
    for line in lines:
        if line.startswith("root:"):
            fields = line.split(":")
            if len(fields) != 9:
                raise ProvisioningError(f"malformed root entry in target {label}")
            fields[1] = "!"
            out.append(":".join(fields))
            root_count += 1
        else:
            out.append(line)
    if require_root and root_count != 1:
        raise ProvisioningError(f"target {label} must contain exactly one root entry")
    return ("\n".join(out) + ("\n" if out else "")).encode("utf-8")


def _extract_sshd_keyword(stripped: str) -> str:
    if stripped.startswith('"'):
        end_quote = stripped.find('"', 1)
        if end_quote > 1:
            return stripped[1:end_quote].lower()
    return re.split(r"[\s=]+", stripped, maxsplit=1)[0].lower()


def _check_sshd_dropins(sshd_dir: Path) -> None:
    dropin_dir = sshd_dir / "sshd_config.d"
    st = _assert_not_symlink(dropin_dir, "/etc/ssh/sshd_config.d")
    if st is None:
        return
    if not stat.S_ISDIR(st.st_mode):
        raise ProvisioningError("target /etc/ssh/sshd_config.d is not a directory")
    for entry in sorted(dropin_dir.iterdir()):
        if not entry.name.endswith(".conf"):
            continue
        content, _ = _read_target_text(entry, f"/etc/ssh/sshd_config.d/{entry.name}")
        for raw_line in content.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            keyword = _extract_sshd_keyword(stripped)
            if keyword in ("match", "include") or keyword in SSHD_STRIP_DIRECTIVES:
                raise ProvisioningError(
                    f"conflicting SSH auth directive '{keyword}' in /etc/ssh/sshd_config.d/{entry.name}"
                )


def _validated_sshd_include(line: str) -> str:
    # Every included file must be one of the drop-ins checked in the target rootfs.
    lexer = shlex.shlex(line, posix=True, punctuation_chars="=")
    lexer.whitespace_split = True
    try:
        fields = list(lexer)
    except ValueError as exc:
        raise ProvisioningError("invalid Include in target /etc/ssh/sshd_config") from exc
    if fields[1:2] == ["="]:
        del fields[1]
    if len(fields) != 2 or fields[0].lower() != "include" or fields[1] != SSHD_DROPIN_GLOB:
        raise ProvisioningError("uninspected Include in target /etc/ssh/sshd_config")
    return f"Include {SSHD_DROPIN_GLOB}"


def _prepare_sshd_config(text: str, allow_usb_key_root: bool) -> bytes:
    lines = text.splitlines()
    kept: list[str] = []
    in_managed_block = False

    for line in lines:
        stripped = line.strip()
        if stripped == "# flip2-ssh-begin":
            if in_managed_block:
                raise ProvisioningError("nested # flip2-ssh-begin in target /etc/ssh/sshd_config")
            in_managed_block = True
            continue
        if stripped == "# flip2-ssh-end":
            if not in_managed_block:
                raise ProvisioningError("unmatched # flip2-ssh-end in target /etc/ssh/sshd_config")
            in_managed_block = False
            continue
        if in_managed_block:
            continue

        if stripped and not stripped.startswith("#"):
            keyword = _extract_sshd_keyword(stripped)
            if keyword == "match":
                raise ProvisioningError(
                    "unmanaged Match block in target /etc/ssh/sshd_config"
                )
            if keyword in SSHD_STRIP_DIRECTIVES:
                continue
            if keyword == "include":
                line = _validated_sshd_include(stripped)
        kept.append(line)

    if in_managed_block:
        raise ProvisioningError("unterminated # flip2-ssh-begin in target /etc/ssh/sshd_config")

    while kept and kept[-1] == "":
        kept.pop()

    managed = [
        "# flip2-ssh-begin",
        "PermitRootLogin no",
        "PasswordAuthentication no",
        "KbdInteractiveAuthentication no",
        "PermitEmptyPasswords no",
    ]
    if allow_usb_key_root:
        managed.extend([
            "Match Address 172.16.42.0/24 LocalAddress 172.16.42.1",
            "\tPermitRootLogin prohibit-password",
            "\tPubkeyAuthentication yes",
            "\tPasswordAuthentication no",
            "\tKbdInteractiveAuthentication no",
        ])
    managed.append("# flip2-ssh-end")

    return ("\n".join(kept + managed) + "\n").encode("utf-8")


def _atomic_write(
    path: Path,
    payload: bytes,
    mode: int,
    uid: int | None = None,
    gid: int | None = None,
) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.tmp.", dir=str(path.parent))
    try:
        _write_all(fd, payload)
        os.fchmod(fd, mode)
        if os.geteuid() == 0 and uid is not None and gid is not None:
            os.fchown(fd, uid, gid)
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(tmp_name, path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    try:
        dir_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def provision(rootfs_arg: str, apply_changes: bool) -> None:
    if "\x00" in rootfs_arg or not rootfs_arg.strip():
        raise ProvisioningError("invalid target rootfs path")
    try:
        top_st = os.lstat(rootfs_arg)
    except FileNotFoundError as exc:
        raise ProvisioningError("target rootfs directory does not exist") from exc
    except OSError as exc:
        raise ProvisioningError(f"cannot stat target rootfs ({exc.strerror})") from exc
    if stat.S_ISLNK(top_st.st_mode):
        raise ProvisioningError("refusing symlink target rootfs path")
    if not stat.S_ISDIR(top_st.st_mode):
        raise ProvisioningError("target rootfs path is not a directory")

    rootfs = Path(os.path.realpath(rootfs_arg))
    authorized_keys_bytes = _resolve_input_policy(str(rootfs))

    for rel, must_be_dir in (
        ("etc", True),
        ("etc/ssh", True),
        ("etc/security", True),
        ("root", True),
        ("root/.ssh", True),
    ):
        st = _assert_not_symlink(rootfs / rel, f"/{rel}")
        if st is not None and must_be_dir and not stat.S_ISDIR(st.st_mode):
            raise ProvisioningError(f"target /{rel} is not a directory")

    for rel in ("root/.ssh/authorized_keys", "root/.ssh/authorized_keys2"):
        st = _assert_not_symlink(rootfs / rel, f"/{rel}")
        if st is not None and not stat.S_ISREG(st.st_mode):
            raise ProvisioningError(f"target /{rel} is not a regular file")

    passwd_text, passwd_st = _read_target_text(rootfs / "etc/passwd", "/etc/passwd")
    shadow_text, shadow_st = _read_target_text(rootfs / "etc/shadow", "/etc/shadow")
    sshd_text, sshd_st = _read_target_text(rootfs / "etc/ssh/sshd_config", "/etc/ssh/sshd_config")
    _check_sshd_dropins(rootfs / "etc/ssh")

    new_passwd = _prepare_passwd(passwd_text)
    new_shadow = _prepare_shadow(shadow_text, "/etc/shadow", require_root=True)
    new_sshd = _prepare_sshd_config(sshd_text, allow_usb_key_root=authorized_keys_bytes is not None)

    shadow_backup_path = rootfs / "etc/shadow-"
    shadow_backup_update: tuple[bytes, os.stat_result] | None = None
    if _assert_not_symlink(shadow_backup_path, "/etc/shadow-") is not None:
        sb_text, sb_st = _read_target_text(shadow_backup_path, "/etc/shadow-")
        shadow_backup_update = (_prepare_shadow(sb_text, "/etc/shadow-", require_root=False), sb_st)

    opasswd_path = rootfs / "etc/security/opasswd"
    opasswd_update: tuple[bytes, os.stat_result] | None = None
    if _assert_not_symlink(opasswd_path, "/etc/security/opasswd") is not None:
        op_text, op_st = _read_target_text(opasswd_path, "/etc/security/opasswd")
        kept_op = [ln for ln in op_text.splitlines() if not ln.startswith("root:")]
        opasswd_update = (("\n".join(kept_op) + ("\n" if kept_op else "")).encode("utf-8"), op_st)

    if not apply_changes:
        return

    _atomic_write(rootfs / "etc/passwd", new_passwd, 0o644, passwd_st.st_uid, passwd_st.st_gid)
    shadow_mode = (shadow_st.st_mode & 0o640) or 0o600
    _atomic_write(rootfs / "etc/shadow", new_shadow, shadow_mode, shadow_st.st_uid, shadow_st.st_gid)

    if shadow_backup_update is not None:
        sb_bytes, sb_st = shadow_backup_update
        sb_mode = (sb_st.st_mode & 0o640) or 0o600
        _atomic_write(shadow_backup_path, sb_bytes, sb_mode, sb_st.st_uid, sb_st.st_gid)

    if opasswd_update is not None:
        op_bytes, op_st = opasswd_update
        op_mode = (op_st.st_mode & 0o600) or 0o600
        _atomic_write(opasswd_path, op_bytes, op_mode, op_st.st_uid, op_st.st_gid)

    _atomic_write(rootfs / "etc/ssh/sshd_config", new_sshd, 0o644, sshd_st.st_uid, sshd_st.st_gid)

    root_home = rootfs / "root"
    if not root_home.exists():
        root_home.mkdir(mode=0o700)
    else:
        cur_mode = stat.S_IMODE(os.lstat(root_home).st_mode)
        if cur_mode & 0o022:
            os.chmod(root_home, cur_mode & ~0o022)
    if os.geteuid() == 0:
        os.chown(root_home, 0, 0)

    ssh_dir = root_home / ".ssh"
    auth_keys = ssh_dir / "authorized_keys"
    auth_keys2 = ssh_dir / "authorized_keys2"

    if authorized_keys_bytes is not None:
        if not ssh_dir.exists():
            ssh_dir.mkdir(mode=0o700)
        os.chmod(ssh_dir, 0o700)
        if os.geteuid() == 0:
            os.chown(ssh_dir, 0, 0)
        _atomic_write(auth_keys, authorized_keys_bytes, 0o600, 0, 0)
        if auth_keys2.exists():
            auth_keys2.unlink()
    else:
        if auth_keys.exists():
            auth_keys.unlink()
        if auth_keys2.exists():
            auth_keys2.unlink()
        if ssh_dir.exists():
            os.chmod(ssh_dir, 0o700)
            if os.geteuid() == 0:
                os.chown(ssh_dir, 0, 0)


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("--check", "--apply"):
        sys.stderr.write(
            "usage: provision-rootfs-access.py <--check|--apply> <rootfs-dir>\n"
        )
        return 2
    try:
        provision(argv[2], apply_changes=(argv[1] == "--apply"))
    except ProvisioningError as exc:
        sys.stderr.write(f"provision-rootfs-access: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
