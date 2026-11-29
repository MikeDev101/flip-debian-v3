#!/bin/bash
# Isolated real SMS producer and the ARM notification UI. No network or phone.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tests/ui_notifications_device.c" "$work/notifications" apps message_notifications
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts" FLIPUI_EVENTS="$work/events"
export FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1"
qemu-arm "$work/notifications"
mkdir -p "$work/inbox/messages"
printf '%s\n' '00040A9121436587090000621151320300000AE8329BFD4697D9EC37' > "$work/inbox/messages/received.pdu"
FLIP_SMS_STORE="$work/inbox" FLIP_SMS_EVENTS="$work/producer-events" "$R/build/rootfs-overlay/usr/local/sbin/flip-message" notifications-ui > "$work/row"
# Exactly one whole record, its own line (flip_journal: no blank separator line since 0118490).
test "$(grep -c "^[0-9]* +FLIPSMS: received$" "$work/producer-events")" -eq 1 && test "$(wc -l < "$work/producer-events")" -eq 1
FLIPUI_NOTICE_BACKEND_ROW="$work/row" qemu-arm "$work/notifications"
