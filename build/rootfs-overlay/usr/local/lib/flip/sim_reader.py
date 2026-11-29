"""The SIM's files and the radio adapter's socket, for the tools that read them (the voicemail number, the phone's
own number). Reads go through the adapter's AT+FLIPSIMREAD, which names its session: a SIM changed between two
reads is refused, never mixed."""
import json
from pathlib import Path
import re
import socket
import time


class SimReader:
    def __init__(self, query, pid):
        self.query = query
        self.pid = pid
        self.session = None
        self.application = None

    def read(self, file, request):
        lines = self.query(f'AT+FLIPSIMREAD={file},{request}').splitlines()
        if len(lines) != 2 or lines[-1] != 'OK':
            raise RuntimeError('SIM file read unavailable')
        reply = json.loads(lines[0])
        session = reply['session']
        application = reply['application']
        if (not re.fullmatch(r'[1-9][0-9]*-[0-9]+', session) or int(session.split('-')[0]) != self.pid or
                type(application) is not int or application not in (1, 2)):
            raise RuntimeError('SIM session unavailable')
        if self.session is not None and (session, application) != (self.session, self.application):
            raise RuntimeError('SIM changed')
        self.session, self.application = session, application
        codes = reply['sw1'], reply['sw2']
        if codes in ((0x94, 0x04), (0x6a, 0x82)):
            return None
        if codes != (0x90, 0) and codes[0] not in (0x91, 0x9e, 0x9f):
            raise RuntimeError('SIM file read refused')
        return bytes.fromhex(reply['data'])

    def file(self, file, index=None):
        meta = self.read(file, 'meta')
        if meta is None:
            return None
        if len(meta) < 15 or meta[6] != 4 or meta[13] != int(index is not None):
            raise RuntimeError('Unsupported SIM file metadata')
        size = int.from_bytes(meta[2:4], 'big')
        if index is None:
            length = size
            request = f'data,{length}'
        else:
            length = meta[14]
            if length == 0 or size % length or not 1 <= index <= size // length:
                return None
            request = f'record,{index},{length}'
        if not 1 <= length <= 255:
            raise RuntimeError('SIM file length unavailable')
        payload = self.read(file, request)
        if payload is not None and len(payload) != length:
            raise RuntimeError('Incomplete SIM file')
        return payload


def radio_query(path, deadline, command):
    def remaining():
        wait = deadline - time.monotonic()
        if wait <= 0:
            raise TimeoutError('Radio query timed out')
        return min(3, wait)

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(remaining())
        connection.connect(path)
        connection.sendall((command + '\n').encode('ascii'))
        connection.shutdown(socket.SHUT_WR)
        response = bytearray()
        while len(response) < 4096:
            connection.settimeout(remaining())
            chunk = connection.recv(1024)
            if not chunk:
                return response.decode('ascii')
            response.extend(chunk)
    raise RuntimeError('Oversize radio response')


def radio_status(path, need_service=True):
    """(the adapter's pid, the registration state) with a ready SIM; NEED_SERVICE: registered too (home or roaming)."""
    values = Path(path).read_text().split()
    pid, sim, registration = map(int, values[:3])
    if pid <= 1 or sim != 1 or (need_service and registration not in (1, 5)):
        raise RuntimeError('SIM or service unavailable')
    return pid, registration
