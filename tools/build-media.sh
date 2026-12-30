#!/bin/bash
# On-demand media codecs only: no GUI toolkit, device capture or daemon.
#   build-media.sh                       the TCL phones' armhf flip-ffmpeg, in build/tools
#   build-media.sh arm64 OUT WORK        the Vortex V3's arm64 ones (its rootfs build container: zlib1g-dev:arm64
#                                        and libgnutls28-dev:arm64 installed, the checkout read-only), written to
#                                        OUT; downloads and the build trees in WORK
# Two programs of one source, so that the one that reads the phone's files has no network in it:
#   flip-ffmpeg        files, handed to it as open descriptors: video, pictures and sound; static, no network
#   flip-ffmpeg-live   internet radio (arm64): sound only, over http and https, HLS lists included. Debian's GnuTLS
#                      checks the certificates: on by default here, because the HLS reader passes no such option on
set -euo pipefail
ROOT=$(dirname "$(dirname "$(realpath "$0")")")
VERSION=7.1.5
TARGET=${1:-armhf}
case $TARGET in
armhf) OUT="$ROOT/build/tools" WORK="$ROOT/build/logs/media" DL="$ROOT/build/dl" PREFIX=arm-linux-gnueabihf- ARCH=arm ;;
arm64) OUT=$2 WORK=$3 DL=$3 PREFIX=aarch64-linux-gnu- ARCH=aarch64 ;;
*) echo "usage: build-media.sh [arm64 OUT WORK]" >&2; exit 2 ;;
esac
ARCHIVE="$DL/ffmpeg-$VERSION.tar.xz"
mkdir -p "$DL" "$WORK" "$OUT"
LINK="-static"
if [ "$TARGET" = armhf ]; then
    ZLIB="$WORK/zlib-armhf"
    ZLIB_DEB="$DL/zlib-armhf.deb"
    if [ ! -f "$ZLIB_DEB" ]; then
        curl -fL --retry 5 --retry-delay 3 --retry-all-errors 'https://snapshot.debian.org/archive/debian-security/20261121T000000Z/pool/updates/main/z/zlib/zlib1g-dev_1.3.dfsg+really1.3.1-1+deb13u1_armhf.deb' -o "$ZLIB_DEB"
    fi
    printf '%s  %s\n' 7c7484ebf3081c860b7993b3617b06e7e36bd6efc6fff81c63051e7b2b5558fa "$ZLIB_DEB" | sha256sum -c -
    mkdir -p "$ZLIB"
    dpkg-deb -x "$ZLIB_DEB" "$ZLIB"
    # zlib by a path relative to the source (../zlib-armhf, next to it): FFmpeg keeps its configure line in the
    # binary, so an absolute one made the program depend on where the checkout is (found 2026-11-28 comparing builds)
    LINK="-static -L../zlib-armhf/usr/lib/arm-linux-gnueabihf"
fi
if [ ! -f "$ARCHIVE" ]; then
    curl -fL --retry 5 --retry-delay 3 --retry-all-errors "https://ffmpeg.org/releases/ffmpeg-$VERSION.tar.xz" -o "$ARCHIVE"
fi
printf '%s  %s\n' de668509caf9e35e3cd162473441fdb29538c6d96ed080292b3cf9e6fc5d558f "$ARCHIVE" | sha256sum -c -

# Sound formats both programs know: what people's music and stations come in.
SOUND_DEMUXERS=aac,ac3,asf,eac3,flac,loas,matroska,mov,mp3,mpegts,ogg,wav
SOUND_DECODERS=aac,aac_latm,ac3,eac3,flac,mp1float,mp2float,mp3float,opus,vorbis,speex,wmav1,wmav2,wmapro,wmalossless,wmavoice,alac,pcm_s16le,pcm_s16be,pcm_s24le,pcm_s24be,pcm_s32le,pcm_s32be,pcm_f32le,pcm_f32be,pcm_f64le,pcm_f64be,pcm_u8,pcm_s8,pcm_alaw,pcm_mulaw,pcm_bluray,pcm_dvd
SOUND_PARSERS=aac,aac_latm,ac3,flac,mpegaudio,opus,vorbis

