# Stock data-profile synchronization

Stock synchronises the modem's APN table through typed request 128 (SET_DATA_PROFILE), which also fills the RIL's own
per-slot cache. This port has the typed path built and host-tested, but it is **experimental and off by default**
(`FLIP_CARRIER_TYPED_PROFILES=1` enables it in `flip-carrier`): the normal path programs the APN table with raw
commands. A first request 128 at start-up succeeded on the phone, but its whole lifecycle has not passed sustained IMS
and data tests. It does not explain the test line's refusal of the default APN (cause 33; MMS works), and no
alternative APN or profile/class substitution follows from it.

## Firmware evidence

The phone's `MtkDcTracker.setDataProfilesAsNeeded` builds profiles from all
matching APN settings (plus separate DUN settings), removes duplicate profiles,
and calls `MtkRIL.setDataProfile`. `DcTracker.createDataProfile` takes
`ApnSetting.getProfileId`; it does not substitute the provider's `class` column.

In the stock ARM32 libraries:

- `librilfusion.so`, `RadioImpl::setDataProfile`, 0x4939c: request 128;
  the version > 14 branch at 0x49512 allocates 72-byte profiles and a separate
  pointer array, and submits `count*sizeof(char*)` at 0x49690.
- `libmtk-ril.so`, `RfxSetDataProfileData`, 0x291b3c: count is input length/4;
  each input pointer is followed and copied into a 72-byte allocation. Strings
  are deep-copied before the public request function returns.
- `RmcDcCommonReqHandler::requestSyncApnTable`, 0x1aeeb8: compares the submitted
  profiles with its per-slot cache, replaces changed cache entries, and sends
  the modem APN table. Sending raw EAPNSET commands bypasses this cache.

Offsets are hexadecimal. String fields are ARM32 pointers; other fields are
32-bit integers. The structure is `RIL_MtkDataProfileInfo`, not the older 44-byte
profile and not a setup-data-call string array.

| Offset | Field |
| --- | --- |
| 00 | profile ID |
| 04 | APN |
| 08 | home protocol |
| 0c | roaming protocol |
| 10 | authentication type |
| 14 | user |
| 18 | password |
| 1c | profile type |
| 20 | maximum connections time |
| 24 | maximum connections |
| 28 | wait time |
| 2c | enabled |
| 30 | supported APN types bitmap |
| 34 | HAL bearer bitmap |
| 38 | MTU |
| 3c | MVNO type string |
| 40 | MVNO match string |
| 44 | MediaTek inactive timer |

The final field is **not modemCognitive**. The converter splits the auth field
into its low 3 bits and an encoded inactivity timer. Also, the framework converts
network-type bits to RIL bearer bits and shifts left once before HIDL; a raw
modem bearer mask must not be copied into this field without conversion.

## Adapter boundary and validation

`AT+FLIPPROFILES` reads `/run/flip-data-profiles.args`: a decimal count 1..1024,
then 18 newline-terminated fields per profile in the table's order. Empty string
fields have an empty line. Integers are decimal; an empty APN is retained for
network-provided service, and protocols must be nonempty.
Protocols are IP/IPV6/IPV4V6. The file must be a private regular file owned by
the adapter user; links, FIFOs, embedded NUL/control bytes, incomplete records,
oversize fields and trailing records are refused before request 128 is issued.
The entire batch is validated before submission; RIL errors remain errors.
No credential is put on a command line or in production logs.

Host tests exercise the actual Unix adapter with distinct numeric fields,
two profile pointers, invalid later records, malformed input, non-private files,
symlinks/FIFOs and a RIL rejection. The strict ARM build verifies the 72-byte ABI.

## Carrier integration (experimental path)

`flip-carrier` negotiates `AT+FLIPPROFILES=?` and `AT+FLIPIA=?` before either operation. With both version-1
capabilities it sends request 128 followed by request 111 ([initial-attach-abi](initial-attach-abi.md)), never mixing
raw setup afterwards; an older or bootstrap frontend keeps the raw APN-table path. Once advertised, a publication or RIL
failure is fatal for that attempt: there is no silent fallback to raw commands.

The serializer reuses the already-selected APNs and stock type and bearer definitions, keeps distinct profiles while
removing exact duplicates, and keeps separate home and roaming protocols, credentials, connection limits and enabled
flags. Unknown authentication is none for an empty user name and PAP/CHAP otherwise, as in `DataProfile`. It does not
invent profile ids from `class`, nor copy modemCognitive into the timer. The selected MVNO identity is not forwarded
(stock's converter clears those fields). The shared lock on `/run/lock/flip-data.lock` covers publishing the private
batch and its synchronous consumption. Over the whole APN database (1579 networks, offline) the largest selection is 22
profiles, 1254 serialized bytes.

## Vendor-owned link state

The vendor IMS stack owns state on the CCMNI links outside the AP data-call list: with zero AP data contexts ccmni0
still holds an IPv6 global address, a kernel prefix route and an RA default, and the vendor IMSM binary names ccmni
interfaces and has its own route add/delete path. So an empty data-call list never authorises flushing a link's
addresses, suppressing its autoconfiguration or bringing it down. A combined experiment (typed synchronization plus
blanket RA/autoconfiguration suppression and lease-address cleanup) failed a 90 s live IMS check and destabilised LTE;
restoring the raw path recovered LTE, IMS, SMS, the emergency list and alerts in 27 s without a reboot. The suppression
and cleanup were removed from the product. The data client releases only its own CID, private policy routes and
addresses, never the link: verified on the phone with three MMS setup/release cycles that kept the vendor IPv6 state
and IMS registration throughout. Cellular router advertisements are handled as stock netd does instead
([L](L-mobile-data.md)).
