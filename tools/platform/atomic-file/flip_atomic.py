"""Foreground Python binding to the same durable-file component as native apps.

An OSError means the target is unchanged. PublicationUnconfirmed means the new
bytes ARE visible, but final directory sync failed; never retry automatically.
"""
import ctypes
import errno
import os


class PublicationUnconfirmed(OSError):
    published = True


MAX_EXPLICIT_BYTES = 64 * 1024 * 1024

_native = None


def _library():
    global _native
    if _native is None:
        native = ctypes.CDLL(os.environ.get("FLIP_ATOMIC_LIBRARY", "/usr/local/lib/flip/libflip-atomic.so"), use_errno=True)
        native.flip_atomic_write_file.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
        native.flip_atomic_rewrite_file.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t]
        native.flip_atomic_write_file.restype = native.flip_atomic_rewrite_file.restype = ctypes.c_int
        _native = native
    return _native


def write_bytes(path, data, mode=0o600, *, preserve=False, owner=None, max_bytes=None):
    """Publish bytes; preserve=True requires an existing file and keeps uid/gid/mode.

    owner=(uid, gid) gives a new or replaced file that owner before it becomes
    visible (not with preserve, which keeps the existing owner).

    No timestamps, hard links or xattrs are retained. No fallback writer exists:
    a missing native component fails before touching the target.
    """
    name = os.fsencode(path)
    if b"\0" in name:
        raise ValueError("NUL in file path")
    if not isinstance(data, bytes):
        raise TypeError("data must be bytes")
    if owner is not None and (preserve or len(owner) != 2 or any(not isinstance(i, int) or not 0 <= i < 0xFFFFFFFF for i in owner)):
        raise ValueError("owner is a (uid, gid) pair for a written, not a preserved, file")
    if max_bytes is not None and (preserve or owner is not None or isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1 <= max_bytes <= MAX_EXPLICIT_BYTES):
        raise ValueError("explicit size limit is1..64MiB, for ordinary owned-by-caller writes only")
    native = _library()
    ctypes.set_errno(0)
    arguments = (name, ctypes.c_char_p(data), len(data))
    if max_bytes is not None:
        try:
            limited = native.flip_atomic_write_limited_file
        except AttributeError as error:
            raise OSError(errno.ENOSYS, "native writer lacks explicit-bound API", os.fspath(path)) from error
        limited.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_size_t]
        limited.restype = ctypes.c_int
        result = limited(*arguments, mode, max_bytes)
    elif preserve:
        result = native.flip_atomic_rewrite_file(*arguments)
    elif owner is not None:
        # Resolved here, not at load: an older library without it fails only this call.
        owned = native.flip_atomic_write_owned_file
        owned.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        owned.restype = ctypes.c_int
        result = owned(*arguments, mode, *owner)
    else:
        result = native.flip_atomic_write_file(*arguments, mode)
    if result:
        error = ctypes.get_errno()
        exception = PublicationUnconfirmed if result > 0 else OSError
        raise exception(error, os.strerror(error), os.fspath(path))
