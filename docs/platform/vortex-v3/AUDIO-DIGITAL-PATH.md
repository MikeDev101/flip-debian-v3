# MT6739 digital audio isolation — 2026-12-14

## Baseline and scope

Owner handoff baseline: Linux 6.18.67 #97 (`4944dfcf`), native Debian,
47% battery. Unrelated GUI/scripts and the staged kernel port were preserved.
Charging remains administratively disabled. No charger characterization was
repeated. The battery cutoff is 25%; the older 15% note in the charging plan
is superseded by its section 12.

Rollback image: `artifacts/vortex-v3/charging-mode/vortex-v3-audio-conn-v1.img`.
SHA256: `2253b078f0cb653f0b94df301a46bc344761c2c8b37cae1e096e106b3cf83536`.
Verified against its existing manifest before flashing #98.

The flasher's existing `VORTEX_ALLOW_LOW_BAT_FLASH=1` override permits the
vendor recharge image even with missing/low capacity. Reserve that override
for recharge, never experimental kernels. Use `ANDROID_SERIAL=VORTEXV3-DIAG`
with the current flasher so its unqualified adb calls address this phone.
Vendor recharge image remains at
`~/Documents/VORTEXV3_LINUX/out/recovery/vortex-emmc-4.14-known-good.img`,
SHA256 `6de153b1f86efcbca5e1071dd113c3b969d1ef931f1acb3ead138408be110ddc`.

## Exact vendor mapping

Reference source root: `~/Documents/VORTEXV3_LINUX/sources/mtk-vendor-4.14/`.

- `sound/soc/mediatek/mt6739/mtk-soc-afe-connection.c`:
  `SetDl1ToI2s1Dac()` calls I05/O03 and I06/O04;
  `mConnectionReg[Output]` selects the register and input selects its bit.
- `sound/soc/mediatek/mt6739/mtk-auddrv-afe.h`:
  O03 = AFE_CONN3 at `0x002c`, mask `0x20`;
  O04 = AFE_CONN4 at `0x0030`, mask `0x40`.
- `sound/soc/mediatek/mt6739/mt6739-sound.c`:
  `set_chip_sine_gen_enable()` writes `AFE_SGEN_CON0` (`0x1f0`)
  = `0x04ac2ac1`. `AFE_SGEN_CON2` (`0x1dc`) low six bits = `0x03`
  for I05/I06, `0x22` for O03/O04, or `0x3f` to disconnect.
  Disable by clearing CON0 and selecting CON2 = `0x3f`.

The recovered vendor ELF at `out/outer-lcd/vendor-vmlinux.elf` independently
confirms the mapping: `SetConnectionState` at `0xc0b19754`,
`SetDl1ToI2s1Dac` at `0xc0b19894`, connection register table at `0xc0eb8eb4`
(first five words `20 24 28 2c 30`, hexadecimal), sine routine at `0xc0b1e984`.
Disassemble with `arm-linux-gnueabihf-objdump -d -m armv7`; default architecture
misdecodes MOVW/MOVT instructions. There is no evidence yet that the vendor
source's register layout differs from this board.

## Hardware results

#97 active `/tmp/test.wav` playback, S16_LE stereo 48 kHz, 2048-frame periods:
PCM status RUNNING and moving DMA pointer; AFE_CONN3/4 both zero. This was
sampled during playback, not after teardown. Log:
`artifacts/vortex-v3/charging-mode/audio97-live-registers.log`.

#98 adds `AFE Next Playback Source` (PCM default, sine at input, sine at output)
and setup/start readbacks. The diagnostic script forces codec DAC Mux to
Normal Path, speaker enabled, earpiece disabled, and Lineout Volume 0 (-10 dB).
Tone playback lasts six seconds, with a timeout and mixer restoration trap.

| Injection | Operator observation | Active readback | Battery |
|---|---|---|---|
| O03/O04 | **Clear tone** | CON2=0x22, CON0=0x04ac2ac1 | 41% before, 40% after |
| I05/I06 | **Only a click or blip** | CON2=0x03, CON0=0x04ac2ac1 | 44% before/after |

Both tests: CONN3=0, CONN4=0, ADDA DL_SRC=0x83001803,
UL_DL=0x6001, PAD_CFG=0x31, MTKAIF_CFG0=0. Codec AIF_RX, DACL, DL SRC,
AUDIF_CK widgets powered. After each test SGEN_CON0=0, CON2=0x3f and the
saved mixer state was restored. PCM IRQ counts increased (137 and 134
interrupts across the sampled windows). Battery readings are live SOC
estimates and fluctuate with load/reboot; do not infer charging from a rise.

