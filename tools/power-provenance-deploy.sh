#!/bin/bash
# Install/update only the request wrappers, with the flip-power-provenance that tools/flip-deploy.sh installed
# (tools/install/manifest.txt) just before. Stop recording is owned by the existing flip-radio-shutdown client.
set -euo pipefail
T=$(dirname "$(realpath "$0")")
. "$T/flip-lib.sh"
[ "$("$T/flip" state)" = debian ] || { echo 'Debian not reachable' >&2; exit 1; }
power_stage=$(flip_ssh 'mktemp /run/flip-power-record.XXXXXX' </dev/null)
[[ "$power_stage" =~ ^/run/flip-power-record\.[A-Za-z0-9]{6}$ ]] || { echo 'Invalid remote staging path' >&2; exit 1; }
cleanup_power_stage() {
    flip_ssh "python3 -c 'from pathlib import Path; import sys; Path(sys.argv[1]).unlink(missing_ok=True)' '$power_stage'" </dev/null >/dev/null 2>&1 || true
}
trap cleanup_power_stage EXIT
RS=(rsync -rlpt --chmod=Du=rwx,Dgo=rx -e "ssh ${FLIP_SSH_OPTS[*]}")
"${RS[@]}" "$T/../build/tools/flip-power-record" root@$FLIP_IP:"$power_stage"
flip_ssh "flip-power-provenance --root / --allow-live-root --binary '$power_stage' install" </dev/null
flip_ssh 'flip-power-provenance --root / --allow-live-root status' </dev/null
