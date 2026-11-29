#!/bin/bash
# Render flip-ui on the host (qemu-arm + fake framebuffers + mocked commands).
#   tools/ui-preview.sh NAME "KEYSCRIPT" [seconds]  -> docs/ui/NAME.png (main+outer side by side)
# KEYSCRIPT: comma list of Linux key codes (see build/gui/flipui.h), optional :wait_ms
set -e
R=$(cd "$(dirname "$0")/.." && pwd)
G=$R/build/gui
name=$1; keys=$2; secs=${3:-4}
if [ -n "${FLIP_UI_PREVIEW_SCREENS:-}" ]; then
    case ",${FLIP_UI_PREVIEW_SCREENS}," in *",${name},"*) ;; *) exit 0;; esac
fi
out=${FLIP_UI_PREVIEW_OUT:-$R/docs/ui}        # a shard of tools/ui-previews-parallel.sh writes to its own folder
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
# In a shard, only the captures it owns are rendered (tools/ui-preview-owner.sh). A capture marked
# FLIP_UI_PREVIEW_EVERY_SHARD changes fixture state that later captures read: every shard runs it, so each sees the
# serial run's state; only its owner keeps the picture.
owner=0; "$R/tools/ui-preview-owner.sh" "$name.png" || owner=$?
case $owner in
    0) ;;
    3) [ -n "${FLIP_UI_PREVIEW_EVERY_SHARD:-}" ] || exit 0; out=$tmp/elsewhere; mkdir "$out" ;;
    *) echo "ui-preview: $name: no shard decision" >&2; exit 1 ;;
esac
# Strict nominal schedule admission: never silently extend an intentional pending-state picture.
budget_status=0
budget=$(python3 -B "$R/tools/ux/journeys/keyscript.py" --capture "$name" "$keys" "$secs") || budget_status=$?
budget_log=${FLIP_UI_PREVIEW_BUDGET_LOG:-${FLIP_UI_PREVIEW_SEEN:+$FLIP_UI_PREVIEW_SEEN.budgets.jsonl}}
[ -z "$budget_log" ] || printf '%s\n' "$budget" >> "$budget_log"
if [ "$budget_status" != 0 ]; then
    echo "ui-preview: $name: keyscript budget rejected: $budget" >&2
    if [ -n "${FLIP_UI_PREVIEW_FAILURES:-}" ]; then
        printf '%s: keyscript budget rejected: %s\n' "$name" "$budget" >> "$FLIP_UI_PREVIEW_FAILURES"
        exit 0
    fi
    exit 2
fi
# FLIP_UI_PREVIEW_STATE=DIR: the files this capture changed under DIR are written to FLIP_UI_PREVIEW_STATE_LOG; the
# parallel runner refuses a capture that changed state and runs in one shard only. Not state: its own temporary
# files, what the driver feeds it while it runs (events, calls), the job log no capture reads, and
# FLIP_UI_PREVIEW_SCRATCH: the paths the driver changes while this capture runs, or makes afresh before any other
# capture reads them.
state() {
	local skip=() p
	for p in "$tmp" ${FLIPUI_EVENTS:+"$FLIPUI_EVENTS"} ${FLIPUI_CALLS:+"$FLIPUI_CALLS"} ${FLIPUI_JOB_LOG:+"$FLIPUI_JOB_LOG"} \
	         ${FLIP_UI_PREVIEW_SCRATCH:-}; do skip+=(-path "$p" -prune -o); done
	find "$FLIP_UI_PREVIEW_STATE" "${skip[@]}" ! -type d -printf '%P\t%s\t%T@\n' | LC_ALL=C sort
}
[ -z "${FLIP_UI_PREVIEW_STATE:-}" ] || before=$(state)
# A render that fails (the interface or a fixture aborts) leaves the old picture. On its own that stops here with
# what the program said. Under tools/ui-previews-all.sh (FLIP_UI_PREVIEW_FAILURES names its list) the capture is
# written down and the run goes on, so one broken fixture cannot keep every later capture from being refreshed
# (2026-11-19 to 20: it did, for a day, unnoticed); the run still ends as failed and names them.
if ! FLIPUI_FAKEFB=$tmp/fb0 FLIPUI_FAKEFB1=$tmp/fb1 FLIPUI_MOCK=${FLIPUI_MOCK:-$G/mock} FLIPUI_KEYSCRIPT="$keys" \
	FLIPUI_EXIT_AFTER=$secs qemu-arm "${FLIP_UI_PREVIEW_BINARY:-$G/flip-ui}" >/dev/null 2>"$tmp/said"; then
	why=$(grep -m 1 -E 'Assertion|signal|rror' "$tmp/said" | cut -c1-200 || true)
	if [ -n "${FLIP_UI_PREVIEW_FAILURES:-}" ]; then
		printf '%s: %s\n' "$name" "${why:-the interface did not end well}" >> "$FLIP_UI_PREVIEW_FAILURES"
		echo "FAILED $name: the old picture is kept" >&2
		exit 0
	fi
	echo "ui-preview: $name: ${why:-the interface did not end well}" >&2
	exit 1
fi
if [ -n "${FLIP_UI_PREVIEW_STATE:-}" ]; then
	changed=$(diff <(printf '%s\n' "$before") <(state) | sed -n 's/^[<>] \([^\t]*\)\t.*/\1/p' | LC_ALL=C sort -u | tr '\n' ' ' || true)
	[ -z "$changed" ] || printf '%s\t%s\t%s\n' "$name" "$([ -n "${FLIP_UI_PREVIEW_EVERY_SHARD:-}" ] && echo every-shard || echo one-shard)" "$changed" >> "$FLIP_UI_PREVIEW_STATE_LOG"
fi
mkdir -p "$out"
python3 "$R/tools/fb2png.py" $tmp/fb0 $tmp/main.png "xres=240 yres=320 xvirt=256 yvirt=960 xoff=0 yoff=0 bpp=32 line=1024 r=0/8 g=8/8 b=16/8 a=24/8"
python3 "$R/tools/fb2png.py" $tmp/fb1 $tmp/outer.png "xres=128 yres=128 xvirt=128 yvirt=128 xoff=0 yoff=0 bpp=16 line=256 r=11/5 g=5/6 b=0/5 a=0/0"
python3 - "$tmp" "$out/$name.png" <<'PY'
import sys
from PIL import Image
t, out = sys.argv[1], sys.argv[2]
m = Image.open(t + "/main.png"); o = Image.open(t + "/outer.png")
c = Image.new("RGB", (m.width + o.width + 12, m.height), (40, 40, 40))
c.paste(m, (0, 0)); c.paste(o, (m.width + 12, 0))
c.resize((c.width * 2, c.height * 2), Image.NEAREST).save(out)
PY
rm -rf "$tmp"
echo "$out/$name.png"
