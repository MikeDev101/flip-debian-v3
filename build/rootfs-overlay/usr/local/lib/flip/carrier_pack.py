"""Bounded foreground operator-pack transaction; no radio command polling loop.

The caller supplies flip-carrier's canonical operator and SIM fingerprint. A
Pending result must release its restore lock; it must never wait for a backend
which needs that same lock. No subscriber identity is printed here.
"""
import contextlib
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

import flip_run


class Pending(RuntimeError):
    pass


# The backup of a unit whose CXP_SBP never existed (stock factory state): rollback deletes the file.
FACTORY_ABSENT = b'absent'


@dataclass
class Paths:
    pack: Path = Path('/etc/flip/carrier-pack.props')
    cxp: Path = Path('/mnt/vendor/nvdata/APCFG/APRDCL/CXP_SBP')
    cxp_owner: tuple = (1001, 1001)    # radio:radio, as the stock RIL creates it (mode 0644)
    backup: Path = Path('/etc/flip/CXP_SBP.orig')
    props: Path = Path('/run/android-props')
    state: Path = Path('/run/flip/carrier-pack.json')
    lock: Path = Path('/run/lock/flip-carrier-pack.lock')
    status: Path = Path('/run/flip-modem.sock.status')
    calls: Path = Path('/run/flip-modem.sock.calls')
    shutdown: Path = Path('/run/flip-radio-shutdown')
    selector: str = '/usr/local/sbin/flip-carrier-pack'
    client: str = '/usr/local/sbin/android-shim'
    data: str = '/usr/local/share/flip/carrier-pack'
    network: str = '/usr/local/sbin/flip-operator-network'


def _read(path, limit, *, absent=None):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if absent is not None:
            return absent
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RuntimeError('Carrier configuration is not a regular file')
        with os.fdopen(fd, 'rb', closefd=False) as source:
            data = source.read(limit + 1)
        if len(data) > limit:
            raise RuntimeError('Carrier configuration exceeds its bound')
        return data
    finally:
        os.close(fd)


def _properties(data):
    result = {}
    for line in data.decode('ascii').splitlines():
        if not line or line.startswith('#'):
            continue
        key, sep, value = line.partition('=')
        if not sep or not re.fullmatch(r'[A-Za-z0-9_.-]{1,255}', key) or len(value) > 91 or '\0' in value:
            raise RuntimeError('Invalid carrier property')
        result[key] = value
    return result


def _sbp(data):
    if not re.fullmatch(rb'[0-9]{1,4}', data):
        raise RuntimeError('Invalid carrier SBP')
    return int(data)


