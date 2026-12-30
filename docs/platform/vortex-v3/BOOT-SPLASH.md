# Debian boot splash — Kernel #155 checkpoint, 2026-12-17

Codex resumed Claude's unfinished splash changes from main repository HEAD
0086529b. The three supplied handoffs describe separate platform and modem
workstreams. Their suggested future actions were reviewed as context; this
checkpoint performs the most recent unfinished splash task without restoring
4.14, merging the charging branch or starting the modem.

The existing Debian logo, fonts, animation and framebuffer renderer are reused.
The Vortex build uses the shared DRM backend and links statically, like the UI:
the installed image has no shared libdrm. There are no new GUI layout changes.
The partial, unused native_drm_release API was removed after inspection.

The splash service starts during sysinit after udev coldplug is triggered. It
waits up to three seconds for either DRM card's 240×320 mode, draws, then sends
systemd READY=1. The UI's ExecStartPre sends SIGUSR1 and waits for the splash to
close its DRM file descriptor. This allows the unprivileged UI to acquire DRM
master. A slow handover is reported without forcibly killing the splash.

The kernel's fbcon client restores the console when the splash closes. This
means text may briefly appear before the UI's first frame. A reviewed CLOSEFB
experiment could not retain the picture across fbcon restoration and was
removed; this implementation makes no flicker-free transition claim. Console
boot arguments and fonts remain unchanged. Normal timeout is 60 seconds;
service startup is bounded to eight seconds and stop to two seconds. Rescue,
emergency and shutdown services conflict with the splash.

## Reproduce the build and temporary acceptance

Use the existing rootfs build container (prepared by build-rootfs.sh). From the
repository root:

```sh
out="$PWD/artifacts/vortex-v3-splash-20261217"
mkdir -p "$out"
docker run --rm -v "$PWD:/src:ro" -v "$out:/out" -w /src \
  vortex-v3-rootfs:20261201T000000Z sh -ec '
  aarch64-linux-gnu-gcc -static -Os -s -Wall -Wextra -Werror -DNATIVE_DRM \
    -I/usr/include/libdrm -o /out/flip-bootanim \
    build/tools/flip-bootanim.c build/gui/native_drm.c -ldrm
  aarch64-linux-gnu-gcc -static -Os -s -Wall -Wextra -Werror \
    -I/usr/include/libdrm -o /out/drm-snapshot \
    build/targets/vortex-v3/tests/drm-snapshot.c -ldrm'
python3 -u build/targets/vortex-v3/tests/test-splash.py "$out" "$out/evidence"
```

The test refuses battery levels ≤30%, conflicting temporary files and competing
runtime service overrides. It temporarily stops the UI, stages programs and
services under /run, captures only the synthetic splash, exercises handover,
checks console restoration, timeout and SIGTERM cleanup, and restores the
installed UI/services in finally. It does not flash or reboot. The screenshot
reader requires root and reads current XRGB8888 scanout without requesting DRM master;
never use it to publish screens containing private data.

## Evidence and remaining limits

On-phone acceptance passed on #155, with the installed UI restored and no failed
units afterwards. Battery went from 73% to 78% with automatic charging active;
no charging safeguards or parameters were changed. Boot image SHA-256 remains
`e20ae9e70f92510fcc175c4b52f8f40c88024b48626c8dd56457aecdff4f482d`.
The tested static splash SHA-256 is
`b45bd81094c541481317bd7ecfe7ebfebe62b212cc04db361d02ef1db4a3653c`.
Local detailed evidence is under artifacts/vortex-v3-splash-20261217/evidence/.

![Actual phone scanout](../../../screenshots/20261217-144114-vortex-debian-splash-main.png)

Host checks: framebuffer and DRM builds pass -Wall -Wextra -Werror; original
framebuffer frames 0 and 1 match HEAD byte for byte; duplicate/UI checks pass.
TCL hardware has not been retested. No changes remain in native_drm.c/.h.

Persistent installation and a full cold boot are still pending. The rootfs
manifest, compile script and service files now include the splash, but no new
rootfs image was built or installed. Before calling boot integration complete:

1. Install through a tracked deployment/build path after resolving the handoff's
   request for owner approval of the next installation/flash; retain #155 and backups.
2. Check real cold boot from console through splash to usable UI, with both lids.
3. Check startup with missing/busy DRM, UI startup failure, timeout and actual
   emergency/rescue entry; serial console and recovery must remain available.
4. Confirm no failed units, clocks/fonts, charge safety and the original target.

Recharge after full, real host sleep, Bluetooth pairing/audio/suspend and modem
bring-up remain separate outstanding work. charging/hang-backstops was retained;
git cherry reports six unique commits, not proof they need merging into #155.
