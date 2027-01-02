[![AI Assisted](https://www.aihonestybadge.com/badges/ai-assisted-small.svg)](https://www.aihonestybadge.com/ai-assisted-badge)

<img width="516" height="154" alt="flipian" src="https://github.com/user-attachments/assets/bca29ae2-2026-4f38-ac7c-dea2e2fec694" />

# Flipian: Debian for Flip Phones

Flipian is a project originally created by [ars18 (alltechdev)](https://github.com/alltechdev/) that aimed to bring a fully Linux-based, Debian-powered experience to the TCL Flip 2. This repository is the official continuation of that project—starting with support for the **Vortex V3**, with more compatible phones planned for the future.

Built on the foundation of [flip-debian](https://www.reddit.com/r/dumbphones/comments/1xz3qe6/tcl_flip_2_debian/), which include the user interface, apps, and core services (see [Credits](#credits)). The kernel lives in its own repository at [linux_vortex_v3](https://github.com/MikeDev101/linux_vortex_v3).

*Note: This is an independent community project and is not affiliated with or supported by Vortex, TCL, or MediaTek.*

***Flipian is not affiliated with Debian. Debian is a registered trademark owned by Software in the Public Interest, Inc.***

> [!WARNING]
> **Experimental Software:** Installing Flipian replaces your phone's operating system and carries the risk of bricking your device. **Emergency calls have not been tested:** Please do not rely on this phone for emergencies.

<table>
<tr>
<td><img src="screenshots/20261223-034030-vortex-menu-minimal-main.png" width="200" alt="Menu"></td>
<td><img src="screenshots/20261230-201720-vortex-settings-calls-main.png" width="200" alt="Call settings"></td>
<td><img src="screenshots/20261221-201900-vortex-radio-now-playing-main.png" width="200" alt="Internet radio"></td>
<td><img src="screenshots/20261229-212400-vortex-browser-now-playing-main.png" width="200" alt="Browser sound in Now playing"></td>
</tr>
</table>

Browse more [screenshots from the device](screenshots/README.md), or check out [every UI screen](docs/ui) in light and dark mode.

## Current Status

Tested on the **Vortex V3** as of December 30, 2026:

| Feature | Status |
|---|---|
| **Calls** | Working in and out over LTE and Wi-Fi with audio. Handoff from Wi-Fi to LTE currently drops the call. |
| **Texts** | SMS works with delivery reports. MMS (picture messages) is not yet verified on this device. |
| **Voicemail** | Visual voicemail and call blocking work (tested on T-Mobile US only). |
| **Call forwarding & waiting** | Status reads over LTE/Wi-Fi and call waiting toggles work. Modifying forwarding rules is untested (T-Mobile US only). |
| **Data, Wi-Fi & Hotspot** | Working. IPv6 over LTE hasn't been checked yet. |
| **USB** | File transfer and tethering work on Linux; Windows and macOS are untested. |
| **Bluetooth** | Pairing, audio playback, receiving files, and tethering (tested with an Android phone) work. Headset calls work both ways with ringing, answer/hang-up, and audio switching. Car systems are untested. |
| **Camera & Gallery** | Live preview and still photos work. No video recording yet. |
| **Audio apps** | Music player, internet radio, and voice recorder all work. |
| **Web browser** | Firefox runs with extension support, audio, and web notifications. |
| **Settings** | Nine pages work on-device; global settings search and the release name under *About phone* have only been tested in the desktop preview so far. |
| **Outer display (lid closed)** | Clock, media player with volume controls, camera preview, and accidental press protection for side keys. [Still needs a final check.](docs/ui/review-2026-12-30-interface-update.md) |
| **Minimal mode** | Hides and blocks internet-connected features. |
| **Emergency calls, alerts, SIM PIN, GPS** | Not yet tested on the Vortex V3. |
| **System sleep** | Not implemented yet, though CPU sleep states are active. |

For a deeper breakdown, check out [docs/FEATURES.md](docs/FEATURES.md) *(note: originally written for the TCL Flip 2, so its "verified" statuses don't apply directly here)*, the [Vortex V3 platform docs](docs/platform/vortex-v3/README.md), and our current [list of gaps](docs/GAPS.md).

## What's in This Repo

| Component | Location |
|---|---|
| UI interface (written in C using [LVGL](https://lvgl.io)) | `build/gui` |
| System services and helper scripts | `build/tools`, `build/rootfs-overlay`, `tools` |
| Vortex V3 Debian image, services, and recovery screens | `build/targets/vortex-v3` |
| Browser integration | `build/web` |
| UI design docs, mockups, and guidelines | `docs/ui` |
| Test suite | `tests`, `tools/test-all.sh` |

*(The TCL Flip 2 build scripts are still included because the two devices share this codebase, though you can't build Flip 2 images directly from here at this time.)*

### What's not included
- **The kernel:** Lives in [linux_vortex_v3](https://github.com/MikeDev101/linux_vortex_v3) alongside the Wi-Fi and Bluetooth modules. Running `build/targets/vortex-v3/build-boot.sh` automatically pulls it in and bundles it with recovery into a boot image.
- **Proprietary firmware & device data:** No stock files, calibration data, or vendor blobs are distributed here. You will need to pull these from your own device—see [the required inputs list](docs/platform/vortex-v3/IMAGE.md#inputs).

## Building

Head over to [docs/platform/vortex-v3/IMAGE.md](docs/platform/vortex-v3/IMAGE.md) for the full list of required inputs, build steps, and installation instructions. Tagged releases automatically [build both images and run a clean-install test in an emulator](.github/workflows/vortex-v3.yml) via GitHub Actions.

If you just want to build and preview the UI on your computer:

```sh
build/gui/fetch-lvgl.sh
make -C build/gui
tools/ui-preview.sh
```

## Credits

| Contribution | Author |
|---|---|
| [flip-debian](https://www.reddit.com/r/dumbphones/comments/1xz3qe6/tcl_flip_2_debian/): The original UI, components, apps, services, tests, and docs this repo builds upon | The flipian authors: [u/rebzera](https://www.reddit.com/user/rebzera) on Reddit, [alltechdev](https://github.com/alltechdev) on GitHub |
| The Vortex V3 port: Image build, modem, calling, Bluetooth, camera, browser, and ongoing development | [MikeDev101](https://github.com/MikeDev101) |

See [NOTICE](NOTICE) for third-party attributions and components downloaded during the build.

## License

Copyright (c) 2026 the flipian authors (original project) and MikeDev101 (Vortex V3 continuation).

Licensed under the **GNU General Public License v3.0** ([LICENSE](LICENSE)). This continuation and its license are published with permission from the creator of `flip-debian` (documented in [NOTICE](NOTICE)). Third-party assets retain their original licenses.
