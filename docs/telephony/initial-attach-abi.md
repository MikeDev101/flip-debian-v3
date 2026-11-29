# Typed initial-attach profile

Stock `librilfusion.so` submits request 111 for the initial attach. This port's typed path for it is built, deployed
and exercised once on the phone, but **off by default**: it is paired with the experimental typed profile sync
([data-profile-abi](data-profile-abi.md)), and normal carrier start-up uses the raw path. It does not explain the test
line's default-data refusal.

## ABI

In this phone's `libmtk-ril.so`, `RfxIaApnData(void*,int)` at 0x156994 accepts exactly 52 bytes, allocates 52 zeroed
bytes and deep-copies five strings plus the authentication; it ignores the remaining seven words. The adapter follows
that ARM32 layout:

| Offset | Input |
| --- | --- |
| 00 | APN string pointer |
| 04 | home protocol pointer |
| 08 | roaming protocol pointer |
| 0c | authentication integer |
| 10 | user name pointer |
| 14 | password pointer |
| 18-30 | seven zero words; no field meanings inferred |

The stock handler at 0x1bceb4 checks the APN against its synchronised native table (`isValidInitialAttachApn`,
0x1bfe84), then uses `getCmdIndexFromApnTable`. An absent or invalid APN falls back to `EIAMDPREFER=1`; a valid one
sends `EIAAPN` with the matched command index. So a typed request 111 before the native profile sync does **not**
reproduce the raw `EIAAPN` path: the profiles (request 128) must be synchronised first.

## Adapter

`AT+FLIPIA=?` advertises version 1. `AT+FLIPIA` reads the six newline-terminated records above from
`/run/flip-initial-attach.args`, then waits for the native completion. Empty APNs and credentials are kept; protocols
must be IP, IPV6 or IPV4V6 and the authentication 0..3. The shared bulk-profile reader enforces a bounded private
regular file owned by the adapter, without following links or blocking on FIFOs; embedded control characters or NUL,
truncation, trailing records and oversize fields fail before request 111. No product log includes credentials.

The paired carrier path (opt-in) negotiates both interfaces before changing anything, validates and serializes both
payloads, writes both private files under the shared data lock, then submits 128 followed by 111, with no raw
CGDCONT/EAPNSET/EIAAPN afterwards. A missing second capability falls back before any update; a publication or typed
request failure is fatal. One shared `profile_fields` supplies the APN, home and roaming protocols, authentication and
credentials to setup, bulk, initial attach and the raw path; authentication -1 follows stock (0 with no user name, 3
otherwise).

Tests: the adapter's (every copied field, mixed protocols, empty APN, zero tail, bad input, private-file boundaries, a
real RIL rejection; deliberate regressions such as the wrong request, swapped protocols, lost authentication, a
nonzero tail or a public file fail them) and the carrier's (missing IA negotiation, reversed order, a lost IA submit,
raw fall-through); an offline sweep of all 1579 database networks for bulk and IA serialization.

## On the phone

One explicit paired update acknowledged six profiles (312 bytes) plus the initial attach in 1.8 s, both private files
0600 and owned by the adapter. IMS registration dropped right after the table replacement and came back by itself on
the same backend, without another handoff or reset; three MMS cycles afterwards passed with IMS, the vendor IPv6 state,
the Wi-Fi default and DNS intact. So the steady state is accepted, not uninterrupted IMS through the replacement, which
is why the path stays off by default.
