# Builds Mesa for the phone (arm64) on the PC; the runtime libraries are those of the phone's Debian release.
FROM debian:trixie
RUN dpkg --add-architecture arm64 && apt-get update -qq && apt-get install -y -qq --no-install-recommends \
	git ca-certificates meson ninja-build pkgconf bison flex glslang-tools make file \
	python3-mako python3-yaml python3-packaging gcc g++ \
	llvm-19-dev libclang-19-dev clang-19 libclang-cpp19-dev libllvmspirvlib-19-dev llvm-spirv-19 libclc-19 libclc-19-dev spirv-tools \
	libdrm-dev libexpat1-dev zlib1g-dev libzstd-dev libelf-dev libudev-dev \
	crossbuild-essential-arm64 \
	libdrm-dev:arm64 libexpat1-dev:arm64 zlib1g-dev:arm64 libzstd-dev:arm64 libudev-dev:arm64 \
	libvulkan-dev:arm64 libegl-dev:arm64 libgles-dev:arm64 libgbm-dev:arm64
