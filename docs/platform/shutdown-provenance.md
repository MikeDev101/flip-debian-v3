# Shutdown provenance

Every shutdown and reboot request is recorded with who asked, and every runlevel 0/1/6 stop is recorded, in a private
0600 journal, so a later boot can tell a clean, attributed shutdown from an unexplained one.

Request wrappers sit in front of the four shutdown and reboot commands; each preserves the original `--help` exit
status and output byte for byte, and the original binaries are unchanged. The root image and the hot deploy use the
same installer.

The stop boundary is the existing flip-radio-shutdown service. Its native
dependency graph makes sendsigs, the vendor owner and filesystem teardown wait
for it. The client marks the stop first, then runs the optional recorder with a
one-second deadline before audio/modem work, including when the modem is already
absent. Lowercase runlevel from rc takes precedence over init's RUNLEVEL; only
0/1/6 create a stop record. No extra init script or resident process is added.

Tests: the client's (helper failure, timeout and reaping, missing helper, level precedence, marker ordering, absent
modem, read-only help; deliberate regressions fail them) and the installer's (interrupted install, rollback, short
writes, read-back verification, uncertain directory sync).

The installer owns two local --no-rename diversions and relative aliases,
preserving exact argv[0] and delegation. Stop recording belongs to the existing
client. [Implementation and limits](../../tools/platform/power-provenance/README.md). The silent regression check
`45-shutdown` reads the journal ([regression-suite.md](regression-suite.md)).

Verified on the phone: a controlled reboot recorded the request and the runlevel-6 stop 0.11 s apart, and the phone
came back with LTE, IMS, SMS readiness, six emergency numbers, alert channels and thermal and battery protection.
Not tested: a power cut during a record, a real package upgrade over the wrappers. Direct kernel or reset paths bypass
the wrappers.