Logs: `audio98-afe-output.log`, `audio98-afe-input.log` in charging-mode.

**Conclusion:** the post-interconnect ADDA/MTKAIF/codec normal-input path can
carry an audible tone to the loudspeaker. The failure is localized to the
interconnect or its configuration. DMA formatting is not the first suspect
because the upstream AFE generator also fails to traverse that boundary.
Neither ordinary PCM playback nor capture is claimed functional.

## MTKAIF comparison

Vendor `SetDLSrc2()` and native 48 kHz setup agree: SRC mode 8,
`SRC2_CON0=0x83001802` before enable, `SRC2_CON1=0xf74f0000` (-0.3 dB).
Vendor `set_chip_adc_in()` establishes protocol 1 (`MTKAIF_CFG0=0`),
no loopback, pad FIFO `0x31`, analog receive mode bit 0 cleared. Native
uses the same values. Upstream MT6357 driver owns codec pin direction,
audio clocks and digital supplies through DAPM. Audible O03/O04 injection
validates one end-to-end downlink configuration at 48 kHz; it does not prove
all rates, channel order, capture, or modem audio.

## Reproduction and next checks

From the repository root, after booting a diagnostic kernel:

```sh
adb -s VORTEXV3-DIAG shell sh -s -- afe-output < scripts/vortex-audio-diagnostic.sh
adb -s VORTEXV3-DIAG shell sh -s -- afe-input < scripts/vortex-audio-diagnostic.sh
adb -s VORTEXV3-DIAG shell sh -s -- pcm < scripts/vortex-audio-diagnostic.sh
```

Each command owns an exclusive phone-side lock, samples capacity, refuses
at/below 25%, saves/restores mixer controls, captures active PCM/register/DAPM
state, and stops its own player on interruption. PCM mode uses the owner's
existing `/tmp/test.wav`; no replacement sound is substituted.

Next distinguish route writes before/after AFE enable and their return codes;
then investigate interconnect clocking/access if bits still fail to latch.
Require operator-confirmed owner-file playback on speaker and earpiece and
actual microphone recording/playback before marking audio functional.

## Further controls (#99–#101)

#99 retries both routes after AFE/ADDA enable. Both regmap updates return 0,
but immediate and active readback remain 0. Deferring the writes alone does
not fix the problem. #100 sets vendor AUDIO_TOP_CON0 bit 29 (audio sys DCM);
active owner-file playback still reads CONN3/4 = 0. Neither unsuccessful
control has an independent operator acoustic confirmation recorded.