# program NAME CONFIGURE-OPTION...: its own source tree, configured again when the options change
program() {
    local name=$1 source="$WORK/ffmpeg-$VERSION-$TARGET-$1"; shift
    if [ ! -d "$source" ]; then
        rm -rf "$source.new"; mkdir "$source.new"
        tar -xf "$ARCHIVE" -C "$source.new" --strip-components=1
        # see flip-ffmpeg-live above; the pattern must be there, or nothing would check a station's certificate
        grep -q '"tls_verify",.*{ .i64 = 0 }' "$source.new/libavformat/tls.h"
        sed -i '/"tls_verify",/s/{ .i64 = 0 }/{ .i64 = 1 }/' "$source.new/libavformat/tls.h"
        mv "$source.new" "$source"
    fi
    cd "$source"
    set -- --arch=$ARCH --cpu=cortex-a53 --cross-prefix=$PREFIX \
        --enable-cross-compile --target-os=linux --disable-everything --disable-autodetect \
        --disable-doc --disable-debug --disable-ffplay --disable-ffprobe \
        --enable-ffmpeg --enable-small --enable-static --disable-shared "$@"
    if [ "$(cat flip-config 2>/dev/null || true)" != "$*" ]; then
        ./configure "$@"
        printf '%s\n' "$*" > flip-config
    fi
    make -s -j"${FLIP_BUILD_JOBS:-8}" ffmpeg
    install -m0755 ffmpeg "$OUT/$name"
    "${PREFIX}strip" "$OUT/$name"
    ls -lh "$OUT/$name"
}

program flip-ffmpeg --disable-network --extra-ldflags="$LINK" --extra-cflags="-I../zlib-armhf/usr/include" \
    --pkg-config=false --enable-zlib \
    --enable-protocol=file,pipe,fd \
    --enable-demuxer=$SOUND_DEMUXERS,avi,amr,image2,gif,image_jpeg_pipe,image_png_pipe,image_bmp_pipe,aiff,ape,au,caf,dsf,dts,mpc,mpc8,tak,tta,w64,wv \
    --enable-muxer=mp4,wav,image2,rawvideo,adts \
    --enable-decoder=$SOUND_DECODERS,h264,hevc,mpeg4,h263,vp8,vp9,mjpeg,png,gif,bmp,amrnb,amrwb,ape,dca,dsd_lsbf,dsd_msbf,dsd_lsbf_planar,dsd_msbf_planar,mpc7,mpc8,tak,tta,wavpack,adpcm_ima_wav,adpcm_ima_qt,adpcm_ms,gsm_ms \
    --enable-encoder=aac,mjpeg,mpeg4,pcm_s16le,rawvideo \
    --enable-parser=$SOUND_PARSERS,h264,hevc,mpeg4video,h263,vp8,vp9,mjpeg,amr,dca,tak \
    --enable-filter=scale,crop,format,fps,aresample,aformat,anull,null,asetpts,setpts,pad,trim,atrim,afade \
    --enable-swscale --enable-swresample --enable-avcodec --enable-avformat --enable-avfilter
[ "$TARGET" = arm64 ] || exit 0
export PKG_CONFIG_LIBDIR=/usr/lib/aarch64-linux-gnu/pkgconfig:/usr/share/pkgconfig
program flip-ffmpeg-live --enable-network --enable-gnutls --pkg-config=pkg-config \
    --enable-protocol=http,https,tls,tcp,crypto,pipe \
    --enable-demuxer=$SOUND_DEMUXERS,hls \
    --enable-muxer=rawvideo \
    --enable-decoder=$SOUND_DECODERS \
    --enable-encoder=pcm_s16le \
    --enable-parser=$SOUND_PARSERS \
    --enable-filter=aresample,aformat,anull,atrim \
    --enable-swresample --enable-avcodec --enable-avformat --enable-avfilter
