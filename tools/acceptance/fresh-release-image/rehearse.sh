#!/bin/sh
# Isolated host-only fresh release build, manifest, partition room and rollback rehearsal.
# Uses tracked repository sources and sanitized placeholder inputs only:
# no device access, no flash, no sudo, no network, no real credential reads.
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export PYTHONDONTWRITEBYTECODE=1
exec python3 -I -B "$HERE/rehearse.py" "$@"
