#!/usr/bin/env bash
# Fetch the graphics chip's sources, pinned:  sources.sh [DIR]   (default artifacts/vortex-v3-gpu/src)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../../../.." && pwd)
SRC=${1:-$ROOT/artifacts/vortex-v3-gpu/src}
# project, commit, folder
fetch() {
	[ -d "$SRC/$3/.git" ] || git init -q "$SRC/$3"
	git -C "$SRC/$3" fetch -q --depth 1 "$1" "$2"
	git -C "$SRC/$3" checkout -q --detach FETCH_HEAD
}
mkdir -p "$SRC"
fetch https://github.com/phhusson/Imagination_Rogue.git 92d41edcce498ae711c9666108ffba1cefc4a41d rogue
# Mesa with the author's work for this chip: upstream lays out the tiles of a newer variant, and drawing hangs.
fetch https://github.com/phhusson/mesa.git 6adc0991e2a9b86693731383cb1aef4800cd16a3 mesa-ge8100
# Keeps the memory of a finished frame for the next one: 4.5 to 2.7 ms of processor time a frame.
git -C "$SRC/mesa-ge8100" checkout -q -- . && git -C "$SRC/mesa-ge8100" apply "$(realpath "$(dirname "$0")")/mesa-reuse-memory.patch"
fetch https://github.com/NoBlobs/testGpuFwVulkan.git f58181f200f6b64ee0f283b6b3c00c8b8394384e testGpuFwVulkan
