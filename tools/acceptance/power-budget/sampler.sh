#!/bin/sh
# Read-only screen-off wakeup and standby battery drain sampler for the handset.
# Runs sampler.py in isolated stdlib mode with no periodic timer during the window.
#   FLIP_ROOT    relocate / to a fixture tree for host tests (empty on the phone)
#   FLIP_PYTHON  override python3 interpreter path if needed
set -u
PY=${FLIP_PYTHON:-python3}
command -v "$PY" >/dev/null 2>&1 || { echo "missing tool: $PY" >&2; exit 2; }
case "$0" in */*) dir=${0%/*} ;; *) dir=. ;; esac
exec "$PY" -I "$dir/sampler.py" "$@"
