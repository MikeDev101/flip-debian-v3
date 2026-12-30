#!/usr/bin/env bash
# Install the graphics chip's drivers on the phone:  vortex-gpu-install.sh install | remove | status
# Needs a kernel with vortex-v3-gpu.dtsi (#185); on an older one the drivers stay off. Only programs started with
# vortex-gpu-run use the chip. Nothing of Debian's is replaced: libraries go to /opt/vortex-gpu.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
G=${VORTEX_GPU:-$ROOT/artifacts/vortex-v3-gpu}
A=(adb -s "${VORTEX_SERIAL:-VORTEXV3-DIAG}")
F=$ROOT/build/targets/vortex-v3/gpu/rootfs
remove='PATH=$PATH:/usr/sbin; systemctl disable -q vortex-gpu.service 2>/dev/null; rm -rf /opt/vortex-gpu /lib/modules/*/updates/vortex-gpu /var/lib/vortex-gpu
	rm -f /lib/firmware/powervr/rogue_22.49.21.16_v1.fw /etc/modprobe.d/vortex-gpu.conf /etc/systemd/system/vortex-gpu.service \
		/usr/local/sbin/vortex-gpu-load /usr/local/bin/vortex-gpu-run
	rmdir /lib/firmware/powervr 2>/dev/null; depmod; systemctl daemon-reload'
case ${1:-} in
install)
	rel=$("${A[@]}" shell uname -r | tr -d '\r')
	T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
	install -d "$T/lib/modules/$rel/updates/vortex-gpu" "$T/opt"
	for m in drm_exec drm_gpuvm drm_shmem_helper gpu-sched powervr mt6739-gpu-power; do
		ko=$(find "$G/build/kernel-out/drivers" -name "$m.ko")
		[ "$(modinfo -F vermagic "$ko" | cut -d' ' -f1)" = "$rel" ] || { echo "$m does not match $rel" >&2; exit 1; }
		install -m 644 "$ko" "$T/lib/modules/$rel/updates/vortex-gpu/"
	done
	install -Dm 644 -t "$T/lib/firmware/powervr" "$G/firmware/rogue_22.49.21.16_v1.fw"
	cp -r "$G/out/mesa/opt/vortex-gpu" "$T/opt/"; rm -rf "$T/opt/vortex-gpu/include" "$T/opt/vortex-gpu/lib/pkgconfig"
	docker run --rm --network none vortex-gpu-mesa tar -C /usr/lib/aarch64-linux-gnu -chf - libvulkan.so.1 libdrm.so.2 | tar -C "$T/opt/vortex-gpu/lib" -xf -
	install -Dm 644 -t "$T/etc/modprobe.d" "$F/vortex-gpu.conf"
	install -Dm 644 -t "$T/etc/systemd/system" "$F/vortex-gpu.service"
	install -Dm 755 -t "$T/usr/local/sbin" "$F/vortex-gpu-load"
	install -Dm 755 -t "$T/usr/local/bin" "$F/vortex-gpu-run"
	(cd "$T" && find . -type f ! -name SHA256SUMS -exec sha256sum {} +) > "$T/opt/vortex-gpu/SHA256SUMS"
	tar -C "$T" --owner=0 --group=0 -cf "$T.tar" .; trap 'rm -rf "$T" "$T.tar"' EXIT
	"${A[@]}" push "$T.tar" /run/vortex-gpu.tar | tail -1
	# keep-directory-symlink: /lib is a link on Debian
	"${A[@]}" shell "$remove; set -e; tar -C / --warning=no-timestamp --keep-directory-symlink --no-overwrite-dir -xf /run/vortex-gpu.tar; rm /run/vortex-gpu.tar
		cd /; sha256sum --quiet -c /opt/vortex-gpu/SHA256SUMS; depmod; systemctl daemon-reload; systemctl enable -q vortex-gpu.service; sync
		echo 'installed; it starts with the next restart'" ;;
remove) "${A[@]}" shell "$remove; sync; echo 'removed; the loaded drivers go with the next restart'" ;;
status) "${A[@]}" shell 'systemctl is-active vortex-gpu; journalctl -b -u vortex-gpu --no-pager -o cat | tail -3; ls -l /dev/dri/renderD128
	cat /sys/devices/platform/13000000.gpu/power/runtime_status; ls /var/lib/vortex-gpu/loading 2>/dev/null; true' ;;
*) sed -n '2,4p' "$0"; exit 1 ;;
esac
