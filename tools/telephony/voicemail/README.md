# Voicemail waiting over IMS (VoLTE carriers)

`mwi.c/.h` (no allocation; its checks run in `tools/test-all.sh`): reassembles the stock RIL's URC **3098** parts
exactly as the stock ImsService does (`ImsEventPackageAdapter.handleLetMessageWaiting`: strings
`{call id, type, part index, part count, data, [phone id]}`; the first part restarts the body; `<ascii_13>`,
`<ascii_10>`, `<ascii_34>` decoded after the last part) and reads the RFC 3842 message-summary.
Spec: [docs/telephony/I-voicemail-mwi.md](../../../docs/telephony/I-voicemail-mwi.md).

In the radio adapter (`build/tools/rild-mwi.h`, the library as one translation unit):
- URC 3098 → state written atomically (0600, fsync, rename) to `/var/lib/flip/voicemail`: the **same file and
  meaning** as the SMS indications (`MessageStore.voicemail()`: n new, −1 waiting with unknown count, 0 none),
  so the interface has one source for both carrier styles. `+FLIPVOICEMAIL: <n>` event.
- The body can contain the subscriber's account URI: it is never logged.
- Malformed, out-of-order or oversized parts are dropped and logged; a non-summary body leaves the state alone.
- Tests: `patches/test_rild_mwi.py`.

If a voicemail left on the line brings no `+FLIPVOICEMAIL`, the carrier may need the IMS message-summary
subscription the stock ImsService triggers.
