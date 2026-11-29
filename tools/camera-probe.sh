#!/bin/bash
# Bounded development capture, with private artifacts and owned-service cleanup.
set -euo pipefail
cd "$(dirname "$(dirname "$(realpath "$0")")")"
source tools/flip-lib.sh
frames=${1:-24}
mode=${2:-preview}
[[ $frames =~ ^[0-9]+$ ]] && (( frames >= 1 && frames <= 60 )) || {
    echo 'Usage: tools/camera-probe.sh [frames: 1..60] [preview|jpeg]' >&2; exit 2;
}
[[ $mode == preview || $mode == jpeg ]] || { echo 'Expected preview or jpeg' >&2; exit 2; }
tools/build-stock-camera.sh
mkdir -p build/logs/camera
stamp=$(date +%s%N)
artifact="build/logs/camera/probe-$stamp"
rsync -rlpt --chmod=F644 -e "ssh ${FLIP_SSH_OPTS[*]}" \
    build/tools/libflip-camera-probe.so root@${FLIP_IP}:/usr/local/lib/flip/
if flip_ssh /bin/sh -s -- "$frames" "$stamp" "$mode" >"$artifact.log" 2>&1 <<'REMOTE'
umask 077
frames=$1; stamp=$2; mode=$3; camera_pids=''
cleanup() {
    test -n "$camera_pids" || return 0
    for pid in $camera_pids; do kill -TERM "$pid" 2>/dev/null || :; done
    sleep 1
    for pid in $camera_pids; do kill -KILL "$pid" 2>/dev/null || :; done
    for pid in $camera_pids; do wait "$pid" 2>/dev/null || :; done
}
trap cleanup EXIT
trap 'exit 143' HUP INT TERM
for service in /vendor/bin/hw/android.hardware.graphics.allocator@4.0-service-mediatek /vendor/bin/hw/vendor.mediatek.hardware.mtkpower@1.0-service; do
    if pgrep -f "^$service\$" >/dev/null; then echo 'Camera support service already in use' >&2; exit 2; fi
done
for service in /vendor/bin/hw/android.hardware.graphics.allocator@4.0-service-mediatek /vendor/bin/hw/vendor.mediatek.hardware.mtkpower@1.0-service; do
    env LD_PRELOAD=libpropshim.so:/apex/com.android.vndk.current/lib/libutils.so \
        LD_LIBRARY_PATH=/vendor/lib:/apex/com.android.vndk.current/lib:/system/lib \
        android-shim --log-exec "$service" >/dev/null 2>&1 &
    camera_pids="$camera_pids $!"
done
sleep 1
if [ "$mode" = jpeg ]; then export FLIP_CAMERA_JPEG="/run/flip-camera-$stamp.jpg"; fi
timeout -k 2 60 env FLIP_CAMERA_SESSION=1 FLIP_CAMERA_CONFIG=1 FLIP_CAMERA_BUFFERS=1 \
    FLIP_CAMERA_FRAMES="$frames" FLIP_CAMERA_FRAME="/run/flip-camera-$stamp.pgm" \
    FLIP_CAMERA_COLOR="/run/flip-camera-$stamp.ppm" \
    LD_PRELOAD=libpropshim.so:/apex/com.android.vndk.current/lib/libutils.so:/usr/local/lib/flip/libflip-camera-probe.so \
    LD_LIBRARY_PATH=/vendor/lib:/apex/com.android.vndk.current/lib:/system/lib /vendor/bin/wmt_loader
result=$?
printf 'probe exit %s\n' "$result"
exit "$result"
REMOTE
then
    rsync -rlpt -e "ssh ${FLIP_SSH_OPTS[*]}" \
        root@${FLIP_IP}:/run/flip-camera-$stamp.pgm "$artifact.pgm"
    flip_ssh "rm -f /run/flip-camera-$stamp.pgm"
    printf 'Private capture: %s.pgm\nPrivate log: %s.log\n' "$artifact" "$artifact"
    rsync -rlpt -e "ssh ${FLIP_SSH_OPTS[*]}" \
        root@${FLIP_IP}:/run/flip-camera-$stamp.ppm "$artifact.ppm"
    flip_ssh "rm -f /run/flip-camera-$stamp.ppm"
    if [[ $mode == jpeg ]]; then
        rsync -rlpt -e "ssh ${FLIP_SSH_OPTS[*]}" \
            root@${FLIP_IP}:/run/flip-camera-$stamp.jpg "$artifact.jpg"
        flip_ssh "rm -f /run/flip-camera-$stamp.jpg"
        printf 'Private JPEG: %s.jpg\n' "$artifact"
    fi
else
    result=$?
    printf 'Camera check failed (%s); private log: %s.log\n' "$result" "$artifact" >&2
    exit "$result"
fi
