#!/bin/sh
# Phone side of provision-phone.sh: bring a running phone's root access to what a from-scratch image gets, with the
# build's own code (build/provision-rootfs-access.py, which must sit next to this file).
#   access.sh apply         copy the access files to a private stage, provision the copies, check them, install them,
#                           make sshd re-read its configuration, and leave a guard that puts the old files back unless
#                           STAGE/confirmed appears within FLIP_ACCESS_GUARD seconds (90). Prints "stage=STAGE".
#   access.sh guard STAGE   (the guard itself, detached)
# The stage is a 0700 directory in /run (memory only); it holds the old files, so the guard removes it either way.
#   FLIP_ROOT    fixture tree for the host tests (empty on the phone)   FLIP_SSHD  sshd (/usr/sbin/sshd)
#   FLIP_RELOAD  command that makes sshd re-read its configuration (default: HUP the pid in /run/sshd.pid)
set -eu
R=${FLIP_ROOT:-}
SSHD=${FLIP_SSHD:-/usr/sbin/sshd}
FILES="etc/passwd etc/shadow etc/shadow- etc/security/opasswd etc/ssh/sshd_config"
USB="user=root,host=client,addr=172.16.42.2,laddr=172.16.42.1,lport=22"

fail() { echo "access: $*" >&2; exit 1; }
reload() { if [ -n "${FLIP_RELOAD:-}" ]; then sh -c "$FLIP_RELOAD"; else kill -HUP "$(cat "$R/run/sshd.pid")"; fi; }
# copy FROM's files over the live ones, each through a rename (never a half-written /etc/shadow)
install_from() {
	for f in $FILES; do
		[ -e "$1/$f" ] || continue
		cp -p "$1/$f" "$R/$f.flip-access" && mv -f "$R/$f.flip-access" "$R/$f"
	done
}

case "${1:-}" in
apply)
	[ -s "$R/root/.ssh/authorized_keys" ] || fail "root has no authorized key: key login would be impossible; nothing changed"
	umask 077
	stage=$(mktemp -d "$R/run/flip-access.XXXXXX")
	for f in $FILES; do
		[ -e "$R/$f" ] || continue
		mkdir -p "$stage/new/${f%/*}" "$stage/old/${f%/*}"
		cp -p "$R/$f" "$stage/new/$f"; cp -p "$R/$f" "$stage/old/$f"
	done
	mkdir -p "$stage/new/root/.ssh" "$stage/new/etc/ssh" "$stage/new/etc/security"
	[ ! -d "$R/etc/ssh/sshd_config.d" ] || cp -pR "$R/etc/ssh/sshd_config.d" "$stage/new/etc/ssh/"
	cp "$R/root/.ssh/authorized_keys" "$stage/keys"
	FLIP_ROOT_AUTHORIZED_KEYS="$stage/keys" python3 -I "$(dirname "$0")/provision-rootfs-access.py" --apply "$stage/new" \
		|| { rm -rf "$stage"; fail "the build's provisioning refused the phone's files; nothing changed"; }
	# before anything is installed: the new configuration is valid and still lets root in with the same key over USB
	# (sshd -T prints prohibit-password by its old name, without-password)
	cmp -s "$stage/keys" "$stage/new/root/.ssh/authorized_keys" || { rm -rf "$stage"; fail "the key would change; nothing changed"; }
	policy=$("$SSHD" -T -f "$stage/new/etc/ssh/sshd_config" -C "$USB" 2>&1) || { rm -rf "$stage"; fail "sshd rejects the new configuration: $policy"; }
	printf '%s\n' "$policy" | grep -qxE 'permitrootlogin (prohibit-password|without-password)' && printf '%s\n' "$policy" | grep -qx 'pubkeyauthentication yes' \
		|| { rm -rf "$stage"; fail "the new configuration would not let root in with a key over USB; nothing changed"; }
	cp -p "$0" "$stage/access.sh"
	install_from "$stage/new"
	reload || { install_from "$stage/old"; rm -rf "$stage"; fail "sshd could not be told to reload; the old files are back"; }
	setsid sh "$stage/access.sh" guard "$stage" < /dev/null > /dev/null 2>&1 &
	echo "stage=$stage" ;;
guard)
	stage=$2; left=${FLIP_ACCESS_GUARD:-90}
	while [ "$left" -gt 0 ] && [ ! -e "$stage/confirmed" ]; do sleep 1; left=$((left - 1)); done
	if [ ! -e "$stage/confirmed" ]; then install_from "$stage/old"; reload || true; echo restored > "$R/run/flip-access.last"
	else echo kept > "$R/run/flip-access.last"; fi
	rm -rf "$stage" ;;
*) echo "usage: access.sh apply | guard STAGE" >&2; exit 2 ;;
esac
