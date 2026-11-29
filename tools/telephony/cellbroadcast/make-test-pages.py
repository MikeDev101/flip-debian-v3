#!/usr/bin/python3 -B
"""Write SYNTHETIC alert pages into an isolated alert directory, in the format flip-rild stores them, so the
alert screen, tone, history and duplicate rule can be exercised without any broadcast.

    make-test-pages.py DIR [scenario ...]        scenarios: see --list (default: presidential)
    FLIP_ALERT_ROOT=DIR flip-alert-event DIR      then process them like real pages

Every text starts with "TEST". The real history directory is refused. Message codes are derived from the clock so
repeating a scenario is a new alert, except `duplicate` (same alert twice) and `update` (same alert, new update
number)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cb_pdu import fill7, fill16, gsm_page, pack7, serial_of  # noqa: E402

REAL = Path("/var/lib/flip/alerts")


_counter = [int(time.time() * 10)]


def _code():
    """10-bit message code: clock-seeded, then counted, so every generated alert is distinct."""
    _counter[0] += 1
    return _counter[0] & 0x3FF


def _single(msg_id, text, dcs=0x01, scope=1, code=None, update=0):
    return [gsm_page(serial_of(scope, _code() if code is None else code, update), msg_id, dcs, 1, 1, fill7(text))]


def _multipage(msg_id, parts):
    serial = serial_of(1, _code(), 0)
    return [gsm_page(serial, msg_id, 0x01, i, len(parts), fill7(part)) for i, part in enumerate(parts, 1)]


def _duplicate():
    code = _code()
    page = _single(4371, "TEST extreme alert sent twice: shown once.", code=code)
    return page + page


def _update():
    code = _code()
    return (_single(4373, "TEST severe alert, first version.", code=code, update=0) +
            _single(4373, "TEST severe alert, updated version: shown again.", code=code, update=1))


SCENARIOS = {
    "presidential": lambda: _single(4370, "TEST national alert. This is only a test of the alert screen."),
    "extreme": lambda: _single(4371, "TEST extreme alert. Take shelter now. This is only a test."),
    "severe": lambda: _single(4373, "TEST severe alert. Flash flood warning for this area. Test only."),
    "amber": lambda: _single(4379, "TEST AMBER alert. Blue sedan, plate TEST123. Test only."),
    "public-safety": lambda: _single(4396, "TEST public safety message. Boil water notice. Test only."),
    "monthly-test": lambda: _single(4380, "TEST required monthly test. No action is needed."),
    "long": lambda: _multipage(4371, ["TEST extreme alert in three pages. " + "First page text. " * 3,
                                      "Second page continues the same message. " * 2,
                                      "Third and last page. End of test."]),
    "spanish": lambda: _single(4383, "TEST alerta nacional. Esto es solo una prueba.", dcs=0x04),
    "hebrew": lambda: [gsm_page(serial_of(1, _code(), 0), 919, 0x11, 1, 1,
                                fill16(pack7("he")[:2], "TEST בדיקה בלבד"))],
    "etws-earthquake": lambda: [(lambda s: bytes([s >> 8, s & 0xFF, 0x11, 0x00, 0x01, 0x80]))(serial_of(1, _code(), 0))],
    "duplicate": _duplicate,
    "update": _update,
    "malformed": lambda: [b"\x01\x02\x03"],
}


def write(directory, pages):
    directory = Path(directory)
    if directory.resolve() == REAL:
        raise SystemExit("refusing to write synthetic pages into the real alert history")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    names = []
    for number, page in enumerate(pages):
        now = time.time()
        path = directory / f"{int(now)}-{int(now * 1000)}-t{len(list(directory.glob('*.cb'))):03d}{number}.cb"
        path.write_text(bytes(page).hex().upper() + "\n")
        path.chmod(0o600)
        names.append(path.name)
    return names


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        raise SystemExit(__doc__)
    if args[0] == "--list":
        print("\n".join(SCENARIOS))
        raise SystemExit(0)
    target, scenarios = args[0], args[1:] or ["presidential"]
    unknown = [s for s in scenarios if s not in SCENARIOS]
    if unknown:
        raise SystemExit("unknown scenario: " + ", ".join(unknown))
    for scenario in scenarios:
        for name in write(target, SCENARIOS[scenario]()):
            print(scenario, name)