@contextlib.contextmanager
def _lock(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RuntimeError('Invalid carrier lock')
        until = time.monotonic() + 2
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= until:
                    raise RuntimeError('Carrier configuration is busy')
                time.sleep(.02)
        yield
    finally:
        os.close(fd)


def _runtime(data, wanted):
    # Other runtime properties can contain UTF-8 operator names. Only this
    # pack's ASCII values participate; unrelated properties are not a schema.
    keys = {k.encode(): k for k in wanted}
    result = {}
    for line in data.splitlines():
        key, sep, value = line.partition(b'=')
        if sep and key in keys:
            result[keys[key]] = value.decode('ascii')
    return result


class Coordinator:
    def __init__(self, paths=None, *, write=None, run=subprocess.run):
        self.p = paths or Paths()
        if write is None:
            from flip_atomic import write_bytes
            write = write_bytes
        self.write = write
        self.run = run

    def _owner(self):
        if flip_run.marker(self.p.shutdown):            # root's marker only (flip_run)
            raise RuntimeError('Radio shutdown is pending')
        parts = _read(self.p.status, 4096).split(maxsplit=1)
        text = parts[0] if parts else b''
        if not re.fullmatch(rb'[0-9]{1,10}', text) or int(text) <= 1:
            raise RuntimeError('Radio owner is unavailable')
        return int(text)

    def _idle(self, owner):
        if self._owner() != owner:
            raise RuntimeError('Radio owner changed')
        try:
            idle = _read(self.p.calls, 4096) == f'{owner}\n+FLIPCALL: idle\n'.encode()
        except FileNotFoundError:
            idle = False
        if not idle:
            raise Pending('Carrier setup deferred until calls are idle')

    def _save_state(self, state):
        self.write(self.p.state, (json.dumps(state, separators=(',', ':')) + '\n').encode())

    def _state(self):
        data = _read(self.p.state, 4096, absent=b'')
        state = json.loads(data) if data else {'attempts': []}
        rows = state.get('attempts') if isinstance(state, dict) else None
        if not isinstance(rows, list) or len(rows) > 3:
            raise RuntimeError('Invalid carrier reset state')
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get('id'), str) or not re.fullmatch(r'[a-f0-9]{64}', row['id']) or
                    not isinstance(row.get('owner'), int) or row['owner'] <= 1 or
                    row.get('outcome') not in ('requested', 'accepted', 'failed')):
                raise RuntimeError('Invalid carrier reset attempt')
        ids = [row['id'] for row in rows]
        if len(ids) != len(set(ids)):
            raise RuntimeError('Duplicate carrier reset state')
        for name in ('prepared', 'applied'):
            if name in state:
                row = state[name]
                if (not isinstance(row, dict) or not isinstance(row.get('id'), str) or not re.fullmatch(r'[a-f0-9]{64}', row['id']) or
                        not isinstance(row.get('owner'), int) or row['owner'] <= 1):
                    raise RuntimeError('Invalid carrier profile state')
        return state

    def prepare(self, config, at, *, expected_owner=None):
        operator, fingerprint = config['operator'], config['sim_fingerprint']
        if not re.fullmatch(r'[0-9]{5,6}', operator) or not re.fullmatch(r'[a-f0-9]{64}', fingerprint):
            raise RuntimeError('Invalid canonical SIM selection')
        with _lock(self.p.lock):
            owner = self._owner()
            if expected_owner is not None and owner != expected_owner:
                raise RuntimeError('Radio owner changed during SIM selection')
            self._idle(owner)
            # This env name belongs to the legacy pack selector, not the APN JSON.
            env = dict(os.environ, FLIP_CARRIER_DATA=self.p.data)
            selection = self.run([self.p.selector, 'select', operator], env=env,
                                 capture_output=True, timeout=3, check=True)
            if selection.stderr:
                raise RuntimeError('Operator pack data could not be read')
            selected = selection.stdout
            wanted = _properties(selected)
            if len(wanted) != 17 or any(not (key.startswith('persist.vendor.') or
                    key == 'ro.vendor.mtk_md_sbp_custom_value') for key in wanted):
                raise RuntimeError('Incomplete operator pack')
            sbp = _sbp(wanted['ro.vendor.mtk_md_sbp_custom_value'].encode())
            if wanted['persist.vendor.mtk_usp_md_sbp_code'] != str(sbp):
                raise RuntimeError('Inconsistent operator pack')
            # Do not persist the selector's SIM/operator comment, only public pack values.
            content = ''.join(f'{key}={value}\n' for key, value in sorted(wanted.items())).encode()
            identity = hashlib.sha256(fingerprint.encode() + b'\0' + content).hexdigest()
            state = self._state()
            previous = next((r for r in state['attempts'] if r['id'] == identity), None)
            if previous and previous['owner'] == owner:
                if previous['outcome'] == 'accepted':
                    raise Pending('Carrier modem reconfiguration is pending')
                raise RuntimeError('Carrier reset outcome requires investigation')
            reply = at('AT+ESBP?', timeout=5)
            match = re.search(r'(?m)^\+ESBP:[ \t]*([0-9]{1,4})(?:,[^\n]*)?[ \t]*$', reply.replace('\r', ''))
            if not match:
                raise RuntimeError('Live modem SBP could not be read')
            live = int(match[1])
            # No CXP_SBP is the stock factory state: ccci_mdinit then boots the modem on its
            # own default. It is created only when that default differs from the pack.
            try:
                cxp = _read(self.p.cxp, 4)
            except FileNotFoundError:
                cxp = None
            current_sbp = None if cxp is None else _sbp(cxp)
            override = current_sbp != sbp and (cxp is not None or live != sbp)
            current_props = _runtime(_read(self.p.props, 1024 * 1024), wanted)
            changed = {k: v for k, v in wanted.items() if current_props.get(k) != v}
            prepared = state.get('prepared')
            needs_reset = live != sbp or bool(changed) or prepared == {'id': identity, 'owner': owner}
            if needs_reset and (previous or len(state['attempts']) >= 3):
                raise RuntimeError('Carrier modem reset limit reached')
            self._idle(owner)
            if needs_reset and prepared != {'id': identity, 'owner': owner}:
                state['prepared'] = {'id': identity, 'owner': owner}
                self._save_state(state)  # A crash after the last property still needs a fresh backend.
            if _properties(_read(self.p.pack, 16384, absent=b'')) != wanted:
                self.write(self.p.pack, content)
            if override:
                # Preserve the factory backup once; a damaged existing backup is an error.
                backup = _read(self.p.backup, len(FACTORY_ABSENT), absent=b'')
                if not backup:
                    if self.p.backup.exists():
                        raise RuntimeError('Invalid factory SBP backup')
                    self.write(self.p.backup, FACTORY_ABSENT if cxp is None else cxp)
                elif backup != FACTORY_ABSENT:
                    _sbp(backup)
                value = f'{sbp:02d}'.encode()
                if cxp is None:
                    self.write(self.p.cxp, value, 0o644, owner=self.p.cxp_owner)
                else:
                    self.write(self.p.cxp, value, preserve=True)
            for key, value in changed.items():
                self._idle(owner)
                result = self.run([self.p.client, '--property', key], input=(value + '\n').encode(),
                                  capture_output=True, timeout=3)
                if result.returncode:
                    raise RuntimeError('Carrier property publication failed')
            # Every acknowledgement and the complete runtime value set must agree.
            actual = _runtime(_read(self.p.props, 1024 * 1024), wanted)
            if any(actual.get(k) != v for k, v in wanted.items()):
                raise RuntimeError('Carrier property verification failed')
            self._idle(owner)
            # Apply before a modem reset or APN setup, after the pack is verified.
            # The optional IPv6 tuning must not strand voice or SMS on failure.
            try:
                self.run([self.p.network, actual['persist.vendor.operator.optr']],
                         capture_output=True, timeout=3, check=True)
            except (OSError, subprocess.SubprocessError):
                print('Carrier IPv6 policy unavailable', file=sys.stderr)
            self._idle(owner)
            if needs_reset:
                row = {'id': identity, 'owner': owner, 'outcome': 'requested'}
                state['attempts'].append(row)
                self._save_state(state)  # Before the request: ambiguous exits cannot reset twice.
                result = self.run([self.p.client, '--service', 'reconfigure', 'vendor.ril-daemon-mtk'],
                                  capture_output=True, timeout=3)
                if result.returncode == 3:
                    state['attempts'].remove(row)
                    self._save_state(state)
                    self._idle(owner)
                    raise RuntimeError('Native carrier reset is unavailable')
                row['outcome'] = 'failed' if result.returncode else 'accepted'
                self._save_state(state)
                if result.returncode:
                    raise RuntimeError('Carrier modem reconfiguration was refused')
                raise Pending('Carrier modem reconfiguration is pending')
            applied = {'id': identity, 'owner': owner, 'sbp': sbp}
            if state.get('applied') != applied or 'prepared' in state:
                state.pop('prepared', None)
                state['applied'] = applied
                self._save_state(state)
            return sbp
