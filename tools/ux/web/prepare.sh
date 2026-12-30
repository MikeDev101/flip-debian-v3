#!/bin/bash
# Inside an image with Firefox and the build tools (Dockerfile), as root: install flip-web and the configuration, and
# make the prepared profile /usr/share/flip/web-profile, two starts old (profile.sh runs this for the phone).
set -euo pipefail
/src/build/web/build.sh /usr/local/bin/flip-web
F=/usr/lib/firefox-esr; cp /src/build/web/flip.cfg $F/; cp /src/build/web/flip-prefs.js $F/defaults/pref/
P=/usr/share/flip/web-profile; rm -rf $P; mkdir -p $P/chrome /run/web; cp /src/build/web/userChrome.css $P/chrome/
chown -R u $P /run/web; chmod 700 /run/web
for run in 1 2; do
	printf 'until ready 400\nwait %s\n' ${PREPARE_SECONDS:-240} | setpriv --reuid=u --regid=u --clear-groups env HOME=/home/u XDG_RUNTIME_DIR=/run/web \
		MOZ_ENABLE_WAYLAND=1 GDK_BACKEND=wayland LIBGL_ALWAYS_SOFTWARE=1 GTK_IM_MODULE=wayland dbus-run-session \
		python3 /src/tools/ux/web/drive.py /tmp 240 272 flip-web firefox-esr --profile $P --kiosk about:blank
done
rm -rf $P/cache2 $P/lock $P/.parentlock $P/datareporting $P/saved-telemetry-pings $P/crashes $P/minidumps $P/sessionstore*
chown -R 0:0 $P; du -sh $P
