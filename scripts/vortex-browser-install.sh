#!/usr/bin/env bash
# Install the web browser on the phone (docs/ui/browser.md):  vortex-browser-install.sh BUILT WEB_PROFILE_TAR [--dry-run]
# BUILT: rootfs/compile-userspace.sh's output. WEB_PROFILE_TAR: tools/ux/web/profile.sh's. The phone needs Wi-Fi: Firefox and
# what it needs come from Debian with apt. Then deploy-userspace.py puts our files there, with a rollback script; the interface
# restarts once. To take it away: that rollback.sh, then  apt-get purge firefox-esr; rm -r /usr/share/flip/web-profile /var/lib/flip-web
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd); BUILT=$1 PROFILE=$2 DRY=${3:-}
A=(adb -s "${VORTEX_ADB_SERIAL:-VORTEXV3-DIAG}")
packages=$(sed -n '/^package firefox-esr /{s/^package //;p;}' "$ROOT/build/targets/vortex-v3/rootfs/manifest.txt")
[ -n "$packages" ] && [ -s "$PROFILE" ] && [ -x "$BUILT/flip-web" ] || { sed -n '2,5p' "$0" >&2; exit 2; }
only=(); for part in bin/flip-web sbin/flip-browser flip-sound.so flip/web/ firefox-esr/ bin/flip-ui sbin/flip-hookd sysusers.d/vortex-flip.conf; do only+=(--only "$part"); done
if [ "$DRY" = --dry-run ]; then
	"${A[@]}" shell "apt-get install -s --no-install-recommends $packages" | grep -E '^Inst|^Remv|newly' || true
	exec "$ROOT/build/targets/vortex-v3/deploy-userspace.py" "$BUILT" "${only[@]}" --dry-run
fi
"${A[@]}" shell "set -e; export DEBIAN_FRONTEND=noninteractive PATH=\$PATH:/usr/sbin:/sbin; apt-get update -qq
	! apt-get install -s --no-install-recommends $packages | grep -q '^Remv' || { echo 'apt would remove packages: nothing done' >&2; exit 1; }
	apt-get install -y -qq --no-upgrade --no-install-recommends $packages; apt-get clean; dpkg-query -W firefox-esr"
"${A[@]}" push "$PROFILE" /var/tmp/web-profile.tar >/dev/null
"${A[@]}" shell 'set -e; cd /usr/share/flip; rm -rf web-profile web-profile.new; mkdir web-profile.new; tar -C web-profile.new --strip-components=1 -xf /var/tmp/web-profile.tar
	chown -R root:root web-profile.new; chmod -R u=rwX,go=rX web-profile.new; mv web-profile.new web-profile; rm /var/tmp/web-profile.tar; sync'
"$ROOT/build/targets/vortex-v3/deploy-userspace.py" "$BUILT" "${only[@]}"
"${A[@]}" shell 'PATH=$PATH:/usr/sbin:/sbin systemd-sysusers vortex-flip.conf; id flip-web'          # the browser's own user
