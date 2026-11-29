#!/bin/bash
# On-demand media codecs only: no network, GUI toolkit, device capture or daemon.
set -euo pipefail
ROOT=$(dirname "$(dirname "$(realpath "$0")")")
VERSION=7.1.5
ARCHIVE="$ROOT/build/dl/ffmpeg-$VERSION.tar.xz"
SOURCE="$ROOT/build/logs/media/ffmpeg-$VERSION"
mkdir -p "$(dirname "$ARCHIVE")" "$(dirname "$SOURCE")" "$ROOT/build/tools"
ZLIB="$ROOT/build/logs/media/zlib-armhf"
ZLIB_DEB="$ROOT/build/dl/zlib-armhf.deb"
if [ ! -f "$ZLIB_DEB" ]; then
    curl -fL --retry 5 --retry-delay 3 --retry-all-errors 'https://snapshot.debian.org/archive/debian-security/20261121T000000Z/pool/updates/main/z/zlib/zlib1g-dev_1.3.dfsg+really1.3.1-1+deb13u1_armhf.deb' -o "$ZLIB_DEB"
fi
printf '%s  %s\n' 7c7484ebf3081c860b7993b3617b06e7e36bd6efc6fff81c63051e7b2b5558fa "$ZLIB_DEB" | sha256sum -c -
mkdir -p "$ZLIB"
dpkg-deb -x "$ZLIB_DEB" "$ZLIB"
if [ ! -f "$ARCHIVE" ]; then
    curl -fL --retry 5 --retry-delay 3 --retry-all-errors "https://ffmpeg.org/releases/ffmpeg-$VERSION.tar.xz" -o "$ARCHIVE"
fi
printf '%s  %s\n' de668509caf9e35e3cd162473441fdb29538c6d96ed080292b3cf9e6fc5d558f "$ARCHIVE" | sha256sum -c -
if [ ! -d "$SOURCE" ]; then tar -xf "$ARCHIVE" -C "$(dirname "$SOURCE")"; fi
cd "$SOURCE"
# zlib by a path relative to the source (../zlib-armhf, next to it): FFmpeg keeps its configure line in the binary,
# so an absolute one made the program depend on where the checkout is (found 2026-11-28 comparing two builds)
if [ "$(cat flip-config-revision 2>/dev/null || true)" != 5 ]; then
    ./configure --arch=arm --cpu=cortex-a53 --cross-prefix=arm-linux-gnueabihf- \
        --enable-cross-compile --target-os=linux --disable-everything --disable-autodetect \
        --disable-doc --disable-debug --disable-network --disable-ffplay --disable-ffprobe \
        --enable-ffmpeg --enable-small --enable-static --disable-shared \
        --extra-ldflags="-static -L../zlib-armhf/usr/lib/arm-linux-gnueabihf" --extra-cflags="-I../zlib-armhf/usr/include" \
        --pkg-config=false --enable-zlib \
        --enable-protocol=file,pipe,fd --enable-demuxer=mov,matroska,avi,amr,aac,mp3,wav,ogg,image2,gif,image_jpeg_pipe,image_png_pipe,image_bmp_pipe \
        --enable-muxer=mp4,wav,image2,rawvideo,adts \
        --enable-decoder=h264,hevc,mpeg4,h263,vp8,vp9,mjpeg,png,gif,bmp,aac,amrnb,amrwb,mp3float,opus,vorbis,flac,pcm_s16le \
        --enable-encoder=aac,mjpeg,mpeg4,pcm_s16le,rawvideo \
        --enable-parser=h264,hevc,mpeg4video,h263,vp8,vp9,mjpeg,aac,amr,mpga,opus,vorbis \
        --enable-filter=scale,crop,format,fps,aresample,anull,null,asetpts,setpts,pad,trim,atrim \
        --enable-swscale --enable-swresample --enable-avcodec --enable-avformat --enable-avfilter
    echo 5 > flip-config-revision
fi
make -s -j"${FLIP_BUILD_JOBS:-8}" ffmpeg
install -m0755 ffmpeg "$ROOT/build/tools/flip-ffmpeg"
arm-linux-gnueabihf-strip "$ROOT/build/tools/flip-ffmpeg"
ls -lh "$ROOT/build/tools/flip-ffmpeg"
