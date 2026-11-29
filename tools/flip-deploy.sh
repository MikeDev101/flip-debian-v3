#!/bin/bash
# Push the current build to the RUNNING phone without reflashing: everything an image build installs
# (tools/install/manifest.txt), then restart the UI and run the silent regression checks.
#   tools/flip-deploy.sh [--no-restart]
set -euo pipefail
usage() { echo "usage: $0 [--no-restart]"; }
if [ "$#" -gt 1 ]; then usage >&2; exit 2; fi
case "${1:-}" in
	-h|--help) usage; exit 0 ;;
	''|--no-restart) ;;
	*) usage >&2; exit 2 ;;
esac
T=$(dirname "$(realpath "$0")"); B=$T/../build
. "$T/flip-lib.sh"
[ "$("$T/flip" state)" = debian ] || { echo "Debian not reachable"; exit 1; }
# Only the main root takes a deploy: the golden root is the known-good copy the phone falls back to (and boots after
# three uncommitted main boots), never written by a deploy (2026-11-21: one was, while the phone sat on golden).
root=$(flip_ssh 'cat /run/flip-root 2>/dev/null' | tr -d '\r\n')
[ "$root" = main ] || { echo "the phone runs the '${root:-unknown}' root, not main: no deploy (see docs/FLASHING.md)"; exit 1; }
# Never push pieces of a partial runtime (Bluetooth, tones and every other stock piece are checked here).
python3 -I "$T/platform/android-rt/android-rt-check.py" "$B/android-rt"
# Build first: the phone never gets a binary older than its sources (build-native.sh leaves an unchanged file as it
# was, so only what really changed is replaced on the phone).
"$B/build-native.sh"
# Exactly what an image build installs (tools/install/manifest.txt), staged here and mirrored onto the phone.
# -K keeps the phone's directory symlinks (/lib -> usr/lib); directory modes come from the stage.
stage=$(mktemp -d); trap 'rm -rf "$stage"' EXIT
python3 -I "$T/install/install.py" stage "$stage"
# What the phone's last install put there and the manifest no longer does (its installed list, the gone lines):
# removed first, a file or a link at a time, never a directory with something in it.
flip_ssh 'cat /usr/share/flip/installed.list 2>/dev/null; true' | python3 -I "$T/install/install.py" retire-list | \
	flip_ssh 'while IFS= read -r p; do if [ -L "$p" ] || [ -f "$p" ]; then rm -f -- "$p" && echo "removed $p";
		rmdir -- "${p%/*}" 2>/dev/null; fi; done'
rsync -rlptKO -e "ssh ${FLIP_SSH_OPTS[*]}" "$stage/" root@$FLIP_IP:/
python3 -I "$T/install/install.py" commands | flip_ssh sh
flip_ssh '/etc/init.d/flip-nvram start; /etc/init.d/flip-battery start; /etc/init.d/flip-thermal start; sync'
"$T/power-provenance-deploy.sh"
if [ "${1:-}" != --no-restart ]; then
	flip_ssh 'pkill -x flip-ui; pkill -x flipterm; true'    # flip-session restarts it
fi
"$T/flip-regress.sh"
echo "deployed and silent regression passed"
# A daemon whose binary was replaced keeps running the old code until it restarts (rsync replaces by rename, so its
# executable shows as deleted): name them, so nothing is called deployed that is not running (found 2026-11-19 with
# flip-mobiled). Restart each with its /etc/init.d script, or reboot.
# A replaced shared library counts too: the stock RIL runs our libflip-rild.so preloaded, so its executable never
# changes (found 2026-11-24: the deploy said nothing while the radio kept the old library until a reboot).
stale=$(flip_ssh 'for p in /proc/[0-9]*; do { readlink $p/exe 2>/dev/null | grep -q " (deleted)$" ||
	grep -qE " /(usr|vendor|system|lib)[^ ]*\.so[^ ]* \(deleted\)$" $p/maps 2>/dev/null; } && cat $p/comm; done | sort -u | tr "\n" " "')
[ -z "$stale" ] || echo "still running the replaced code (restart or reboot): $stale"
