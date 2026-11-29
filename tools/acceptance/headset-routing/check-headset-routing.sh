#!/bin/sh
# Read-only handset and synthetic-fixture acceptance check for 3.5mm headset
# routing, unplug policy, microphone source, hook-key evdev traces, and SAR.
#
#   check-headset-routing.sh [--root DIR] [--evdev-dump FILE] [--sar-state FILE]
#                            [--expect MODE] [--require-live]
#
# Exit status: number of FAIL findings (0 when every check passes or is TODO on
# absent host hardware), or 2 on invalid arguments. Never opens /dev/tty*,
# never dials, never plays audio, and never writes mixer or sysfs state.
set -eu
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec python3 -B -I "$DIR/check_headset.py" "$@"
