#!/bin/bash
# Make the browser's prepared profile for the phone:  profile.sh OUT_DIR     (about ten minutes; Docker, network)
# SNAPSHOT=20261201T000000Z: with the Firefox of that day of snapshot.debian.org (build-rootfs.sh gives the image's own).
# Writes OUT_DIR/web-profile.tar: two starts old, so that the phone's first start is as quick as the later ones. Firefox for
# the phone's processor makes it, under emulation, from nothing but Debian's package and build/web; nobody has used it.
set -euo pipefail
R=$(cd "$(dirname "$0")/../../.." && pwd); mkdir -p "$1"; out=$(realpath "$1")
docker build -q --platform linux/arm64 --build-arg SNAPSHOT="${SNAPSHOT:-}" -t "flip-web-arm64:${SNAPSHOT:-latest}" "$R/tools/ux/web" >/dev/null
docker run --rm --platform linux/arm64 --shm-size=256m -e PREPARE_SECONDS -e OWNER="$(id -u):$(id -g)" -v "$R:/src:ro" -v "$out:/out" "flip-web-arm64:${SNAPSHOT:-latest}" bash -c '
	/src/tools/ux/web/prepare.sh
	tar --sort=name --owner=0 --group=0 --numeric-owner -C /usr/share/flip -cf /out/web-profile.tar web-profile; chown "$OWNER" /out/web-profile.tar'
ls -l "$out/web-profile.tar"
