#!/bin/bash
# Real ARM UI event loop against a private radio event journal: delivery without a tick, replacement, rotation,
# a journal created only after start, and no wake for other files in its directory.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tests/ui_radio_event_device.c" "$work/radio-events" apps shell
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
for missing in '' 1; do          # the journal exists at start, then one created only by the first record
	rm -rf "$work/journal"; mkdir "$work/journal"
	env ${missing:+FLIPUI_EVENT_START_MISSING=1} FLIPUI_MOCK="$work/mock" FLIPUI_EVENTS="$work/journal/events" \
		FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" qemu-arm "$work/radio-events"
done
