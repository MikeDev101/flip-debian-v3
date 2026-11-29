# Carrier config on Debian: the stock CarrierConfigManager, exactly

Android apps and the telephony framework ask `CarrierConfigManager.getConfig()` for hundreds of per-carrier
settings (signal bars, MMS transport, VoLTE/WFC flags, call features, roaming, ECC, data retry…). On Debian,
`tools/telephony/carrierconfig/` reproduces it from the phone's own data:

| Piece | Source on the stock phone |
|---|---|
| `stock/assets/` (532 files) | `/system/system_ext/priv-app/MtkCarrierConfig` assets: AOSP's 295 + 237 MTK/TCL additions; 147 of the shared files differ from AOSP (MTK keys, VzW data-retry rules) |
| `stock/xml/vendor.xml`, `product.xml`, `vendor_no_sim.xml` | same APK `res/xml` |
| `stock/defaults.json` (514 keys) | `framework.jar` `CarrierConfigManager.sDefaults` + `MtkCarrierConfigManager.putDefault` (reflected at the end of `<clinit>`, so MTK wins) |
| `carrier_config.py` | `DefaultCarrierConfigService.onLoadConfig` / `checkFilters`, read from smali |

## Resolution (stock order)

1. One carrier-ID file: first non-empty of `_<specific id>_`, `_<carrier id>_` (parent), `_<mccmnc carrier id>_`.
   Files are **not merged**. An MVNO without its own file gets its host's file (US Mobile → Verizon).
2. Only if none: `carrier_config_mccmnc_<mcc><mnc>.xml`.
3. `vendor.xml`, then `product.xml`, applied over it (they override the carrier).
4. `getConfig()` = defaults, then 1–3.
Block filters: mcc/mnc exact, gid1/gid2/device case-insensitive exact, cid = carrier or specific id, imsi regex,
spn regex (`null` = no SPN), `name` ignored, unknown attribute = block skipped.

Identity: `identity(sim, chosen, mno)` from flip-carrier's `select()` (chosen = matched carrier, its `parent_id`
= carrier id, mno = mccmnc carrier). Cost: 1–3 small XML files read at SIM change, ~0.5 ms, nothing resident.

## Integration

`flip-carrier` resolves and privately publishes the full stock config and the native signal input at SIM setup, with
atomic replacement. Missing optional modules or data fall back to defaults without interrupting radio setup. LTE levels
and channel-specific boosts are verified on the phone ([signal-level](signal-level.md)). The consumers are listed in
[C2](C2-carrier-config-consumers.md); publishing the bundle does not implement all of their behaviour.

- At SIM setup, flip-carrier writes `get_config(identity(...))` to `/run/flip/carrier-config.json`
  (tmpfs, ~20 KB); consumers read keys from it; no daemon.
- The stock files go to `/usr/share/flip/carrierconfig/` (2.2 MB), extracted from the phone's own firmware and never
  redistributed ([SECURITY.md](../SECURITY.md)).
- `gen-tables.py` regenerates `signal_thresholds.json` and `mms_carrier_rules.json` from this resolver (stock, not
  AOSP: Verizon gets `mmsCloseConnection` and `uaProfTagName=Profile`; stock default delivery reports are off).
- Consumers: the LTE bar level, MMS transport (`carrier_rules.py`), IMS flags
  (`carrier_volte_available_bool`, `carrier_wfc_ims_available_bool`, `carrier_default_wfc_ims_mode_int`), ECC and
  roaming keys (`mtk_key_roaming_bar_guard_bool`), data-retry (`carrier_data_call_retry_config_strings`).

## Not covered here (next)

OP07/08/12/20 TeleService, Ims, Telecom, Dialer plugins (MTK operator packs for AT&T/T-Mobile/Verizon/Sprint):
behaviour in Java, not config. They are extracted to `build/logs/cc-stock/` for the next audit.

Tests: `test_carrier_config.py` (8; synthetic data dir for the ordering and filter rules, plus stock checks).
