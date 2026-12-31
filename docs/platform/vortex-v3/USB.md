# USB on the Vortex V3: ADB, serial console, file transfer, tethering

State 2026-12-21: installed on the phone (kernel #173); the three switches work there from the Settings page, with a Linux desktop.

## What the cable carries
One gadget (`/config/usb_gadget/vortexdiag`), always with ADB and the serial console. Settings has three switches
(Bluetooth & USB > USB file transfer, Network > Hotspot & tethering > USB networking and USB tethering), all off after every start. No flash is needed: kernel #173 has the functions as modules.

- **File transfer**: MTP, the phone's `/var/lib/flip/media`.
- **USB networking**: computer and phone reach each other over `usb0`; the phone is `172.16.42.1` (SSH, with the key). The computer
  gets an address but no router and no DNS, so it keeps its own internet.
- **USB tethering**: the computer uses the phone's internet over `usb0`. It reaches nothing else of the phone, SSH included, unless
  USB networking is on too.

| Carries | Product | Endpoints in / out |
|---|---|---|
| ADB, serial | `0e8d:201c` | 3 / 2 |
| + file transfer | `0e8d:201f` | 5 / 3 |
| + network (either switch) | `0e8d:201e` | 5 / 3 |
| + both | `0e8d:2020` | 7 / 4 |

The controller has 7 in and 7 out, so both together use every "in" endpoint there is. Windows keeps drivers by product, so each set
has its own. Not `201d`: libmtp lists it as an Android phone and resets the whole USB connection after every use, ADB with it. It does
the same for the word `android.com` in the MTP extensions, so `umtprd.conf` leaves that out.

## Programs
- `vortex-adb-gadget` (`vortex-adbd.service`) owns the gadget, `adbd` and `umtprd`. One program, because the kernel takes the whole
  gadget off USB when any program that serves a function of it ends. What cannot be had is left out (`umtprd` after three failures)
  and ADB and the serial console go on.
- `flip-usb status`, `flip-usb set file-transfer|networking|tethering on|off`: the switches, for Settings and the shell. Each change makes the
  computer see the phone anew: ADB is away for about a second.
- `umtprd` is uMTP-Responder (GPL-3.0-or-later), built by `umtprd/build.sh` from a fixed commit with two patches: a full storage is
  an error to the computer, and a computer that reconnects quickly does not end the program. It runs as the owner of the files, not root.
- `flip-usb` writes one NetworkManager profile for `usb0` in `/run`: `shared` for tethering ([SHARING.md](SHARING.md)), `manual` for
  networking alone, where `vortex-usb-dhcp.service` gives the computer its address. USB networking puts `usb0` in the firewall's
  set `reachable`. Without the firewall's table neither is switched on.

## Tests
`build/targets/vortex-v3/tests/test-adb-gadget.sh`: Debian's arm64 kernel in QEMU with an emulated USB cable, the phone's own `adbd`
and Debian's MTP client: files both ways, storage full, bus resets, cable out, killed programs, packets over `usb0`, no wakeups at
rest. It proves nothing about the phone's controller (endpoints, speed) or its kernel.
`test-vortex-usb-network.sh`: `flip-usb` with Debian's own NetworkManager, dnsmasq and nft: addresses, SSH's port and the internet
from the computer's side for each combination of the two network switches.

## Install without a flash
    build/targets/vortex-v3/deploy-userspace.py BUILT --only vortex-adb-gadget --only umtprd --only flip-usb --only vortex-usb \
        --only nftables.conf --only dnsmasq-shared --only flip-settings-info --only bin/flip-ui --only sbin/flip-hookd
Replaced files are kept, with a `rollback.sh`. If ADB does not come back through the new program, the phone puts the old one back
after 90 s. Then `systemctl restart flip-hookd.service flip-ui.service`.

## On the phone, 2026-12-21, with a Linux desktop
- All three together work, with every "in" endpoint used. ADB and the serial console stay; a change takes 0.2 s (files) to 2 s (network).
- 100 MB each way, checksums equal: 4.7 MB/s to the phone, 9.4 MB/s from it; 4.6 MB/s to it with file transfer and tethering on.
- Networking alone: address, ping, SSH's port, the computer's own default route kept. Tethering: web pages over the phone's Wi-Fi
  (1.8 MB/s) and over mobile data; SSH's port closed without networking, open with it.
- Settings page, with the phone's keys: each switch on and off, the page and the real state compared after each press. The battery
  charges with all three on.
- Ten `adb reconnect`: ADB back each time (0.2 to 1.1 s), tethering works after them.

- Checked by the owner on the same day: the three switches one by one and together; tethering while the phone changes between Wi-Fi and
  LTE; a 72 MB file to the phone; the cable pulled during a copy of about 82 MB and plugged in again: the phone shows up again. On the
  phone the USB programs were started again once, no error and no failed unit. The incomplete file stays on the phone until deleted.
- Restart: ADB and the serial console on USB 6.8 s after the kernel's start, no failed unit, the switches off, file transfer and
  tethering work again when switched on.

## Not done
- After a bus reset (`adb reconnect`) an open file manager has a dead session ("could not get object handles") until the phone is
  unmounted and mounted again there.
- Windows and macOS have not been tried (deferred by the owner until such a computer is available). A Mac takes NCM; Windows 11 has a driver for it, Windows 10 may not.
- If the computer gives up on the phone while it is being seen anew, nothing on the phone tries again: pull the cable.
  Seen once in the emulator, before libmtp's resets were avoided.

## Still to try on the phone
Storage full; an SSH login; the 90 s way back of the install.
