#!/usr/bin/env python3
"""Read-only acceptance checker for 3.5mm headset routing, mic, hook key, and SAR.

Verifies kernel ACCDET sysfs/evdev state, flip-audiod route/jack/pause state,
call-route SAR earpiece publication, ALSA PCM substream activity, and MT6357
codec mixer switches without mutating device state or printing phone numbers.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import struct
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

EV_SYN = 0x00
EV_KEY = 0x01
EV_SW = 0x05

SW_HEADPHONE_INSERT = 0x02
SW_MICROPHONE_INSERT = 0x04
SW_LINEOUT_INSERT = 0x06
SW_MAX = 0x0F

KEY_VOLUMEDOWN = 114
KEY_VOLUMEUP = 115
KEY_PLAYPAUSE = 164
KEY_MEDIA = 226
HOOK_HOLD_MS = 750

EXPECT_MODES = (
    "auto",
    "unplugged",
    "headset-4pole",
    "headphone-3pole",
    "call-headset",
    "call-headphone",
    "call-earpiece",
    "call-speaker",
    "media-headset",
    "media-paused",
    "record-headset",
    "record-phonemic",
)

MIXER_CONTROLS = (
    "Audio_Amp_L_Switch",
    "Audio_Amp_R_Switch",
    "Voice_Amp_Switch",
    "Speaker_Amp_Switch",
    "Ext_Speaker_Amp_Switch",
    "Headset_Speaker_Amp_Switch",
    "Headset_PGAL_GAIN",
    "Headset_PGAR_GAIN",
    "Audio_MicSource1_Setting",
    "Audio_ADC_1_Switch",
    "Audio_Preamp1_Switch",
    "Audio_Preamp2_Switch",
)


@dataclass
class Report:
    passed: int = 0
    failed: int = 0
    todo: int = 0
    lines: list[str] = field(default_factory=list)

    def ok(self, msg: str) -> None:
        self.passed += 1
        self.lines.append(f"PASS: {msg}")

    def fail(self, msg: str) -> None:
        self.failed += 1
        self.lines.append(f"FAIL: {msg}")

    def info(self, msg: str) -> None:
        self.lines.append(f"INFO: {msg}")

    def mark_todo(self, msg: str, require_live: bool = False) -> None:
        if require_live:
            self.fail(f"{msg} (required in --require-live mode)")
        else:
            self.todo += 1
            self.lines.append(f"TODO: {msg}")


@dataclass
class EvdevSummary:
    record_size: int
    count: int
    sw_headphone: int
    sw_microphone: int
    sw_lineout: int
    derived_kind: int  # 0 unplugged, 1 3-pole headphone, 2 4-pole headset
    short_hooks: int
    long_hooks: int
    cancelled_hooks_on_unplug: int
    vol_up: int
    vol_down: int
    stuck_keys: list[int]
    transitions: list[str]


def parse_evdev_bytes(raw: bytes) -> EvdevSummary:
    if not raw:
        raise ValueError("empty evdev dump")
    # Detect 16-byte (32-bit timeval on ARMv7) vs 24-byte (64-bit timeval on x86_64)
    candidates: list[tuple[int, str]] = []
    if len(raw) % 16 == 0:
        candidates.append((16, "<IIHHi"))
    if len(raw) % 24 == 0:
        candidates.append((24, "<QQHHi"))
    if not candidates:
        raise ValueError(f"evdev byte length {len(raw)} is not a multiple of 16 or 24")

    chosen_size, chosen_fmt = candidates[0]
    if len(candidates) == 2:
        # Score valid event types (EV_SYN=0, EV_KEY=1, EV_SW=5) and value bounds
        def score(size: int, fmt: str) -> int:
            good = 0
            for off in range(0, len(raw), size):
                _, usec, etype, code, val = struct.unpack_from(fmt, raw, off)
                if usec < 1_000_000 and etype in (EV_SYN, EV_KEY, EV_SW) and -1 <= val <= 2 and code < 1024:
                    good += 1
            return good

        s16 = score(16, "<IIHHi")
        s24 = score(24, "<QQHHi")
        if s24 > s16:
            chosen_size, chosen_fmt = 24, "<QQHHi"

    sw_hp = 0
    sw_mic = 0
    sw_lo = 0
    pending_sw_hp = 0
    pending_sw_mic = 0
    pending_sw_lo = 0
    sw_dirty = False

    hook_down_ms: int | None = None
    hook_code: int | None = None
    hook_cancelled_unplug = False
    short_hooks = 0
    long_hooks = 0
    cancelled_hooks = 0
    vol_up = 0
    vol_down = 0
    held_keys: dict[int, int] = {}
    transitions: list[str] = []

    count = len(raw) // chosen_size
    for idx in range(count):
        sec, usec, etype, code, val = struct.unpack_from(chosen_fmt, raw, idx * chosen_size)
        if usec >= 1_000_000:
            raise ValueError(f"event {idx}: invalid tv_usec={usec}")
        t_ms = int(sec) * 1000 + int(usec) // 1000
        if etype == EV_SW:
            if val not in (0, 1):
                raise ValueError(f"event {idx}: invalid EV_SW value={val}")
            if code == SW_HEADPHONE_INSERT:
                pending_sw_hp = val
                sw_dirty = True
            elif code == SW_MICROPHONE_INSERT:
                pending_sw_mic = val
                sw_dirty = True
            elif code == SW_LINEOUT_INSERT:
                pending_sw_lo = val
                sw_dirty = True
        elif etype == EV_KEY:
            if val not in (0, 1, 2):
                raise ValueError(f"event {idx}: invalid EV_KEY value={val}")
            if val == 1:
                held_keys[code] = t_ms
                if code in (KEY_PLAYPAUSE, KEY_MEDIA) and hook_down_ms is None:
                    hook_down_ms = t_ms
                    hook_code = code
                    hook_cancelled_unplug = False
                elif code == KEY_VOLUMEUP:
                    vol_up += 1
                elif code == KEY_VOLUMEDOWN:
                    vol_down += 1
            elif val == 0:
                held_keys.pop(code, None)
                if code == hook_code and hook_down_ms is not None:
                    if hook_cancelled_unplug:
                        cancelled_hooks += 1
                        transitions.append(f"t={t_ms}ms:hook-release-ignored-after-unplug")
                    elif t_ms - hook_down_ms >= HOOK_HOLD_MS:
                        long_hooks += 1
                        transitions.append(f"t={t_ms}ms:hook-long({code})")
                    else:
                        short_hooks += 1
                        transitions.append(f"t={t_ms}ms:hook-short({code})")
                    hook_down_ms = None
                    hook_code = None
                    hook_cancelled_unplug = False
        elif etype == EV_SYN and code == 0 and sw_dirty:
            sw_hp, sw_mic, sw_lo = pending_sw_hp, pending_sw_mic, pending_sw_lo
            sw_dirty = False
            kind = 2 if sw_mic else (1 if sw_hp else 0)
            name = "headset-4pole" if kind == 2 else ("headphone-3pole" if kind == 1 else "unplugged")
            transitions.append(f"t={t_ms}ms:jack->{name}(hp={sw_hp},mic={sw_mic})")
            if kind == 0 and hook_down_ms is not None:
                hook_cancelled_unplug = True

    if sw_dirty:
        sw_hp, sw_mic, sw_lo = pending_sw_hp, pending_sw_mic, pending_sw_lo
        kind = 2 if sw_mic else (1 if sw_hp else 0)
        if kind == 0 and hook_down_ms is not None:
            hook_cancelled_unplug = True

    derived_kind = 2 if sw_mic else (1 if sw_hp else 0)
    return EvdevSummary(
        record_size=chosen_size,
        count=count,
        sw_headphone=sw_hp,
        sw_microphone=sw_mic,
        sw_lineout=sw_lo,
        derived_kind=derived_kind,
        short_hooks=short_hooks,
        long_hooks=long_hooks,
        cancelled_hooks_on_unplug=cancelled_hooks,
        vol_up=vol_up,
        vol_down=vol_down,
        stuck_keys=sorted(held_keys.keys()),
        transitions=transitions,
    )


def _eviocgsw(length: int) -> int:
    # _IOC(_IOC_READ=2, 'E'=0x45, 0x1b, length)
    return (2 << 30) | (ord("E") << 8) | 0x1B | (length << 16)


def read_live_evdev_switches(dev_path: Path) -> tuple[int, int] | None:
    try:
        fd = os.open(str(dev_path), os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        buf = bytearray(8)
        fcntl.ioctl(fd, _eviocgsw(len(buf)), buf, True)
        mask = int.from_bytes(buf, sys.byteorder)
        hp = 1 if (mask & (1 << SW_HEADPHONE_INSERT)) else 0
        mic = 1 if (mask & (1 << SW_MICROPHONE_INSERT)) else 0
        return hp, mic
    except OSError:
        return None
    finally:
        os.close(fd)


def parse_accdet_input_device(proc_devices: Path) -> tuple[str | None, int | None, set[int]]:
    """Return (event_name, sw_bitmask, key_codes_advertised) for ACCDET, or (None, None, set())."""
    if not proc_devices.is_file():
        return None, None, set()
    blocks = proc_devices.read_text(errors="replace").split("\n\n")
    for block in blocks:
        if 'Name="ACCDET"' not in block:
            continue
        ev_name = None
        sw_mask = None
        keys: set[int] = set()
        for line in block.splitlines():
            if line.startswith("H: Handlers="):
                m = re.search(r"\b(event\d+)\b", line)
                if m:
                    ev_name = m.group(1)
            elif line.startswith("B: SW="):
                words = [int(w, 16) for w in line.split("=", 1)[1].strip().split()]
                if words:
                    sw_mask = words[-1]
            elif line.startswith("B: KEY="):
                words = [int(w, 16) for w in line.split("=", 1)[1].strip().split()]
                bits_per_word = 64 if any(len(w) > 8 for w in line.split("=", 1)[1].strip().split()) else 32
                for word_idx, val in enumerate(reversed(words)):
                    base = word_idx * bits_per_word
                    for bit in range(bits_per_word):
                        if val & (1 << bit):
                            keys.add(base + bit)
        return ev_name, sw_mask, keys
    return None, None, set()


def read_audio_status(root: Path, status_file: Path | None) -> dict[str, int] | None:
    raw = None
    if status_file is not None:
        if not status_file.is_file():
            return None
        raw = status_file.read_text(errors="replace")
    else:
        fixture = root / "run/flip-audio.status"
        if fixture.is_file():
            raw = fixture.read_text(errors="replace")
        elif str(root) == "/":
            bin_path = Path("/usr/local/sbin/flip-audio-native")
            sock_path = Path("/run/flip-audio.sock")
            if bin_path.is_file() and sock_path.exists():
                try:
                    proc = subprocess.run(
                        [str(bin_path), "status"],
                        text=True,
                        capture_output=True,
                        timeout=5,
                        check=False,
                    )
                    if proc.returncode == 0:
                        raw = proc.stdout
                except (OSError, subprocess.SubprocessError):
                    return None
    if not raw:
        return None
    fields: dict[str, int] = {}
    for line in raw.splitlines():
        for match in re.finditer(r"\b([a-z_]+)=(-?\d+)\b", line):
            fields[match.group(1)] = int(match.group(2))
    if "call" not in fields or "output" not in fields:
        return None
    return fields


def read_call_states(root: Path) -> list[int] | None:
    """Read +FLIPCALL states without ever exposing or storing phone numbers."""
    calls_path = root / "run/flip-modem.sock.calls"
    if not calls_path.is_file():
        return None
    lines = calls_path.read_text(errors="replace").splitlines()
    if not lines:
        return []
    try:
        pid = int(lines[0].strip())
    except ValueError:
        return None
    comm_path = root / f"proc/{pid}/comm"
    if comm_path.is_file() and comm_path.read_text(errors="replace").strip() != "flip-rild":
        return []
    states: list[int] = []
    for line in lines[1:]:
        match = re.match(r"\+FLIPCALL:\s*([0-5]),", line)
        if match:
            states.append(int(match.group(1)))
    return states


def parse_mixer_value(text: str) -> str | None:
    # Matches amixer cget output:
    #   ; Item #0 'Off' / : values=0  OR  : values=1
    items: dict[int, str] = {}
    for match in re.finditer(r"Item #(\d+)\s+'([^']+)'", text):
        items[int(match.group(1))] = match.group(2)
    val_match = re.search(r":\s*values=([^\s,\n]+)", text)
    if not val_match:
        return None
    token = val_match.group(1).strip()
    if token.isdigit() and int(token) in items:
        return items[int(token)]
    if token.lower() in ("on", "true"):
        return "On"
    if token.lower() in ("off", "false"):
        return "Off"
    return token


def read_mixer_controls(root: Path, mixer_file: Path | None) -> dict[str, str] | None:
    source = mixer_file if mixer_file is not None else (root / "run/flip-mixer.dump")
    if source.is_file():
        controls: dict[str, str] = {}
        raw = source.read_text(errors="replace")
        # Support either simple key=value lines or concatenated amixer cget blocks
        if "numid=" in raw or ": values=" in raw:
            blocks = re.split(r"(?=numid=\d+)", raw)
            for block in blocks:
                name_m = re.search(r"name='([^']+)'", block)
                val = parse_mixer_value(block)
                if name_m and val is not None:
                    controls[name_m.group(1)] = val
        else:
            for line in raw.splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                controls[k.strip()] = v.strip()
        return controls

    if str(root) != "/":
        return None
    controls = {}
    for name in MIXER_CONTROLS:
        try:
            proc = subprocess.run(
                ["amixer", "-c", "0", "cget", f"name={name}"],
                text=True,
                capture_output=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            continue
        parsed = parse_mixer_value(proc.stdout)
        if parsed is not None:
            controls[name] = parsed
    return controls or None


def read_pcm_running(root: Path) -> dict[str, str] | None:
    card = root / "proc/asound/card0"
    if not card.is_dir():
        return None
    states: dict[str, str] = {}
    for status_path in sorted(card.glob("pcm*/sub0/status")):
        pcm_name = status_path.parts[-3]
        content = status_path.read_text(errors="replace").strip()
        first = content.splitlines()[0].strip() if content else "closed"
        if first.startswith("state:"):
            first = first.split(":", 1)[1].strip()
        states[pcm_name] = first
    return states


def run_checks(args: argparse.Namespace) -> Report:
    rep = Report()
    root = Path(args.root).resolve()
    expect = args.expect
    require_live = args.require_live

    # 1. ACCDET input device capabilities
    proc_input = root / "proc/bus/input/devices"
    ev_handler, sw_cap, key_cap = parse_accdet_input_device(proc_input)
    if ev_handler is None:
        rep.mark_todo(f"{proc_input}: ACCDET input device not present", require_live)
    else:
        need_sw = (1 << SW_HEADPHONE_INSERT) | (1 << SW_MICROPHONE_INSERT)
        if sw_cap is not None and (sw_cap & need_sw) == need_sw:
            rep.ok(f"ACCDET ({ev_handler}) advertises EV_SW bits 0x{sw_cap:x} (headphone+mic)")
        else:
            rep.fail(f"ACCDET ({ev_handler}) missing EV_SW headphone/mic bits (got {sw_cap})")
        need_keys = {KEY_PLAYPAUSE, KEY_VOLUMEDOWN, KEY_VOLUMEUP}
        if need_keys.issubset(key_cap):
            rep.ok(f"ACCDET ({ev_handler}) advertises KEY_PLAYPAUSE(164), KEY_VOLUMEDOWN(114), KEY_VOLUMEUP(115)")
        else:
            rep.fail(f"ACCDET ({ev_handler}) missing key capabilities: needed {sorted(need_keys)}, got {sorted(key_cap & need_keys)}")

    # 2. Kernel Accdet_Driver/state sysfs
    accdet_sysfs = root / "sys/bus/platform/drivers/Accdet_Driver/state"
    accdet_cable: int | None = None
    if not accdet_sysfs.is_file():
        rep.mark_todo(f"{accdet_sysfs}: sysfs node not present", require_live)
    else:
        raw_state = accdet_sysfs.read_text(errors="replace").strip()
        if raw_state in ("0", "1", "2", "4"):
            accdet_cable = int(raw_state)
            cable_label = {0: "NO_DEVICE", 1: "HEADSET_MIC(4-pole)", 2: "HEADSET_NO_MIC(3-pole)", 4: "LINE_OUT"}[accdet_cable]
            rep.ok(f"Accdet_Driver/state = {accdet_cable} ({cable_label})")
        else:
            rep.fail(f"Accdet_Driver/state invalid value: {raw_state!r}")

    # Verify accdet_call_state absence does not break anything (informative check)
    call_state_sysfs = root / "sys/devices/platform/Accdet_Driver/driver/accdet_call_state"
    if not call_state_sysfs.exists():
        rep.info("accdet_call_state absent as expected on MT6357 stock kernel")

    # 3. Synthetic evdev dump or live EVIOCGSW
    ev_summary: EvdevSummary | None = None
    live_sw: tuple[int, int] | None = None
    if args.evdev_dump:
        dump_path = Path(args.evdev_dump)
        if not dump_path.is_file():
            rep.fail(f"evdev dump file missing: {dump_path}")
        else:
            try:
                ev_summary = parse_evdev_bytes(dump_path.read_bytes())
            except ValueError as exc:
                rep.fail(f"evdev dump invalid: {exc}")
            else:
                rep.ok(
                    f"evdev dump parsed ({ev_summary.count} events, {ev_summary.record_size}B records, "
                    f"hp={ev_summary.sw_headphone}, mic={ev_summary.sw_microphone}, "
                    f"short_hook={ev_summary.short_hooks}, long_hook={ev_summary.long_hooks})"
                )
                if ev_summary.stuck_keys:
                    rep.fail(f"evdev dump ended with unreleased key(s): {ev_summary.stuck_keys}")
                else:
                    rep.ok("evdev dump has no stuck keys after plug/unplug transitions")
    elif ev_handler is not None:
        dev_node = root / "dev/input" / ev_handler
        live_sw = read_live_evdev_switches(dev_node)
        if live_sw is None:
            rep.mark_todo(f"{dev_node}: EVIOCGSW unreadable without input-group privileges", False)
        else:
            rep.ok(f"{dev_node} EVIOCGSW: SW_HEADPHONE_INSERT={live_sw[0]} SW_MICROPHONE_INSERT={live_sw[1]}")

    sw_kind: int | None = None
    if ev_summary is not None:
        sw_kind = ev_summary.derived_kind
    elif live_sw is not None:
        sw_kind = 2 if live_sw[1] else (1 if live_sw[0] else 0)

    if accdet_cable is not None and sw_kind is not None:
        expected_cable = {0: 0, 1: 2, 2: 1}[sw_kind]
        if accdet_cable == expected_cable:
            rep.ok(f"Accdet_Driver/state ({accdet_cable}) matches EV_SW derived state (kind={sw_kind})")
        else:
            rep.fail(f"Accdet_Driver/state ({accdet_cable}) disagrees with EV_SW state (kind={sw_kind}, expected cable={expected_cable})")

    # 4. Audio service status
    audio = read_audio_status(root, Path(args.audio_status) if args.audio_status else None)
    if audio is None:
        rep.mark_todo("flip-audio-native status unavailable (daemon not yet started)", require_live)
    else:
        call_dev = audio.get("call", 0)
        out_dev = audio.get("output", 0)
        jack_dev = audio.get("jack", -1)
        paused = audio.get("paused", 0)
        rec = audio.get("recording", 0)
        rep.info(f"audio status: call={call_dev} output={out_dev} jack={jack_dev} paused={paused} recording={rec}")

        if accdet_cable in (0, 1, 2) and jack_dev >= 0:
            want_jack = {0: 0, 1: 4, 2: 8}[accdet_cable]
            if jack_dev == want_jack:
                rep.ok(f"audio jack={jack_dev} matches Accdet_Driver/state={accdet_cable}")
            else:
                rep.fail(f"audio jack={jack_dev} disagrees with Accdet_Driver/state={accdet_cable} (expected {want_jack})")
            if accdet_cable in (1, 2):
                if out_dev == want_jack:
                    rep.ok(f"audio media output={out_dev} routed to plugged jack")
                else:
                    rep.fail(f"audio media output={out_dev} while jack={want_jack} is plugged in")
            elif out_dev in (4, 8):
                rep.fail(f"audio media output={out_dev} still points at headphone jack while unplugged")
            else:
                rep.ok(f"audio media output={out_dev} is not on headphone jack when unplugged")

    # 5. Call state + SAR earpiece invariant
    call_states = read_call_states(root)
    earpiece_file = root / "run/flip-device/earpiece"
    earpiece_val: int | None = None
    if earpiece_file.is_file():
        txt = earpiece_file.read_text(errors="replace").strip()
        if txt in ("0", "1"):
            earpiece_val = int(txt)
        else:
            rep.fail(f"{earpiece_file} invalid value: {txt!r}")

    in_speech_call = bool(call_states and any(s < 4 for s in call_states))
    if call_states is not None and audio is not None:
        call_dev = audio.get("call", 0)
        if in_speech_call:
            if call_dev in (1, 2, 4, 8):
                rep.ok(f"active speech call routed on device {call_dev}")
            else:
                rep.fail(f"active speech call in modem snapshot but audio call={call_dev}")
        elif not call_states and call_dev != 0:
            rep.fail(f"no call in modem snapshot but audio call={call_dev} still open")

    if audio is not None:
        call_dev = audio.get("call", 0)
        if earpiece_val is not None:
            want_earpiece = 1 if call_dev == 1 else 0
            if earpiece_val == want_earpiece:
                rep.ok(f"SAR earpiece state ({earpiece_val}) matches call={call_dev}")
            else:
                rep.fail(f"SAR earpiece state ({earpiece_val}) wrong for call={call_dev} (expected {want_earpiece})")
        elif call_dev != 0:
            rep.fail(f"call={call_dev} active but {earpiece_file} was not published")

    if args.sar_state:
        sar_path = Path(args.sar_state)
        if not sar_path.is_file():
            rep.fail(f"SAR state file missing: {sar_path}")
        else:
            try:
                sar = json.loads(sar_path.read_text(errors="replace"))
            except json.JSONDecodeError as exc:
                rep.fail(f"SAR state JSON invalid: {exc}")
            else:
                ep_call = bool(sar.get("earpiece_call", False))
                rf_idx = sar.get("rf_index")
                if audio is not None:
                    want_ep = audio.get("call", 0) == 1
                    if ep_call == want_ep:
                        rep.ok(f"SAR JSON earpiece_call={ep_call} matches audio call={audio.get('call', 0)}")
                    else:
                        rep.fail(f"SAR JSON earpiece_call={ep_call} mismatches audio call={audio.get('call', 0)}")
                    if audio.get("call", 0) in (4, 8) and not sar.get("wifi_tethering") and not sar.get("usb_tethering"):
                        if rf_idx in (0, -1, None):
                            rep.ok(f"SAR head backoff cleared on wired headset call (rf_index={rf_idx})")
                        else:
                            rep.fail(f"SAR head backoff still active on wired headset call (rf_index={rf_idx})")

    # 6. PCM substreams + MT6357 mixer verification
    pcm_states = read_pcm_running(root)
    mixer = read_mixer_controls(root, Path(args.mixer_dump) if args.mixer_dump else None)

    if pcm_states is None and mixer is None:
        rep.mark_todo("ALSA /proc/asound and MT6357 mixer controls unavailable", require_live)

    def check_speaker_off(context: str) -> None:
        if mixer is None:
            return
        bad = [
            f"{k}={mixer.get(k)}"
            for k in ("Speaker_Amp_Switch", "Ext_Speaker_Amp_Switch", "Headset_Speaker_Amp_Switch")
            if mixer.get(k) not in (None, "Off", "0")
        ]
        if bad:
            rep.fail(f"{context}: loudspeaker amp active ({', '.join(bad)})")
        else:
            rep.ok(f"{context}: Speaker_Amp_Switch, Ext_Speaker_Amp_Switch, Headset_Speaker_Amp_Switch all Off")

    def check_headphone_amps_on(context: str) -> None:
        if mixer is None:
            return
        l_sw = mixer.get("Audio_Amp_L_Switch")
        r_sw = mixer.get("Audio_Amp_R_Switch")
        v_sw = mixer.get("Voice_Amp_Switch")
        pga_l = mixer.get("Headset_PGAL_GAIN")
        if l_sw == "On" and r_sw == "On":
            rep.ok(f"{context}: Audio_Amp_L_Switch=On and Audio_Amp_R_Switch=On")
        else:
            rep.fail(f"{context}: headphone amp switches not On (L={l_sw}, R={r_sw})")
        if v_sw in (None, "Off", "0"):
            rep.ok(f"{context}: Voice_Amp_Switch=Off")
        else:
            rep.fail(f"{context}: Voice_Amp_Switch={v_sw} while routed to headset")
        if pga_l in ("31", "-40Db"):
            rep.fail(f"{context}: Headset_PGAL_GAIN is muted ({pga_l})")

    def check_headset_mic_only(context: str) -> None:
        if mixer is None:
            return
        src = mixer.get("Audio_MicSource1_Setting")
        adc = mixer.get("Audio_ADC_1_Switch")
        p1 = mixer.get("Audio_Preamp1_Switch")
        if src == "ADC2" and adc == "On" and p1 == "IN_ADC2":
            rep.ok(f"{context}: headset-only mic active (Audio_MicSource1_Setting=ADC2, Preamp1=IN_ADC2)")
        else:
            rep.fail(f"{context}: expected headset mic (ADC2/On/IN_ADC2), got MicSource1={src}, ADC1={adc}, Preamp1={p1}")

    def check_phone_mic_only(context: str) -> None:
        if mixer is None:
            return
        src = mixer.get("Audio_MicSource1_Setting")
        adc = mixer.get("Audio_ADC_1_Switch")
        p1 = mixer.get("Audio_Preamp1_Switch")
        if src == "ADC1" and adc == "On" and p1 in ("IN_ADC1", "IN_ADC3"):
            rep.ok(f"{context}: handset mic active (Audio_MicSource1_Setting=ADC1, Preamp1={p1})")
        else:
            rep.fail(f"{context}: expected handset mic (ADC1/On/IN_ADC1|IN_ADC3), got MicSource1={src}, ADC1={adc}, Preamp1={p1}")

    # Automatic cross-checks when audio + mixer are present
    if audio is not None and mixer is not None:
        call_dev = audio.get("call", 0)
        if call_dev == 4:
            check_speaker_off("active 4-pole headset call")
            check_headphone_amps_on("active 4-pole headset call")
            check_headset_mic_only("active 4-pole headset call")
        elif call_dev == 8:
            check_speaker_off("active 3-pole headphone call")
            check_headphone_amps_on("active 3-pole headphone call")
            check_phone_mic_only("active 3-pole headphone call")
        elif call_dev == 1:
            check_speaker_off("active earpiece call")

    # 7. Explicit --expect scenario assertions
    if expect != "auto":
        if expect == "unplugged":
            if accdet_cable != 0:
                rep.fail(f"expected unplugged (Accdet_Driver/state=0), got {accdet_cable}")
            if audio is not None and audio.get("jack", 0) != 0:
                rep.fail(f"expected audio jack=0, got {audio.get('jack')}")
        elif expect == "headset-4pole":
            if accdet_cable != 1:
                rep.fail(f"expected 4-pole headset (Accdet_Driver/state=1), got {accdet_cable}")
            if audio is not None and (audio.get("jack") != 4 or audio.get("output") != 4):
                rep.fail(f"expected audio jack=4 output=4, got {audio}")
        elif expect == "headphone-3pole":
            if accdet_cable != 2:
                rep.fail(f"expected 3-pole headphone (Accdet_Driver/state=2), got {accdet_cable}")
            if audio is not None and (audio.get("jack") != 8 or audio.get("output") != 8):
                rep.fail(f"expected audio jack=8 output=8, got {audio}")
        elif expect == "call-headset":
            if audio is None or audio.get("call") != 4:
                rep.fail(f"expected call=4 on 4-pole headset, got {audio}")
            if earpiece_val != 0:
                rep.fail(f"expected earpiece=0 during headset call, got {earpiece_val}")
            if pcm_states is not None and pcm_states.get("pcm2p") != "RUNNING":
                rep.fail(f"expected Voice_MD1 pcm2p RUNNING, got {pcm_states.get('pcm2p')}")
            if mixer is None:
                rep.fail("expected mixer state for call-headset verification")
            else:
                check_speaker_off("expect call-headset")
                check_headphone_amps_on("expect call-headset")
                check_headset_mic_only("expect call-headset")
        elif expect == "call-headphone":
            if audio is None or audio.get("call") != 8:
                rep.fail(f"expected call=8 on 3-pole headphone, got {audio}")
            if earpiece_val != 0:
                rep.fail(f"expected earpiece=0 during headphone call, got {earpiece_val}")
            if pcm_states is not None and pcm_states.get("pcm2p") != "RUNNING":
                rep.fail(f"expected Voice_MD1 pcm2p RUNNING, got {pcm_states.get('pcm2p')}")
            if mixer is None:
                rep.fail("expected mixer state for call-headphone verification")
            else:
                check_speaker_off("expect call-headphone")
                check_headphone_amps_on("expect call-headphone")
                check_phone_mic_only("expect call-headphone")
        elif expect == "call-earpiece":
            if audio is None or audio.get("call") != 1:
                rep.fail(f"expected call=1 on earpiece (never speaker=2), got {audio}")
            if earpiece_val != 1:
                rep.fail(f"expected earpiece=1 during earpiece call, got {earpiece_val}")
            if mixer is None:
                rep.fail("expected mixer state for call-earpiece verification")
            else:
                check_speaker_off("expect call-earpiece")
                if mixer.get("Voice_Amp_Switch") == "On":
                    rep.ok("expect call-earpiece: Voice_Amp_Switch=On")
                else:
                    rep.fail(f"expect call-earpiece: Voice_Amp_Switch={mixer.get('Voice_Amp_Switch')}")
                if mixer.get("Audio_Amp_L_Switch") in (None, "Off", "0") and mixer.get("Audio_Amp_R_Switch") in (None, "Off", "0"):
                    rep.ok("expect call-earpiece: headphone amps Off")
                else:
                    rep.fail(f"expect call-earpiece: headphone amps still On (L={mixer.get('Audio_Amp_L_Switch')}, R={mixer.get('Audio_Amp_R_Switch')})")
                check_phone_mic_only("expect call-earpiece")
        elif expect == "call-speaker":
            if audio is None or audio.get("call") != 2:
                rep.fail(f"expected call=2 on speaker, got {audio}")
            if earpiece_val != 0:
                rep.fail(f"expected earpiece=0 during speaker call, got {earpiece_val}")
        elif expect == "media-headset":
            if audio is None or audio.get("output") not in (4, 8) or audio.get("paused") != 0:
                rep.fail(f"expected unpaused media output on headset (4/8), got {audio}")
            if pcm_states is not None:
                dl_running = any(pcm_states.get(k) == "RUNNING" for k in ("pcm0p", "pcm7p"))
                if dl_running:
                    rep.ok("expect media-headset: playback PCM RUNNING")
                else:
                    rep.fail(f"expect media-headset: neither pcm0p nor pcm7p RUNNING ({pcm_states})")
            if mixer is None:
                rep.fail("expected mixer state for media-headset verification")
            else:
                check_speaker_off("expect media-headset")
                check_headphone_amps_on("expect media-headset")
        elif expect == "media-paused":
            if audio is None or audio.get("paused") != 1:
                rep.fail(f"expected paused=1 after unplug during media, got {audio}")
            if pcm_states is not None:
                dl_running = [k for k in ("pcm0p", "pcm7p") if pcm_states.get(k) == "RUNNING"]
                if dl_running:
                    rep.fail(f"expect media-paused: playback PCM still RUNNING ({dl_running})")
                else:
                    rep.ok("expect media-paused: playback PCM closed/standby")
            if mixer is None:
                rep.fail("expected mixer state for media-paused verification")
            else:
                check_speaker_off("expect media-paused")
        elif expect == "record-headset":
            if audio is None or audio.get("recording") != 1 or audio.get("jack") != 4:
                rep.fail(f"expected recording=1 on jack=4, got {audio}")
            if pcm_states is not None and pcm_states.get("pcm1c") != "RUNNING":
                rep.fail(f"expected capture pcm1c RUNNING, got {pcm_states.get('pcm1c')}")
            if mixer is None:
                rep.fail("expected mixer state for record-headset verification")
            else:
                check_headset_mic_only("expect record-headset")
        elif expect == "record-phonemic":
            if audio is None or audio.get("recording") != 1:
                rep.fail(f"expected recording=1 on handset mic, got {audio}")
            if pcm_states is not None and pcm_states.get("pcm1c") != "RUNNING":
                rep.fail(f"expected capture pcm1c RUNNING, got {pcm_states.get('pcm1c')}")
            if mixer is None:
                rep.fail("expected mixer state for record-phonemic verification")
            else:
                check_phone_mic_only("expect record-phonemic")

    return rep


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=os.environ.get("FLIP_ROOT", "/"), help="Filesystem root (default: FLIP_ROOT or /)")
    parser.add_argument("--evdev-dump", help="Binary Linux struct input_event capture to validate")
    parser.add_argument("--audio-status", help="Explicit flip-audio-native status output file")
    parser.add_argument("--mixer-dump", help="Explicit amixer cget dump file")
    parser.add_argument("--sar-state", help="Optional flip-rild SAR JSON state file")
    parser.add_argument("--expect", choices=EXPECT_MODES, default="auto", help="Expected routing scenario")
    parser.add_argument("--require-live", action="store_true", help="Treat missing device interfaces as FAIL instead of TODO")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    rep = run_checks(args)
    if args.json:
        print(
            json.dumps(
                {
                    "passed": rep.passed,
                    "failed": rep.failed,
                    "todo": rep.todo,
                    "lines": rep.lines,
                },
                indent=2,
            )
        )
    else:
        for line in rep.lines:
            print(line)
        print(f"=== SUMMARY: {rep.passed} passed, {rep.failed} failed, {rep.todo} todo ===")
    return min(rep.failed, 125)


if __name__ == "__main__":
    sys.exit(main())
