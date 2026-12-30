#!/bin/sh
# flip-web, and Firefox's sound output beside it, flip-sound.so:  build.sh OUT
# (CC: the compiler; needs libwayland-dev, libwayland-bin, wayland-protocols, libxkbcommon-dev, libasound2-dev)
set -eu
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
P=/usr/share/wayland-protocols
for xml in $P/stable/xdg-shell/xdg-shell.xml $P/unstable/text-input/text-input-unstable-v3.xml; do
	name=$(basename "$xml" .xml)
	wayland-scanner -s server-header "$xml" "$work/$name-server.h"
	wayland-scanner -s private-code "$xml" "$work/$name.c"
done
"${CC:-cc}" -O2 -s -Wall -Wextra -Werror -I"$work" -o "$1" -pthread "$here/flip-web.c" "$here/sound.c" "$work"/*.c -lwayland-server -lxkbcommon
"${CC:-cc}" -O2 -s -Wall -Wextra -Werror -shared -fPIC -DPIC -o "$(dirname "$1")/flip-sound.so" "$here/flip-sound.c" -pthread -lasound
