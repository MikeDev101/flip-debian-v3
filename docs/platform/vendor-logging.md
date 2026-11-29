# Bounded vendor diagnostics

The native property and service owner (android-shim) also collects the vendor Android logs and the stdout/stderr of
background services. There is no extra resident logger or interpreter.

## Levels

Normal operation keeps warning, error and fatal Android records. Verbose, debug and info records are dropped in the
producer: libpropshim answers liblog's own level keys (`log.tag`, `persist.log.tag` and the stock per-tag keys) with
at least the collector's level, so the stock liblog neither formats nor sends them and nothing wakes for them (the RIL
logs every AT line at level `I`). `tests/test_vendor_log_floor_arm.py` runs the stock liblog under qemu-arm.

Temporary diagnostics: `android-shim --log-level 2`, restored with `android-shim --log-level 5`, without restarting the
modem. Only root, system and radio peers may change the level. A single-owner lock protects the IPC sockets, and an
absolute 2 s deadline bounds an incomplete property request.

## The sink

`/var/log/android-shim.log` and its single `.1` predecessor each have a hard 2 MiB ceiling and mode 0600. Rotation
replaces the sink the collector owns; children keep no old log descriptors. Raw logs can contain identifiers and are
never committed.

`android-run --logged COMMAND...` connects stdout/stderr to the collector and execs in place; the native-owned modem
services use the same connection. There are 64 bounded stream slots and one 4 KiB read per slot per event-loop pass.
Writes are nonblocking: a missing, full or broken log socket drops diagnostics rather than blocking or ending a
hardware helper. A sink or rotation failure also drops diagnostics; it never falls back to an unbounded file.

## Tested

- Host: real-socket logging tests covering severity, rotation and its failure, permissions, contention, exec
  ownership, a missing or dead logger, stream backpressure and partial property requests (the flood test measures an
  opened inode with fstat, since rotation briefly replaces the pathname).
- On the phone, the real ARM binary in an isolated socket namespace: 2400 synthetic warning records rotated, both
  files 0600 and under 2 MiB; live level changes and stdout/stderr capture; exec keeps the pid and exit status. After a
  reboot and after a modem-only reset the radio came back as usual. Collector PSS about 408 KiB.
