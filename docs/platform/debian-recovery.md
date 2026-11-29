# Debian-only unattended recovery

`tools/brom-catcher.sh` recovers a phone that does not answer, using Debian images only (there is no Android
fallback). When explicitly invoked it:

1. Requires nonempty Debian boot and rescue images before any MTK operation.
2. Writes the Debian boot and recovery pair, reads it back, compares the full image lengths, and reboots through
   `flip-mtk reset`.
3. If Debian answers, requires the commit, install and verification to succeed, and reports any failure.
4. If rescue answers, reports rescue without attempting Debian SSH or a commit.
5. If neither answers, catches the next boot-ROM window and puts the rescue image in both boot and recovery, so a
   normal boot enters rescue directly.
6. If rescue still cannot be reached, fails with the rescue image left in place.

Rescue in the boot slot is a recovery state: after repairing the root file system, restore the verified Debian boot
image before returning to normal boot. The catcher does not repair a corrupt rescue image or a hardware failure.

Tests substitute the MTK writer and reader, the phone commands and the images in a temporary directory: normal boot,
rescue, rescue in both slots, failure with rescue kept, a missing image, a commit failure and a verifier failure. They
make no USB or device contact. A physical boot-ROM recovery with the current images has not been exercised
([FLASHING.md](../FLASHING.md)).
