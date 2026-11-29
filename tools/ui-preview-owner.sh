#!/bin/bash
# Which shard of a parallel capture run (tools/ui-previews-parallel.sh) renders a capture. Decided by the capture's
# file name alone (a CRC), or by FLIP_UI_PREVIEW_GROUP when the driver gives one: captures that must run one after
# the other (a fixture set against the clock before the first of them) share a group, so one shard renders them all,
# in the serial order.
#   tools/ui-preview-owner.sh FILE         exit 0: this run renders FILE (always, outside a shard); 3: another shard
#   tools/ui-preview-owner.sh --of N FILE  print the shard (0..N-1) that renders FILE
# FLIP_UI_PREVIEW_SHARD=K/N names this shard. FLIP_UI_PREVIEW_SEEN, when set, gets every FILE asked about, in order,
# with its group: every shard must reach the same captures in the same order (the runner compares the lists).
set -euo pipefail
shard_of() { local crc; crc=$(printf '%s' "${FLIP_UI_PREVIEW_GROUP:-$2}" | cksum); echo $(( ${crc%% *} % $1 )); }
if [ "${1:-}" = --of ]; then shard_of "$2" "$3"; exit 0; fi
file=$1
[ -z "${FLIP_UI_PREVIEW_SEEN:-}" ] || printf '%s\t%s\n' "$file" "${FLIP_UI_PREVIEW_GROUP:-}" >> "$FLIP_UI_PREVIEW_SEEN"
[ -n "${FLIP_UI_PREVIEW_SHARD:-}" ] || exit 0
[ "$(shard_of "${FLIP_UI_PREVIEW_SHARD#*/}" "$file")" = "${FLIP_UI_PREVIEW_SHARD%/*}" ] || exit 3
