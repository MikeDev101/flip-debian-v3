#!/bin/sh
# The Terminal's three text sizes (build/gui/font_terminus.h): Terminus 6x12, 8x16 and 10x20 (OFL), from the
# rootfs's console-setup fonts (build/rootfs, after configure-rootfs.sh --packages). Shared by the GUI's Terminal and
# the recovery console. Run from the repository root.
set -eu
F=build/rootfs/usr/share/consolefonts
python3 tools/fonts/mkfont.py build/gui/font_terminus.h "$F/Uni2-Terminus12x6.psf.gz" "$F/Uni2-Terminus16.psf.gz" "$F/Uni2-Terminus20x10.psf.gz"
