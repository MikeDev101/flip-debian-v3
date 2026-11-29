# UI time and elapsed-time controls

The GUI watches the directory holding the authoritative localtime file with its event loop. An atomic replacement
reloads glibc's cached zone; no timer or helper process is added. The Home, status-bar and outer clocks use the new
zone at their next tick, and history rows are formatted again when their page refreshes. An explicit inherited `TZ`
stays authoritative (tools and previews). An invalid or missing replacement keeps the last valid zone, and stale
descriptive zone metadata is ignored. A rewrite of the same inode with its original timestamp restored is detected:
the path alone does not invalidate glibc's per-second file cache, so the reload passes through a POSIX zone before
re-opening the file, and no widget is drawn with that intermediate zone.

Call duration, the call-ended auto-close and incoming vibration spacing use the monotonic clock; calendar dates use
the wall clock. A call keeps the phone awake; timers that must span suspend use boot-time or alarm clocks.

Tests: `tests/test_ui_time.py` runs real ARM/LVGL fixtures under qemu: zone changes between UTC, New York and
Jerusalem in private files without a restart, stale metadata, invalid files, explicit TZ, descriptor cleanup; and a
process-local wall-clock jump in both directions during a mock call (the duration stays right and the ended page closes
after three elapsed seconds). Both fixtures also pass on the phone with fake framebuffers. On the phone, a live zone
change updated the clock and date in the running GUI with no restart.
