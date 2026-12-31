# The build environment of the Vortex V3 root filesystem (build-rootfs.sh) and, as the stage "test", the emulator that
# boots its result (tests/test-rootfs-boot.sh). The stage "kernel" builds the kernel and recovery (build-boot.sh). Nothing is installed on the build computer itself.
# SNAPSHOT is the one of rootfs/debian-arm64.lock: the tools are as fixed as the packages.
FROM debian:trixie@sha256:913f6706df59a68922d1dd08f78c2476560a8d367897200a6005b00e5f67c2d5 AS build
ARG SNAPSHOT
RUN set -eu; \
	rm -f /etc/apt/sources.list.d/*; \
	printf 'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/%s trixie main\ndeb [check-valid-until=no] http://snapshot.debian.org/archive/debian-security/%s trixie-security main\n' \
		"$SNAPSHOT" "$SNAPSHOT" > /etc/apt/sources.list; \
	printf 'Acquire::Retries "8";\nApt::Install-Recommends "false";\n' > /etc/apt/apt.conf.d/90build; \
	dpkg --add-architecture arm64; apt-get update -qq; \
	apt-get install -y -qq --allow-downgrades mmdebstrap arch-test make git python3 ca-certificates e2fsprogs libarchive13t64 \
		gcc-aarch64-linux-gnu gcc-arm-linux-gnueabihf libc6-dev:arm64 libdrm-dev:arm64 libsqlite3-dev:arm64 libasound2-dev:arm64 libjpeg62-turbo-dev:arm64 zlib1g-dev:arm64 libgnutls28-dev:arm64 curl xz-utils gcc libc6-dev \
		meson pkgconf gettext xsltproc libglib2.0-dev libglib2.0-dev:arm64 libcurl4-openssl-dev:arm64 patch bzip2 libsystemd-dev libdbus-1-dev \
		libwayland-dev:arm64 libwayland-bin wayland-protocols libxkbcommon-dev:arm64 >/dev/null

FROM build AS kernel
RUN apt-get install -y -qq bc bison flex libssl-dev libelf-dev device-tree-compiler kmod cpio perl autoconf >/dev/null

FROM build AS test
RUN apt-get install -y -qq qemu-system-arm ipxe-qemu linux-image-arm64:arm64 cpio busybox-static:arm64 openssh-client xz-utils fdisk >/dev/null
