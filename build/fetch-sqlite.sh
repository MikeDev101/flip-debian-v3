#!/bin/sh
# Fetch SQLite's header and static library for flip-message-read: Debian trixie libsqlite3-dev 3.46.1-7+deb13u2,
# armhf, the version of the phone's own libsqlite3-0 (tools/install/debian.lock). snapshot.debian.org keeps the exact
# package forever; the checksum refuses anything else. Writes dl/sqlite/{sqlite3.h,libsqlite3.a}; nothing of it is
# installed on the phone (the program is linked statically, like the other one-command tools).
set -eu
cd "$(dirname "$0")"
[ -s dl/sqlite/sqlite3.h ] && [ -s dl/sqlite/libsqlite3.a ] && exit 0
URL=https://snapshot.debian.org/archive/debian/20261121T000000Z/pool/main/s/sqlite3/libsqlite3-dev_3.46.1-7+deb13u2_armhf.deb
SHA256=3d37eca75f767799345869190349ed6e7e69604d26575dee14d7286cff3a785d
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
curl -sSfL --retry 5 --retry-delay 3 --retry-all-errors "$URL" -o "$work/dev.deb"
echo "$SHA256  $work/dev.deb" | sha256sum -c --quiet
dpkg-deb --fsys-tarfile "$work/dev.deb" | tar -x -C "$work" ./usr/include/sqlite3.h ./usr/lib/arm-linux-gnueabihf/libsqlite3.a
mkdir -p dl/sqlite
mv "$work/usr/include/sqlite3.h" "$work/usr/lib/arm-linux-gnueabihf/libsqlite3.a" dl/sqlite/
