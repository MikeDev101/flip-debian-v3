# Firefox and what flip-web is built with, on the phone's Debian, for the scripts here:
#   docker build -t flip-web-dev tools/ux/web                                  the PC (pc.sh, ui.sh)
#   docker build --platform linux/arm64 -t flip-web-arm64 tools/ux/web         the phone's processor (profile.sh; needs qemu-user binfmt)
# SNAPSHOT: everything from this day of snapshot.debian.org instead (profile.sh, for an image: the same Firefox as its lock)
# the base image of rootfs/Dockerfile: one no newer than the snapshot, which could not be installed over it
FROM debian:trixie@sha256:913f6706df59a68922d1dd08f78c2476560a8d367897200a6005b00e5f67c2d5
ARG SNAPSHOT=
RUN security=deb.debian.org/debian-security; \
	[ -z "$SNAPSHOT" ] || { security=snapshot.debian.org/archive/debian-security/$SNAPSHOT; rm -f /etc/apt/sources.list.d/*; printf 'Acquire::Retries "8";\nAcquire::Check-Valid-Until "false";\n' > /etc/apt/apt.conf.d/90snapshot; \
		printf 'deb http://snapshot.debian.org/archive/debian/%s trixie main\n' "$SNAPSHOT" > /etc/apt/sources.list; }; \
	echo 'deb http://'"$security"' trixie-security main' > /etc/apt/sources.list.d/security.list; \
	apt-get update && apt-get install -y --allow-downgrades --no-install-recommends firefox-esr fonts-dejavu-core ca-certificates procps python3 python3-pil dbus-daemon gcc \
		libc6-dev libwayland-dev libwayland-bin wayland-protocols libxkbcommon-dev libasound2-dev alsa-utils xkb-data
RUN useradd -m u
