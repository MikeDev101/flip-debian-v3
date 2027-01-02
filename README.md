[![AI Assisted](https://www.aihonestybadge.com/badges/ai-assisted-small.svg)](https://www.aihonestybadge.com/ai-assisted-badge)

<img width="516" height="154" alt="flipian" src="https://github.com/user-attachments/assets/bca29ae2-2026-4f38-ac7c-dea2e2fec694" />

# Flipian (Debian for Flip Phones) on the Vortex V3

Debian 13 as the system of a flip phone, the Vortex V3 (MediaTek MT6739), with an interface made for its keypad: calls,
messages, contacts, camera, music, browser and settings. No Android runs on it.

It is built on **[flip-debian](https://github.com/alltechdev/flip-debian)**, the original project for the TCL Flip 2. The
interface, its components and most of its apps and services come from there; see [Credits](#credits).
The kernel has its own repository, [linux_vortex_v3](https://github.com/MikeDev101/linux_vortex_v3).

This is an independent project. It is not made or supported by Vortex, TCL or MediaTek.

> [!WARNING]
> Experimental. Installing it replaces what is on the phone, and can leave it unusable. Emergency calls have not been
> tried: do not rely on this phone for them.

<table>
<tr>
<td><img src="screenshots/20261223-034030-vortex-menu-minimal-main.png" width="200" alt="Menu"></td>
<td><img src="screenshots/20261230-201720-vortex-settings-calls-main.png" width="200" alt="Call settings"></td>
<td><img src="screenshots/20261221-201900-vortex-radio-now-playing-main.png" width="200" alt="Internet radio"></td>
<td><img src="screenshots/20261229-212400-vortex-browser-now-playing-main.png" width="200" alt="Browser sound in Now playing"></td>
</tr>
</table>

More [captures from the phone](screenshots/README.md), and [every screen](docs/ui) in light and dark.

## What works

On the Vortex V3, 2026-12-30:

| Area | State |
|---|---|
| Calls | In and out over LTE and Wi-Fi, with audio. A call that moves from Wi-Fi to LTE is dropped |
| Texts | Sent and received, with delivery reports. Picture messages are not proven on this phone |
| Voicemail | Visual voicemail and call blocking, tried with T-Mobile US only |
| Call forwarding and waiting | Read over LTE and Wi-Fi; call waiting switched. Changing a forwarding is not tried. T-Mobile US only |
| Mobile data, Wi-Fi, hotspot | Work; IPv6 over LTE is not checked |
| USB | File transfer and tethering with a Linux computer; Windows and macOS not tried |
| Bluetooth | Pairing, music, receiving files and tethering (one Android phone) work. Calls work both ways on one headset, with ringing, answering, hanging up and switching the sound during a call. Cars are not tested |
| Camera and Gallery | Photos and live preview; no video recording |
| Music, internet radio, recorder | Work |
| Web browser | Firefox with extensions, sound and website notifications |
| Settings | Nine pages, on the phone; the search over all of them, and the release's name under About phone, are tried on the computer only |
| Outer display, lid closed | Clock, player with its volume, camera, and side keys that do nothing by accident. [Still to be checked](docs/ui/review-2026-12-30-interface-update.md) |
| Minimal mode | Hides and blocks the internet features |
| Emergency calls and alerts, SIM PIN, GPS | Not tried on this phone |
| System sleep | Not done; processor sleep states work |

Details by area are in [docs/FEATURES.md](docs/FEATURES.md) (written for the TCL Flip 2, so its "verified" is not this
phone's), [docs/platform/vortex-v3](docs/platform/vortex-v3/README.md) and the [list of gaps](docs/GAPS.md).

## What is here

| Part | Where |
|---|---|
| The interface, in C on [LVGL](https://lvgl.io) | `build/gui` |
| Services and helpers | `build/tools`, `build/rootfs-overlay`, `tools` |
| The Vortex V3's Debian image, its services and recovery screens | `build/targets/vortex-v3` |
| The browser's place in the interface | `build/web` |
| Design, screens and rules of the interface | `docs/ui` |
| Tests | `tests`, `tools/test-all.sh` |

The TCL Flip 2's build scripts are still here because the two phones share this code, but its images cannot be built from
this repository: its kernel parts are only in the original project.

Not here:

- **The kernel.** It is in [linux_vortex_v3](https://github.com/MikeDev101/linux_vortex_v3), with the Wi-Fi and Bluetooth
  modules. `build/targets/vortex-v3/build-boot.sh` fetches it and joins it with the recovery into a boot image.
- **Firmware, stock files, calibration data, or anything read from a phone.** What the image needs of them has to come from
  your own phone: [the list](docs/platform/vortex-v3/IMAGE.md#inputs).

## Building

[docs/platform/vortex-v3/IMAGE.md](docs/platform/vortex-v3/IMAGE.md) has the inputs, the build and the installation. GitHub
[builds both images and tries a clean install in an emulator](.github/workflows/vortex-v3.yml) when a version is tagged for
release. The interface alone, on a computer:

```sh
build/gui/fetch-lvgl.sh
make -C build/gui
tools/ui-preview.sh
```

## Credits

| Work | By |
|---|---|
| [flip-debian](https://github.com/alltechdev/flip-debian): the interface, its components, apps, services, tests and documentation this version starts from (the first commit here) | The flipian authors: [u/rebzera](https://www.reddit.com/user/rebzera) on Reddit, [alltechdev](https://github.com/alltechdev) on GitHub |
| The Vortex V3 version: its image, modem, calls, Bluetooth, camera, browser and the changes since | [MikeDev101](https://github.com/MikeDev101) |

[NOTICE](NOTICE) lists the material of others in this repository and what the build downloads.

## License

Copyright (c) 2026 the flipian authors (the original project) and MikeDev101 (the Vortex V3 version).

GNU General Public License, version 3: [LICENSE](LICENSE). The creator of flip-debian allowed this publication and its
license; [NOTICE](NOTICE) has the record. Material of others keeps its own license, listed there too.
