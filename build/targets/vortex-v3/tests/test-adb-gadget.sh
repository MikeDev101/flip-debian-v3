#!/usr/bin/env bash
# vortex-adb-gadget with the phone's own adbd, in an emulator (QEMU in the build container; no phone, no root): Debian's
# arm64 kernel with dummy_hcd, a USB controller and a computer's port joined in software, so cables can be "pulled".
#   test-adb-gadget.sh       the adbd bundle: $VORTEX_ARTIFACTS/inputs/adbd-recovery
# Settings > Bluetooth & USB and Network > Hotspot & tethering too: files with Debian's MTP client (mtp-tools) and packets over the network function.
# It says nothing about the phone's USB controller and its times are the emulator's.
set -euo pipefail
TARGET="$(cd "$(dirname "$0")/.." && pwd)"
ART="$(realpath -m "${VORTEX_ARTIFACTS:-$TARGET/../../../artifacts/vortex-v3}")"
snapshot=$(python3 -B "$TARGET/rootfs/stage.py" snapshot)
docker build -q --target test --build-arg SNAPSHOT="$snapshot" -t vortex-v3-rootfs-test:"$snapshot" - < "$TARGET/rootfs/Dockerfile" >/dev/null
docker run --rm -v "$ART/inputs/adbd-recovery:/adbd:ro" -v "$TARGET/tools/vortex-adb-gadget.c:/gadget.c:ro" \
	-v "$TARGET/umtprd:/umtprd:ro" -v "$TARGET/rootfs/overlay/etc/umtprd/umtprd.conf:/umtprd.conf:ro" \
	-v "$TARGET/rootfs/overlay/usr/local/sbin/flip-usb:/flip-usb:ro" -v "$TARGET/tests/adb-gadget-probe.c:/probe.c:ro" -v "$TARGET/tests/adb-gadget-inside.sh:/test.sh:ro" \
	vortex-v3-rootfs-test:"$snapshot" bash /test.sh
