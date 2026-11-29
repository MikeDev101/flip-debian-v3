"""Wait for the fake radio listener, including the interval between bind and listen."""
import socket
import time


def wait_for_listener(process, path, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        status = process.poll()
        if status is not None:
            raise RuntimeError(f"Radio fixture exited with status {status}")
        try:
            with socket.socket(socket.AF_UNIX) as probe:
                probe.settimeout(.2)
                probe.connect(str(path))
            return
        except (FileNotFoundError, ConnectionRefusedError, TimeoutError):
            time.sleep(.01)
    raise TimeoutError("Radio fixture did not begin listening")
