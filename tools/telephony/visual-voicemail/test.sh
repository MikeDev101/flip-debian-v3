#!/bin/sh
# Tests vvmd as this phone has it (tests/test_vvmd.py) in a container: nothing is installed on this computer.
#   test.sh [SOURCE_FOLDER]     where vvmd's source is kept between runs
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "${1:-/tmp/vvmd-source}"; SOURCE=$(realpath "${1:-/tmp/vvmd-source}")
docker build -q -t flip-vvmd-test - < "$HERE/Dockerfile" >/dev/null
docker run --rm --add-host vvm.test:127.0.0.1 -v "$HERE:/src:ro" -v "$HERE/../../..:/repo:ro" -v "$SOURCE:/source" flip-vvmd-test sh -euc \
	'/src/build.sh /source /built gcc && exec python3 -B /src/tests/test_vvmd.py /built/vvmd'
