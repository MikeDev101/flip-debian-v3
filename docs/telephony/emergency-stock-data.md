# Stock emergency-number and SOS data

The stock RIL reads 11 configuration files directly: `/system/vendor/etc/ecc_list.xml`, the preference list, the
operator-specific lists and `vendor/etc/vendor-apns-conf.xml` (the `/system/vendor` link resolves to `/vendor`).

`build/extract-android-rt.sh` requires the default and preference lists, all eight shipped operator variants
(OP01/02/09/12/17/18/20/236) and the vendor APNs. These files
remain proprietary extracted build inputs, outside Git. The full variant set is
retained for SIM changes; there is no global Verizon-only replacement list.

Without the files the RIL publishes `ril.ecclist=911,112`; with them, on the OP12 SIM, `*911,#911,922,*272911` (the
RIL's built-in default source is separate from this property; [M](M-emergency-routing-audit.md)).

`vendor.ril.ecc.service.category.list` is network-provided data: the stock `handleNetworkEcc` writes it only on
`+CEN1`/`+CEN2` and clears it on a network change, so its absence is not a missing configuration. These files are
configuration inputs only; they do not establish emergency-call safety, and no emergency call has been placed.
