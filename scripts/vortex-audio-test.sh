#!/usr/bin/env bash
# Reproduce bounded phone diagnostics; convert the owner's test.mp3 after reboot.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODE="${1:-pcm}"
OUTPUT="${2:-speaker}"
case "$OUTPUT" in speaker|earpiece) ;; *) echo "Invalid output: $OUTPUT" >&2; exit 2 ;; esac
case "$MODE" in pcm|capture|duplex|afe-input|afe-output) ;; *) echo 'Usage: vortex-audio-test.sh pcm|capture|duplex|afe-input|afe-output [speaker|earpiece] [audio-file]' >&2; exit 2 ;; esac
ADB=(adb -s VORTEXV3-DIAG)
LOCAL_WAVE=
PHONE_WAVE=
cleanup() {
    if [ -n "$PHONE_WAVE" ]; then "${ADB[@]}" shell rm -f "$PHONE_WAVE" || true; fi
    if [ -n "$LOCAL_WAVE" ]; then rm -f "$LOCAL_WAVE"; fi
}
trap cleanup EXIT
if [ "$MODE" = pcm ] || [ "$MODE" = capture ]; then
    CAPACITY=$("${ADB[@]}" shell cat /sys/class/power_supply/battery/capacity | tr -d '\r')
    [[ "$CAPACITY" =~ ^[0-9]+$ ]] && [ "$CAPACITY" -gt 25 ] || {
        echo 'Battery capacity unavailable or at/below cutoff; recharge required.' >&2; exit 25;
    }
    LOCAL_WAVE=$(mktemp --suffix=.wav /tmp/vortex-audio.XXXXXXXX)
    PHONE_WAVE="/tmp/$(basename "$LOCAL_WAVE")"
fi
if [ "$MODE" = pcm ]; then
    ffmpeg -nostdin -v error -y -i "${3:-$ROOT/test.mp3}" -ar 48000 -ac 2 -c:a pcm_s16le "$LOCAL_WAVE"
    "${ADB[@]}" push "$LOCAL_WAVE" "$PHONE_WAVE"
    HOST_HASH=$(sha256sum "$LOCAL_WAVE" | cut -d ' ' -f 1)
    PHONE_HASH=$("${ADB[@]}" shell sha256sum "$PHONE_WAVE" | cut -d ' ' -f 1)
    [ "$HOST_HASH" = "$PHONE_HASH" ] || { echo 'WAV transfer checksum mismatch' >&2; exit 1; }
    echo "Owner test WAV SHA256: $HOST_HASH"
fi
"${ADB[@]}" shell sh -s -- "$MODE" "${PHONE_WAVE:-/tmp/test.wav}" "$OUTPUT" < "$ROOT/scripts/vortex-audio-diagnostic.sh"
if [ "$MODE" = capture ]; then
    "${ADB[@]}" pull "$PHONE_WAVE" "$LOCAL_WAVE"
    python3 - "$LOCAL_WAVE" <<'PY_STATS'
import array
import math
import sys
import wave
with wave.open(sys.argv[1], 'rb') as recording:
    print(f"Recorded: {recording.getnchannels()} channel(s), {recording.getframerate()} Hz, {recording.getnframes()} frames")
    samples = array.array('h', recording.readframes(recording.getnframes()))
    if sys.byteorder != 'little':
        samples.byteswap()
    mean = sum(samples) / len(samples)
    rms = math.sqrt(sum((sample - mean) ** 2 for sample in samples) / len(samples))
    print(f"Recording AC RMS: {rms:.1f}/32768; mean: {mean:.1f}; peak: {max(abs(sample) for sample in samples)}")
PY_STATS
fi
