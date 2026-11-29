# Security model

## Current state

| Surface | State | Risk |
|---|---|---|
| SSH | Root **only with a key, only over USB**: `Match Address 172.16.42.0/24 LocalAddress 172.16.42.1` (the client on the USB subnet and the connection made to the USB address); no password login anywhere; the root password is locked, so the USB serial console has no login (the GUI Terminal and the recovery console use `login -f`). Written by build/provision-rootfs-access.py; brought to an older phone by tools/platform/ssh-access/provision-phone.sh; checked by `regress/checks/42-access.silent`. `FLIP_NO_REMOTE_ACCESS=1` builds an image without SSH | Low: no root and no password over Wi-Fi; over USB, physical access plus the key |
| USB gadget | RNDIS and ACM serial always on; the rescue initramfs shell over USB | Physical access means full control (as Android with ADB on) |
| Firewall | On ([firewall](platform/firewall.md)): SSH over USB only; station Wi-Fi default deny (ICMP, DHCP, replies); cellular as stock (IMS needs inbound SIP); the hotspot its own chain | A program listening on cellular is reachable from the carrier network, as on stock |
| Vendor binaries (RIL, IMS, modem helpers, audio, camera) | Each runs with stock's own user, groups and capabilities, but without SELinux ([privileges](platform/privileges.md)) | A remote bug in the network-facing IMS SIP stack reaches what its stock identity reaches, without SELinux's confinement |
| Parsers of outside input | The media parser (flip-ffmpeg) runs as its own user with no groups or capabilities; our MMS, SMS and WAP push parsers are bounds-checked (MMS fuzz-tested) | |
| userdata | **Unencrypted** ext4 | A lost or stolen phone exposes messages, contacts, MMS, Wi-Fi keys and SSH keys |
| Updates | Debian packages through apt; vendor binaries frozen (no vendor security patches) | IMS, RIL and modem bugs are never patched |

## Open decisions

1. **USB modes**: a production default of charge only, with rescue through a key combination; development mode with
   RNDIS and SSH.
2. **userdata encryption**: LUKS2 on userdata unlocked by a PIN at boot (from the initramfs, keypad entry), or none.
   Cost: a PIN at every boot and slightly slower I/O; benefit: lost-phone protection. Alarms and incoming calls before
   unlock would need a small unencrypted state area.

The screen lock (PIN or password, with emergency calls and alarms while locked) is described in
[phone lock](ui/phone-lock.md).

## Year 2038

Debian trixie armhf uses 64-bit `time_t`; the stock bionic vendor binaries use 32-bit `time_t`. After 2038-01-19 their
clocks overflow (RIL and IMS timers, logs). No mitigation is possible for closed binaries; it is an end-of-life
constraint. Our own code uses 64-bit time.

## Licensing

Stock vendor binaries, firmware and TCL's data (sounds, fonts, dictionaries) are proprietary: fine on the owner's own
phone, never redistributed. Releases therefore carry only this project's and Debian's parts, and the vendor runtime is
extracted from the user's own phone when the images are assembled ([RELEASES.md](RELEASES.md)).
