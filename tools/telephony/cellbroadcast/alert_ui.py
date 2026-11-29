"""One-shot keypad adapter for the separate emergency-alert history.

Readers and acknowledgements share the receiver's lock. Acknowledging changes
only read state; it never removes a broadcast or alters duplicate suppression.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import alerts
import cell_broadcast

TITLES = {
    'cmas_presidential_alerts': 'National alert',
    'cmas_alert_extreme': 'Extreme alert',
    'cmas_alerts_severe': 'Severe alert',
    'cmas_amber_alerts': 'AMBER alert',
    'public_safety_messages': 'Public safety',
    'required_monthly_test': 'Monthly test',
    'exercise_alert': 'Exercise alert',
    'operator_defined_alert': 'Operator test',
    'state_local_test_alert': 'Local test',
    'etws_alerts': 'Emergency alert',
    'etws_test_alerts': 'Test alert',
    'etws_earthquake': 'Earthquake warning',
    'etws_tsunami': 'Tsunami warning',
    'etws_other_disaster': 'Emergency alert',
}
PREFERENCES = {
    'alert_master': ('enable_alerts_master_toggle', True),
    'alert_extreme': ('enable_cmas_extreme_threat_alerts', True),
    'alert_severe': ('enable_cmas_severe_threat_alerts', True),
    'alert_amber': ('enable_cmas_amber_alerts', True),
    'alert_public': ('enable_public_safety_messages', True),
    'alert_state_test': ('enable_state_local_test_alerts', False),
    'alert_test': ('enable_test_alerts', False),
}


def preferences(directory='/etc/flip'):
    prefs = {}
    for filename, (key, default) in PREFERENCES.items():
        try:
            value = Path(directory, filename).read_text().strip()
            prefs[key] = bool(int(value))
        except (FileNotFoundError, ValueError):
            prefs[key] = default
    if not prefs['enable_cmas_extreme_threat_alerts']:
        prefs['enable_cmas_severe_threat_alerts'] = False
    return prefs


def identifier(row):
    fields = [row.get(k) for k in ('received', 'serial', 'msg_id', 'language', 'text')]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def should_present(config, message, prefs, language='en'):
    """Apply receiver policy too: firmware may still forward a disabled range.

    A WEA geo-fencing trigger is metadata, never user text. In the absence of a
    location fix the referenced warning itself remains eligible for display.
    """
    mid = message['msg_id']
    if mid == 4400:
        return False
    for array, entries in config.items():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if entry.get('rat', 'gsm') != 'gsm' or not entry['start'] <= mid <= entry['end']:
                continue
            if array == 'geo_fencing_trigger_messages_range_strings':
                return False
            always = entry.get('always_on') == 'true' or array == 'cmas_presidential_alerts_channels_range_strings'
            if not always and (not prefs.get('enable_alerts_master_toggle', True) or
                               not cell_broadcast.category_enabled(config, array, prefs)):
                return False
            if entry.get('filter_language') == 'true' and message.get('language') != language:
                return False
            return True
    # Unrecognised channels carry no product-defined emergency presentation.
    return False


@contextmanager
def locked(root):
    root.mkdir(mode=0o770, parents=True, exist_ok=True)
    fd = os.open(root / 'alerts.lock', os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o660)
    lock_owner = os.fstat(fd)
    if lock_owner.st_uid == os.geteuid() and lock_owner.st_mode & 0o777 != 0o660:
        os.fchmod(fd, 0o660)                                 # shared like the history (alerts._atomic)
    with os.fdopen(fd, 'r+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def history(root):
    try:
        lines = (root / 'alerts.jsonl').read_text().splitlines()
    except FileNotFoundError:
        return []
    rows = [json.loads(line) for line in lines if line.strip()]
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('text'), str) or not isinstance(row.get('received'), int):
            raise ValueError('Invalid alert history')
    return rows


def acknowledge(root, key):
    with locked(root):
        rows = history(root)
        found = key == 'all'
        changed = False
        for row in rows:
            if key == 'all' or identifier(row) == key:
                found = True
                if not row.get('read'):
                    row['read'] = True
                    changed = True
        if not found:
            raise ValueError('Alert unavailable')
        if changed:
            alerts._atomic(root / 'alerts.jsonl', ''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n' for row in rows))


def delete(root, key):
    """Remove one alert (KEY, its identifier) or every one ('all') from the history (stock FPWea: Delete, Delete
    all). Duplicate suppression has its own state (seen.json), so a deleted alert never sounds again for that."""
    with locked(root):
        rows = history(root)
        kept = [] if key == 'all' else [row for row in rows if identifier(row) != key]
        if key != 'all' and len(kept) == len(rows):
            raise ValueError('Alert unavailable')
        alerts._atomic(root / 'alerts.jsonl', ''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n' for row in kept))


def escaped(value):
    return str(value).replace('\\', '\\\\').replace('\t', '\\t').replace('\r', '\\r').replace('\n', '\\n').replace('\0', '\ufffd')


def emit(row, full=False):
    stamp = datetime.fromtimestamp(row['received']).astimezone()
    try:
        use24 = Path('/etc/flip/time_format').read_text().strip() == '24'
    except OSError:
        use24 = False
    # History rows need title/time only. Keep all 200 rows within the GUI's
    # bounded 64 KiB job buffer, even with non-ASCII warning text.
    text = row['text'] if full else ''
    # UMTS CB is bounded to 15 pages. Reject corrupt local records rather than
    # silently truncate a warning that the user must be able to read in full.
    if len(text.encode()) > 24000:
        raise ValueError('Alert too large')
    category = row.get('category', 'other')
    if row.get('etws') is not None:
        category = {0:'etws_earthquake', 1:'etws_tsunami', 2:'etws_other_disaster',
                    3:'etws_test_alerts', 4:'etws_other_disaster'}.get(row['etws'], 'etws_alerts')
    fields = (identifier(row), category, TITLES.get(category, 'Emergency alert'),
              stamp.strftime('%b %d, %H:%M' if use24 else '%b %d, %I:%M %p'), int(not row.get('read')), text)
    print('\t'.join(escaped(value) for value in fields))


def configure(directory='/etc/flip', runtime='/run/flip', activate=True):
    mcc, mnc = alerts._network(Path(directory) / 'carrier.json')
    config = cell_broadcast.for_network(cell_broadcast.load(), mcc, mnc)
    ranges = cell_broadcast.enabled_ranges(config, preferences(directory))
    if not ranges:
        raise ValueError('Alert channels unavailable')
    root = Path(runtime)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    alerts._atomic(root / 'cb-channels', ''.join(f'{start} {end}\n' for start, end in ranges))
    if activate:
        result = subprocess.run(['flip-modem', 'AT+FLIPCB'], capture_output=True, text=True, timeout=45)
        if result.returncode or not re.search(r'^OK\s*$', result.stdout, re.M):
            raise ValueError('Alert channels not applied')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=('snapshot-ui', 'list-ui', 'show-ui', 'read', 'read-all', 'apply', 'delete', 'delete-all'))
    parser.add_argument('id', nargs='?')
    args = parser.parse_args()
    root = Path(os.environ.get('FLIP_ALERT_ROOT', '/var/lib/flip/alerts'))
    try:
        if args.command == 'apply':
            configure()
        elif args.command in ('read', 'read-all', 'delete', 'delete-all'):
            if args.command in ('read', 'delete') and not re.fullmatch('[a-f0-9]{64}', args.id or ''):
                raise ValueError('Invalid identifier')
            (acknowledge if args.command.startswith('read') else delete)(root, args.id if args.command in ('read', 'delete') else 'all')
        else:
            with locked(root):
                rows = history(root)
            if args.command == 'snapshot-ui':
                pending = [row for row in rows if not row.get('read')]
                print(len(pending))
                if pending:
                    emit(pending[0], full=True)
            elif args.command == 'list-ui':
                for row in reversed(rows[-alerts.HISTORY_MAX:]):
                    emit(row)
            else:
                row = next((row for row in rows if identifier(row) == args.id), None)
                if row is None:
                    raise ValueError('Alert unavailable')
                emit(row, full=True)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'flip-alert: {error}\n')


if __name__ == '__main__':
    main()
