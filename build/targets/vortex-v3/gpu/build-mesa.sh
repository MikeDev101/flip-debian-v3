#!/usr/bin/env bash
# Mesa for the graphics chip: Vulkan (pvr) and OpenGL ES through it (Zink), into its own prefix /opt/vortex-gpu, so the
# phone's own Mesa stays as it is.  build-mesa.sh [ARTIFACT_DIR]   needs sources.sh first
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
G=$(realpath "${1:-$HERE/../../../../artifacts/vortex-v3-gpu}")
JOBS=$(n=$(nproc); echo $((n > 2 ? n - 2 : 1)))
docker build -q -t vortex-gpu-mesa - < "$HERE/Dockerfile"
mkdir -p "$G/mesa-ge8100-build" "$G/out"
docker run --rm --network none -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$G:/g" vortex-gpu-mesa bash -euc "
cat > /tmp/cross <<C
[binaries]
c = 'aarch64-linux-gnu-gcc'
cpp = 'aarch64-linux-gnu-g++'
ar = 'aarch64-linux-gnu-ar'
strip = 'aarch64-linux-gnu-strip'
pkg-config = 'pkg-config'
[properties]
pkg_config_libdir = ['/usr/lib/aarch64-linux-gnu/pkgconfig', '/usr/share/pkgconfig']
[host_machine]
system = 'linux'
cpu_family = 'aarch64'
cpu = 'cortex-a53'
endian = 'little'
C
common='-Dbuildtype=release -Dplatforms= -Dglx=disabled -Dvideo-codecs= -Dtools= -Dvulkan-layers= --wrap-mode=nodownload'
# the shader compiler the driver's build needs, for this computer
[ -f /g/mesa-ge8100-build/host/build.ninja ] || meson setup /g/mesa-ge8100-build/host /g/src/mesa-ge8100 \$common --prefix=/g/mesa-ge8100-build/host-tools \
	-Dvulkan-drivers=imagination -Dgallium-drivers= -Degl=disabled -Dgbm=disabled -Dopengl=false -Dgles1=disabled -Dgles2=disabled \
	-Dllvm=enabled -Dmesa-clc=enabled -Dinstall-mesa-clc=true -Dprecomp-compiler=enabled -Dinstall-precomp-compiler=true
ninja -C /g/mesa-ge8100-build/host -j$JOBS install
export PATH=/g/mesa-ge8100-build/host-tools/bin:\$PATH
[ -f /g/mesa-ge8100-build/arm64/build.ninja ] || meson setup /g/mesa-ge8100-build/arm64 /g/src/mesa-ge8100 \$common --cross-file /tmp/cross --prefix=/opt/vortex-gpu --libdir=lib \
	-Dvulkan-drivers=imagination -Dgallium-drivers=zink -Degl=enabled -Dgbm=enabled -Dopengl=true -Dgles1=disabled \
	-Dgles2=enabled -Dglvnd=disabled -Dllvm=disabled -Dmesa-clc=system -Dprecomp-compiler=system -Dc_args=-mcpu=cortex-a53 -Dcpp_args=-mcpu=cortex-a53
ninja -C /g/mesa-ge8100-build/arm64 -j$JOBS
rm -rf /g/out/mesa && DESTDIR=/g/out/mesa meson install -C /g/mesa-ge8100-build/arm64 --no-rebuild --strip >/dev/null
"
find "$G/out/mesa" -name '*.so*' -o -name '*icd*.json' | sort
