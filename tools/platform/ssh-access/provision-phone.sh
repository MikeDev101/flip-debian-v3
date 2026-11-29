#!/bin/bash
# Bring the phone's root access to what a from-scratch image gets (build/provision-rootfs-access.py: root only with a
# key, only over USB, the root password locked). A phone installed before that step kept the development
# configuration (root password over USB, matched on the client's address only); a deploy does not re-provision
# access, and tools/acceptance/regress/checks/42-access.silent reports the difference.
# The phone keeps its own authorized key. A guard on the phone puts the old files back after 90 s unless a NEW key
# login from here confirms the change, so a mistake cannot lock the host out.
#   tools/platform/ssh-access/provision-phone.sh
set -euo pipefail
R=$(cd "$(dirname "$(realpath "$0")")/../../.." && pwd)
. "$R/tools/flip-lib.sh"

root=$(flip_ssh 'cat /run/flip-root 2>/dev/null' | tr -d '\r\n')
[ "$root" = main ] || { echo "the phone runs the '${root:-unknown}' root, not main: nothing changed"; exit 1; }

out=$("$R/tools/flip" run "$R/tools/platform/ssh-access/access.sh" "$R/build/provision-rootfs-access.py" -- 'sh ./access.sh apply' 2>&1) || true
stage=$(sed -n 's/^stage=//p' <<<"$out")
[ -n "$stage" ] || { echo "$out"; echo "the phone did not apply the change"; exit 1; }

confirmed=
for _ in $(seq 1 20); do                                   # a new connection, made with the key only (BatchMode)
	if flip_ssh "touch '$stage/confirmed'" 2>/dev/null; then confirmed=1; break; fi
	sleep 2
done
[ -n "$confirmed" ] || { echo "no new key login within 40 s: the phone puts the old files back itself at 90 s"; exit 1; }
echo "a new key login works: change kept"

# password login is refused: the server offers the public key only
refused=$(ssh -o LogLevel=INFO -o PubkeyAuthentication=no -o PreferredAuthentications=password,keyboard-interactive \
	"${FLIP_SSH_OPTS[@]}" root@$FLIP_IP true 2>&1 || true)
case "$refused" in
*"Permission denied (publickey)"*) echo "password login refused: the server offers publickey only" ;;
*) echo "password login was not refused as expected: $refused"; exit 1 ;;
esac

"$R/tools/flip" run "$R/tools/acceptance/regress/checks/42-access.silent" "$R/tools/acceptance/regress/checklib.sh" -- \
	'mkdir c && mv 42-access.silent c/ && sh c/42-access.silent'
