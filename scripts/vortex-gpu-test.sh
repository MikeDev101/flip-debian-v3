#!/usr/bin/env bash
# Try the graphics chip on a phone running a kernel with vortex-v3-gpu.dtsi (#185). Everything goes to /run/vortex-gpu
# (memory), so a restart clears it.   vortex-gpu-test.sh push | power [source=2] | driver | run ARGS... | gl [FRAMES]
# FW=try uses the test build in firmware/try (build-firmware.sh).
# The kernel log is copied to ARTIFACT_DIR/phone-dmesg.log while a stage runs, in case the phone freezes.
# The driver calls itself "broken" on every chip that has not passed the Vulkan certification; the switch in "run" accepts that.
set -euo pipefail
G=${VORTEX_GPU:-$(cd "$(dirname "$0")/.." && pwd)/artifacts/vortex-v3-gpu}
A=(adb -s "${VORTEX_SERIAL:-VORTEXV3-DIAG}")
R=/run/vortex-gpu
KO=$G/build/kernel-out
stage() {
	"${A[@]}" shell 'dmesg -w' >> "$G/phone-dmesg.log" & local log=$!
	sleep 1
	timeout "${LIMIT:-60}" "${A[@]}" shell "$1" || echo "stage ended with $?"
	sleep 2; kill $log 2>/dev/null || true
	timeout 10 "${A[@]}" shell 'echo "phone answers, battery $(cat /sys/class/power_supply/battery/temp) (tenths of a degree)"' || echo "THE PHONE DOES NOT ANSWER"
}
case ${1:-} in
push)
	T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
	mkdir -p "$T/ko" "$T/fw/powervr" "$T/lib"
	for m in drm_exec drm_gpuvm drm_shmem_helper gpu-sched powervr mt6739-gpu-power; do cp "$(find "$KO/drivers" -name "$m.ko")" "$T/ko/"; done
	cp "$G/firmware/${FW:+$FW/}rogue_22.49.21.16_v1.fw" "$T/fw/powervr/"
	cp "$G"/out/tests/{testGpuFwVulkan,gl-menu} "$T/"
	cp -r "$G/out/mesa/opt/vortex-gpu" "$T/mesa"
	sed -i "s|/opt/vortex-gpu|$R/mesa|" "$T"/mesa/share/vulkan/icd.d/*.json
	docker run --rm --network none vortex-gpu-mesa tar -C /usr/lib/aarch64-linux-gnu -chf - libvulkan.so.1 libdrm.so.2 | tar -C "$T/lib" -xf -
	"${A[@]}" shell "mkdir -p $R"; "${A[@]}" push "$T/." "$R/" | tail -1 ;;
power) stage "sync; insmod $R/ko/mt6739-gpu-power.ko ${2:-} && echo loaded; cat /sys/kernel/debug/pm_genpd/pm_genpd_summary" ;;
driver) stage "sync; echo -n $R/fw > /sys/module/firmware_class/parameters/path
	for m in drm_exec drm_gpuvm drm_shmem_helper gpu-sched powervr; do insmod $R/ko/\$m.ko || exit 1; done; echo loaded
	ls /dev/dri; cat /sys/kernel/debug/pm_genpd/pm_genpd_summary" ;;
run|gl) p=testGpuFwVulkan; [ "$1" = gl ] && p=gl-menu; shift; stage "cd $R; export LD_LIBRARY_PATH=$R/lib:$R/mesa/lib VK_DRIVER_FILES=\$(ls $R/mesa/share/vulkan/icd.d/*.json) HOME=$R PVR_I_WANT_A_BROKEN_VULKAN_DRIVER=1; MESA_LOADER_DRIVER_OVERRIDE=zink ./$p $*" ;;
*) sed -n '2,5p' "$0"; exit 1 ;;
esac
