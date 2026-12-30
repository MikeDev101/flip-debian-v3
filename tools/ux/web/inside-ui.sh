#!/bin/bash
# Inside the test image, for ui.sh: put flip-web and Firefox where the phone has them, run the interface, take pictures.
#   inside-ui.sh KEYSCRIPT SECONDS SHOT_SECOND...
set -euo pipefail
if [ "$(id -u)" = 0 ]; then
	/src/build/web/build.sh /usr/local/bin/flip-web
	mkdir -p /usr/lib/flip; mv /usr/local/bin/flip-sound.so /usr/lib/flip/; mkdir -p /usr/share/flip/web; cp /src/build/web/asound.conf /usr/share/flip/web/
	gcc -O2 -pthread -DFLIP_AUDIO_HOST_TEST -o /usr/local/bin/flip-audiod /src/build/tools/flip-audiod.c -ldl      # it plays into /out/shots/sound.raw
	F=/usr/lib/firefox-esr; cp /src/build/web/flip.cfg $F/; cp /src/build/web/flip-prefs.js $F/defaults/pref/
	[ -z "${FLIP_WEB_ACCOUNT:-}" ] || sed -i '/getFxAccountsSingleton();$/r /src/tools/ux/web/pretend-account.js' $F/flip.cfg
	mkdir -p /run/web /home/u/p/chrome /home/u/mock /out/shots; cp /src/build/web/userChrome.css /home/u/p/chrome/; cp /src/tools/ux/web/*.html /home/u/
	printf 'http://127.0.0.1:8000/page.html\tTest page\t\nhttps://en.m.wikipedia.org/wiki/Flip_phone\tFlip phone\t\nhttps://www.bbc.com/news\tBBC News\t\nhttp://127.0.0.1:8000/sound.html\tSound page\t\n' > /home/u/mock/bookmarks
	printf '#!/bin/sh\nshift 0\nexec dbus-run-session flip-web "$@" firefox-esr --profile /home/u/p --kiosk about:blank\n' > /home/u/browser
	chmod +x /home/u/browser; touch /home/u/mock/flip-browser
	chown -R u /run/web /home/u /out/shots; chmod 700 /run/web
	exec setpriv --reuid=u --regid=u --clear-groups env HOME=/home/u XDG_RUNTIME_DIR=/run/web MOZ_ENABLE_WAYLAND=1 GDK_BACKEND=wayland \
		LIBGL_ALWAYS_SOFTWARE=1 ALSA_CONFIG_PATH=/usr/share/alsa/alsa.conf:/usr/share/flip/web/asound.conf GTK_IM_MODULE=wayland NO_AT_BRIDGE=1 "$0" "$@"
fi
export FLIPUI_KEYSCRIPT=$1 FLIPUI_EXIT_AFTER=$2; shift 2
export FLIP_AUDIO_SOCK=/run/web/audio FLIP_AUDIO_TEST_PCM=/out/shots/sound.raw FLIP_AUDIO_TEST_WRITE_US=9900
rm -f $FLIP_AUDIO_TEST_PCM; flip-audiod 2>/tmp/audio.log &
audio=$!
export FLIPUI_WEB=/home/u/browser FLIPUI_MOCK=/home/u/mock FLIPUI_FAKEFB=/tmp/fb0 FLIPUI_FAKEFB1=/tmp/fb1
/out/ui-build/build/gui/flip-ui > /tmp/log 2>&1 &
ui=$!
(cd /home/u && exec python3 -m http.server -b 127.0.0.1 8000 >/dev/null 2>&1) &
server=$!
t=0
for s in "$@"; do
	sleep $((s - t)); t=$s
	python3 /src/tools/fb2png.py /tmp/fb0 "/out/shots/ui-$(printf %03d "$s").png" \
		"xres=240 yres=320 xvirt=256 yvirt=960 xoff=0 yoff=0 bpp=32 line=1024 r=0/8 g=8/8 b=16/8 a=24/8" >/dev/null
	echo "$s s: $(pgrep -fc 'firefox-esr' || true) browser processes, $(ps -eo stat,args | grep -c '^T.*[f]irefox' || true) stopped"
done
wait $ui || true
sleep 4; kill $server $audio
echo "after the interface: $(pgrep -fc firefox-esr || true) browser processes"
grep -v Sandbox /tmp/log | head -20
