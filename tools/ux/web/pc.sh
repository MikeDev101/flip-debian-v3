#!/bin/bash
# Firefox in the PC's test image, driven as flip-ui will:  pc.sh OUT COMMANDS_FILE [WIDTH HEIGHT]
set -euo pipefail
R=$(cd "$(dirname "$0")/../../.." && pwd); out=$(realpath "$1"); commands=$(realpath "$2")
docker run --rm --shm-size=256m -v "$R:/src:ro" -v "$out:/out" -v "$commands:/commands:ro" flip-web-dev bash -c '
/src/build/web/build.sh /usr/local/bin/flip-web
mkdir -p /usr/lib/flip; mv /usr/local/bin/flip-sound.so /usr/lib/flip/; cp /src/build/web/asound.conf /etc/asound.conf
F=/usr/lib/firefox-esr; cp /src/build/web/flip.cfg $F/; cp /src/build/web/flip-prefs.js $F/defaults/pref/
mkdir -p /run/web /home/u/p/chrome; cp /src/build/web/userChrome.css /home/u/p/chrome/; cp /src/tools/ux/web/*.html /home/u/ 2>/dev/null; chown -R u /run/web /home/u /out; chmod 700 /run/web
(cd /home/u && exec python3 -m http.server -b 127.0.0.1 8000 >/dev/null 2>&1) &
setpriv --reuid=u --regid=u --clear-groups env HOME=/home/u XDG_RUNTIME_DIR=/run/web MOZ_ENABLE_WAYLAND=1 GDK_BACKEND=wayland LIBGL_ALWAYS_SOFTWARE=1 GTK_IM_MODULE=wayland NO_AT_BRIDGE=1 \
	dbus-run-session python3 /src/tools/ux/web/drive.py /out '"${3:-240} ${4:-250}"' flip-web firefox-esr --profile /home/u/p --kiosk about:blank < /commands'
