# Status

Newest first. An entry says what changed and whether it was verified on the phone or on the computer only.

## 2027-01-01: the phone's own licence text was the original project's

- Found by the owner: Settings > About phone > Legal info said this project is under the MIT licence. The source here has said GPL
  version 3 since 2026-12-30, but `deploy-userspace.py` never sent the licence texts, so the phone kept the file of 2026-12-07.
  It sends them now.
- Legal info names the software added for this phone, with its licence texts (`tools/open-source/licences/`): the kernel, the Wi-Fi and
  Bluetooth modules, the graphics driver and its firmware, ADB, the browser's Wayland parts, the recovery's SSH server, fonts and
  icons. The texts of vvmd and uMTP-Responder, in the manifest but never sent, go to the phone too.
- The same old sentence is gone from the captures' sample text (1027, 1028), the phone test and about-phone.md.
- Installed on the phone 2027-01-01: the three files there are the same as the built ones. The page itself was not opened on the
  phone by a test; its captures are from the computer.

## 2026-12-31: releases by tag, their name in Settings, and a boot image without the phone's own

- The boot image needs no partition of a phone any more. `pack-boot.py` writes the header and an unsigned signature block, and
  `boot-loader.dts` is the small device tree the boot loader wants ([IMAGE.md](docs/platform/vortex-v3/IMAGE.md)).
  With `VORTEX_STOCK_BOOT` it packs as before, byte for byte.
- GitHub builds and tests the images only when a version is tagged (`v1.2.0`), or when started by hand.
- Settings > About phone > Software information has *Release*: the tag, or "Unreleased" with the commit.
- **On the computer only.** The phone's own boot loader program, run in an emulator, takes the image: header, overlay and
  AVB. No phone has started one (GAPS 110). The Settings row: `tests/test_about_phone.py`, `tests/test_release_name.py`, captures 913 and 914.

## 2026-12-31: a ringing alarm stays in front of the camera when the lid opens

- Found by the owner on the phone: rear camera on, an alarm rang, lid opened: the camera came over the alarm. With the Camera app underneath, going back to
  it also took the alarm's page away, which stops the alarm. Now an alarm, the timer or an emergency alert stays in front; a Camera app under it is
  shown when it closes, a camera begun on the rear screen is not opened. The owner's incoming call during the rear camera behaved.
- `tests/test_outer_keys.py` has the alarm with both starts (fails on the code before); the timer and the alert share the check and have no test of their own.
- **On the phone**, with made-up lid and key events and a real ringing alarm: camera begun on the rear screen (alarm in front; Stop leads to what was open
  before) and carried over from the Camera app (alarm in front; Stop leads back to the live camera). **Not tried there:** the timer, an emergency alert,
  and a phone lock.

## 2026-12-31: a camera put away on the rear screen leaves the Camera app too

- Found by the owner: Camera app open, lid closed, camera put away there, lid opened: the Camera app was back. Now it is left, for what was open before it; also
  after the rear view's 30 s. A call or an alarm still leaves the app as it was. With a phone lock over it, it goes once unlocked.
- `tests/test_outer_keys.py` has these cases. **On the phone**, with made-up lid and key events: the owner's steps with a song playing, the 30 s, and an
  untouched camera still going with the lid. **Not tried there:** with a phone lock (none is set), and a call or an alarm meanwhile.

## 2026-12-31: the camera in use goes with the lid

- The owner's wish: with the rear screen's camera on, opening the lid carries on in the Camera app; with the Camera app in front, closing the
  lid carries on on the rear screen. With a phone lock set, the Camera app comes after the unlock. ([rules](docs/ui/outer-display.md))
- `tests/test_outer_keys.py` has it both ways, put away before, left before, and locked. Nothing new is drawn, so no new captures.
- **On the phone**, with made-up lid and key events: Camera app to rear screen and back, rear screen first and then the Camera app, a photo in each, the lid
  closed while a photo was being saved (saved, and the view went on), and the lid moved five times quickly. **Not tried there:** the lid by hand, and
  with a phone lock (none is set; tested on the PC).

## 2026-12-30: the camera opens while a headset is connected and music plays

- The owner found the Camera page saying "Camera unavailable". The camera was fine; the interface listens to at most a fixed number of
  things at once (`PLATFORM_WATCHES`, 16), and all 16 were taken with a headset connected and a song playing: the headset work had
  added two. The camera got no place and nothing was logged. The browser, Terminal, pairing and received files ask the same table.
- The table has 64 places, and a full one is written to the journal. New: `tests/test_gui_events.py` (40 descriptors at once on the
  real ARM objects; fails with 16).
- **On the phone**, headset connected and a song playing: the Camera page shows its live picture, with 17 places taken.
  **Not tried there:** taking a photo, the camera with the lid closed, and the browser, Terminal and pairing in that state.

## 2026-12-30: the outer display shows the volume of what plays

- With the lid closed, a volume key that changes the volume of what plays shows it over the title for 3 s: a speaker, the
  step (0 to 15) and as many segments. The segments are those of the volume panel, now one part (`page_level_bar`).
- **On the phone, seen by the owner.** On the computer: the new case in `tools/ux/music/test_gui.py`, captures m60 and m61.
- Also confirmed by the owner on the phone: switching the sound during a call with a Bluetooth headset;
  ringing, answering and hanging up on the headset; the side keys' volume with the lid closed.
- **Not tested: a car.** The owner has none to try at the moment (2026-12-31); the check waits (GAPS 108).

## 2026-12-30: the images are built and tried on GitHub

- `build/targets/vortex-v3/build-boot.sh` builds the kernel from linux_vortex_v3 at a pinned commit, with the Wi-Fi and
  Bluetooth modules, and joins it with the recovery into the boot image. `fetch-inputs.sh` gets the public programs.
- `.github/workflows/vortex-v3.yml` builds the boot image and the root filesystem without anything of a phone, takes the
  boot image apart, and does a clean install in an emulator: recovery first, then Debian up to the interface's first
  setup page, with one restart. What it cannot prove: [IMAGE.md](docs/platform/vortex-v3/IMAGE.md), "The pipeline".
- **On the computer only.** Neither image has been on the phone (GAPS 110).
- The emulator's four failing checks were the test's fault, not the image's (GAPS 105).
- `adbd` is Debian's own 32-bit build when none is given; IMAGE.md called it arm64, which was wrong.
- `scripts/vortex-flash-boot.sh` takes the connected phone: it had one phone's serial number written in it.

## 2026-12-30: this repository starts

- The history begins with alltechdev's flip-debian at v0.1.2 (2026-11-29), followed by the Vortex V3 version in four steps.
  Kernel, stock files, private evidence and the agents' work logs were left out of every step; the detailed log up to this
  day stays in the original project.
- **Accepted by the owner on the phone:** voicemail and call blocking, sounds and the notification list, page slides at 60
  Hz, phone information, status bar icons, minimal mode, HD Calling.
- **On the phone, waiting for the owner's review:** links and received files, the side keys with the lid closed, the outer
  display ([list](docs/ui/review-2026-12-30-interface-update.md)); Bluetooth calls (heard on one
  headset, with music in stereo again after a call; both ends hear each other; cars are open); Settings in nine pages, its search not tried on the phone.
- Changed for this repository, on the computer only: the image is built from a ready boot image instead of building the
  kernel; the license files are at the root; the carriers' settings of the stock firmware are an input, not a file here.
- Known gaps: [docs/GAPS.md](docs/GAPS.md).