Vendor `mtk-auddrv-clk.c:AudDrv_Bus_Init()` says bit 14 defaults to 1; its
non-PM_MANAGER clock path explicitly sets `AUDIO_TOP_CON0 = 0x4000` under
mask `0x06004044`. The native driver's wholesale zero write loses this
selector. Related upstream MT6797 definitions call bit 14 `APB3_SEL`.
#101 tests `BIT(29) | BIT(14)` while retaining the exact vendor routing.
**Validated:** on #101 CONN3=0x20 and CONN4=0x40 latch immediately in
hw_params and remain set during playback. The operator confirmed recognizable
owner-file playback from both the loudspeaker and the telephone earpiece.
Speaker test capacity 37% before/after; earpiece 41% before/after.
Charging hardware readback remained disabled. DCM alone (#100) did not fix
routing, so bit 14 is the isolated functional change.

Logs: `audio101-pcm-speaker.log`, `audio101-pcm-earpiece.log` and
`flash101-apb3.log` under charging-mode. Current playback milestone image:
`vortex-v3-audio-apb3-v1.img` (checksum below). #97 remains preserved.
Microphone recording/playback is still pending.

`scripts/vortex-audio-test.sh MODE [speaker|earpiece] [audio-file]` is the host
wrapper. It converts the owner's MP3 to 48 kHz S16_LE stereo with ffmpeg,
uses a unique temporary WAV on host and phone, verifies its SHA256 after
transfer, invokes the phone diagnostic, and deletes its own WAV afterward.
This avoids dependence on a manually populated `/tmp/test.wav` surviving a
reboot. Owner-file WAV SHA256 observed in #99/#100:
`7353c620ea82ee7b1c61883dbab47392944c4a32cebe594bdb8c0fd1a7e5bc5c`.

## Image checksums

```text
57d026a4fd65ec372156e7fdfefae76b99d8f12f197f0cf565446885e6addc3f  artifacts/vortex-v3/charging-mode/vortex-v3-audio-sgen-v1.img
6b1d19e8c23a7178bb490c837712a9ac1e0216d59e8e753dd1fc786c28a0e4b5  artifacts/vortex-v3/charging-mode/vortex-v3-audio-route-live-v1.img
7c5a3fa16e2c35a94ffbf8da210a8cf23d9964109937ba93da60754e92e48a24  artifacts/vortex-v3/charging-mode/vortex-v3-audio-dcm-v1.img
1759d0358bf0a4b9ded3ca933e7b133099800432e550fd3164e78eeb4cfc90d7  artifacts/vortex-v3/charging-mode/vortex-v3-audio-apb3-v1.img
```

## Capture implementation and validation (#102)

Vendor evidence used for the capture path:

- `mt6739-sound.c:set_chip_adc_in()` sets pad FIFO 0x31, protocol 1,
  internal ADC, ADDA_UL_SRC_CON0 rate mode at bits 19:17 (48 kHz = 3),
  analog receive mode at MTKAIF_RX_CFG0 bit 0 = 0.
- `SetAdcToVul()` connects I03 to O09 and I04 to O10;
  registers AFE_CONN9=0x440 bit 3 and AFE_CONN10=0x444 bit 4.
- VUL sample rate lives at DAC_CON1[19:16], mono at bit 27,
  left-channel selection at bit 28 = 0. HD_MODE[11:10] = 0 and
  HDALIGN[5] = 0 select S16_LE. Output-width bits 9/10 are cleared.
- Uplink SRC enable is bit 0 at 0x114; shared ADDA enable is bit 0 at
  0x124. AFE bit 0 must remain enabled while either stream is active.

The implementation adds these missing steps, explicitly sets playback mono
and S16 format, serializes trigger updates, and keeps shared AFE/ADDA gates
on until both streams stop. Capture excludes 44.1 kHz because the vendor
uplink rate encoding does not provide it. Lower rates require separate validation; 48 kHz is the initial acoustic test.

The tracked `capture` diagnostic records six seconds from AIN0, ACC mode,
12 dB microphone gain and disabled outputs, then plays back the captured WAV
at conservative output gain. The host wrapper reports frame count and
DC-removed RMS, then deletes its temporary recording on host and phone.
Operator recognition of recorded speech is required; nonzero RMS alone
cannot establish microphone function.

**Operator confirmed on #102:** recognizable recorded speech, then clear
owner-file playback from speaker and earpiece. Capture contained 288000 mono
frames (six seconds) at 48 kHz, AC RMS 193.2/32768, DC mean 113.2 and peak
2095. Capture/playback battery 37% before, 40% after. Final owner-file
regressions: speaker 41%→40%, earpiece 40%→40%.

The `duplex` diagnostic checks both stop orders with bounded zero-data output
and capture to /dev/null. Both streams initially reported RUNNING. Stopping
playback left capture RUNNING with DAC_CON0=0x9; stopping capture left playback
RUNNING with DAC_CON0=0x3. Shared ADDA remained 0x6001 in both cases.
Battery 41% before/after. This proves stream/gate lifecycle in short tests,
not acoustic echo cancellation or telephone-call readiness.

An outer phone-side `timeout -s TERM -k 2 2 sh -s -- afe-output` interrupted
the normal six-second diagnostic. Exit 124 as expected; complete mixer dump
SHA256 matched before/after; lock released; generator CON0=0/CON2=0x3f;
AFE/DMA disabled (DAC_CON0=0), uplink SRC bit 0 cleared (0x60000), shared
ADDA bit 0 cleared (0x6000). Battery 41%→40%. The temporary recording and
playback WAVs were deleted by their tracked wrapper.

Final health: Linux 6.18.67 #102, battery 41%, no failed systemd units, no
remaining audio player/recorder, no diagnostic lock, no matched kernel
BUG/Oops/atomic-sleep/I/O/ext4 errors. Charger disabled, blockers 0x600.
Patch reverse application, staged kernel whitespace, exact import-tree
identity, shell syntax and duplicate-code lint passed. Existing unrelated
GUI/script modifications remain untouched.

Current image SHA256:

```text
8168d19f959bfefd89e277ff4b222c4c3f447f19a95a3db5778ab7e9fca02c81  artifacts/vortex-v3/charging-mode/vortex-v3-audio-capture-v1.img
```

Machine-readable results: [audio-validation-20261214.json](audio-validation-20261214.json).
Use `scripts/vortex-audio-test.sh capture speaker` for the speech test and
`scripts/vortex-audio-test.sh duplex` for both stream-stop orders. Other
sample rates, long-duration/cold-boot stability, headset and modem/call audio
remain unverified. Charging, graphical recovery, modem bring-up and storage
optimization remain outstanding project milestones.
