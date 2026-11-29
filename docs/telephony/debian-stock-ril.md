# Native MediaTek radio under Debian

`build/tools/flip-rild.c` adapts the stock ARM32 RIL (`mtkfusionrild` and `libmtk-ril.so`) to a Debian Unix command
socket (`/run/flip-modem.sock`). Android is never booted. The stock executable's constructors run, with only its main
entry replaced; `tools/build-stock-radio.sh` builds the bridge against pinned AOSP 11 bionic headers and the phone's
extracted libc and libdl (never glibc headers). ARM32 bionic `RTLD_NEXT` comes from its own headers (value -2).

- The RIL keeps its network-agent, SIM, IMS and modem channel handling. Raw commands go through the OEM-strings request
  60; request tokens carry real integer serials, which MTK's dispatcher requires. Radio power and data allowance use
  requests 23 and 123.
- There is exactly one radio frontend: the bridge takes the shared fcntl ownership lock and never runs alongside
  `flip-modemd` (the bootstrap frontend). The stock `gsm0710muxd` stays running across a handoff: the modem stays
  framed when muxd exits.
- Up to 8 client workers (128 KiB stacks); the RIL's channel serialisation stays authoritative, so an idle client or a
  slow data request does not hold up a call-control request. Idle input is bounded to 2 s; extra clients get a busy
  answer. An unanswered RIL request makes the bridge exit rather than let a late callback reach a reused descriptor.
- The status file has an atomic format; the bridge sleeps on unsolicited events rather than polling the modem.
- **Signal.** The RIL's callback is 108 bytes (27 integers): GSM has a timing-advance field, so LTE RSSI is integer 8
  and RSRP integer 9 (the older v10 layout uses 7 and 8). The bridge distinguishes both formats; a regression fixture
  matches the real callback ([signal-level](signal-level.md)).
- **Calls.** Validated CLCC call snapshots are published independently of the GUI (IMS voice mode 20 kept). Call-state
  URCs and dial, answer and hang-up ask for an immediate refresh; a 2 s fallback runs only while a call exists. The
  audio hook re-reads the latest snapshot under a lock, so a late event cannot restore an obsolete route; it releases
  speech after a remote hang-up or a radio crash. Helper programs get neither the bionic `LD_PRELOAD` nor the radio's
  descriptors, and are reaped (they run in flip-hookd: [privileges](../platform/privileges.md)).
- **Incoming SMS.** A PDU is staged and fsynced in a private temporary file, then linked into the visible `.pdu` spool
  with no overwrite and the directory fsynced, before the RIL acknowledges it, so concurrent inbox indexing never sees
  a partial file.

Host tests: `python3 -m unittest discover -s tests -p test_rild.py -v`; the fake RIL exercises the real socket,
callback, status and persistence code. Vendor traces contain subscriber identifiers and stay under the ignored
`build/logs/`.

On the phone: a fresh bridge on every boot, registered (`CEREG` 1, AcT 7; `CIREG` 2,1,7), about 17 MiB resident;
calls in and out with mute, speaker and End, and the audio route released afterwards.
