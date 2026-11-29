#!/bin/bash
# Run committed silent checks against the handset's current runtime.
set -euo pipefail
tools=$(dirname "$(realpath "$0")")
. "$tools/flip-lib.sh"
if [ "$#" -gt 1 ]; then
    echo "usage: $0 [checks-revision]" >&2
    exit 2
fi
revision=$(git -C "$tools/.." rev-parse --verify --end-of-options "${1:-HEAD}^{commit}")
git -C "$tools/.." archive "$revision:tools/acceptance/regress" |
    flip_ssh 'set -eu
    umask 077
    work=$(mktemp -d /var/tmp/flip-regress.XXXXXX)
    finish() { python3 -c "import shutil,sys; shutil.rmtree(sys.argv[1])" "$work"; }
    trap finish EXIT
    tar -xmf - -C "$work"
    # flip-session can still be starting after a deployment.
    for attempt in 1 2 3 4 5; do
        set -- $(pidof flip-ui || true)
        [ "$#" -eq 1 ] && break
        sleep 1
    done
    build=ui-unavailable
    if [ "$#" -eq 1 ] && digest=$(sha256sum "/proc/$1/exe"); then
        build=${digest%% *}
    fi
    python3 "$work/regress.py" --tier silent --build "$build"'
