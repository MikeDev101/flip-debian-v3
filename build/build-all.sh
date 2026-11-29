#!/bin/bash
# Rebuild everything that goes onto the phone:
#   rootfs packages, flipterm, tools, Bluetooth modules -> rootfs (configure) -> out/rootfs-1g.ext4,
#   stage 1's bring-up root (rootfs-bringup) -> out/rootfs-432m.ext4, out/flip-{boot,rescue}.img
# Needs sudo and the stock inputs (dump/, stock/); makes build/rootfs first when there is none (bootstrap-rootfs.sh).
set -euo pipefail
cd "$(dirname "$0")"
SUDO=(sudo -A --preserve-env=FLIP_ROOT_AUTHORIZED_KEYS,FLIP_NO_REMOTE_ACCESS)
[ -e rootfs ] || "${SUDO[@]}" ./bootstrap-rootfs.sh rootfs | tail -1
"${SUDO[@]}" ./configure-rootfs.sh --packages rootfs | tail -1     # flipterm needs libvterm-dev and its font
make -s -C flipterm
[ -s busybox.static ] || ./fetch-busybox.sh
mkdir -p ../kbuild-bt; ./build-bt-modules.sh > ../kbuild-bt/build.log 2>&1 || { tail -20 ../kbuild-bt/build.log; exit 1; }
../tools/build-media.sh
./build-native.sh tools        # the interface and the one-command tools (also run by flip-deploy.sh)
# A complete runtime is refreshed in place by the HAL extractors; a missing or partial one is extracted again from
# scratch (the extractor runs those itself, into a stage that replaces android-rt only once it is complete).
# configure-rootfs.sh checks the result again before it is packaged.
# (the refresh reads the stock vendor and system partitions cut out of the super, stock/{vendor,system}/*.img: no
# tracked step leaves them, so without them it is the whole extraction, which makes its own: without them a
# clone's second build stops at a missing /bin/thermal)
if [ -s ../stock/vendor/vendor.img ] && [ -s ../stock/system/system.img ] &&
   python3 -I ../tools/platform/android-rt/android-rt-check.py --extracted android-rt; then
	../tools/extract-stock-audio.py
	../tools/extract-stock-thermal.py
	python3 ../tools/extract-stock-camera.py
else
	./extract-android-rt.sh
fi
./build-native.sh runtime      # the libraries built against the runtime's bionic
"${SUDO[@]}" ./configure-rootfs.sh rootfs | tail -1
sudo -A ./bringup-rootfs.sh rootfs rootfs-bringup | tail -1    # stage 1's root: the manifest's base and bringup lines
./make-images.sh rootfs rootfs-bringup
