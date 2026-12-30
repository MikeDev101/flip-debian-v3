# Browser engines timed on the phone

Used once, 2026-12-29 (results in `docs/ui/browser.md`). Nothing here is installed.

1. On the PC: `docker build -t flip-browser-trial-arm64 .` (needs qemu-aarch64 binfmt), then `docker export` of a container
   into `/var/tmp/browser-trial/root` on the phone (`adb shell -T 'tar -x -p --numeric-owner -C ...'`).
2. On the phone, in that folder only: add user and group `trial` 64999 to `root/etc/passwd` and `root/etc/group`, give it
   `root/home/u`, make `root/tmp` 1777; put the other files of this folder into `/var/tmp/browser-trial/t` (mode 777).
3. `sh t/trial.sh firefox|webkit URL NAME SECONDS`: a transient unit with its own mounts, at most 1100 MiB, killed first when
   memory runs out. Prints when the picture changed and the processor time; pictures go to `t/out`.
4. Check `grep browser-trial /proc/mounts` is empty, then delete `/var/tmp/browser-trial`.

`scroll.html` scrolls itself after 20 s and writes its frame rate on the page.
