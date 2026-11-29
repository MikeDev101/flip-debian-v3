#!/bin/sh
# Read-only power and boot lifecycle evidence hook for the handset.
# Modes:
#   sample-lifecycle.sh [check]                                  single-shot PASS/FAIL/INFO/TODO check
#   sample-lifecycle.sh snapshot                                 sanitized JSON state snapshot on stdout
#   sample-lifecycle.sh compare-suspend BEFORE.json AFTER.json   verify suspend entry, residency and resume
#   sample-lifecycle.sh compare-reboot BEFORE.json AFTER.json [--expect-runlevel 0|6]
#
# Environment (host fixture tests only; unset on the handset):
#   FLIP_ROOT               relocate / to a fixture directory
#   FLIP_DMESG              override dmesg command
#   FLIP_POWER_STATUS       override flip-power-provenance status command
#   FLIP_CLOCKS             "<boottime_s> <monotonic_s>" clock override for fixture tests
#   FLIP_WAKEUP_TIMEOUT_MS  timeout in ms for reading /sys/power/wakeup_count (default 250)
#   FLIP_PYTHON             override python3 interpreter path
set -u
PY=${FLIP_PYTHON:-python3}
command -v "$PY" >/dev/null 2>&1 || { echo "missing tool: $PY" >&2; exit 2; }
export PYTHONDONTWRITEBYTECODE=1
exec "$PY" -I -B "${0%/*}/lifecycle_probe.py" "$@"
