# GNSS / E911 positioning bring-up kit (docs/telephony/E-gnss-e911.md has the stock init spec)

`build/extract-android-rt.sh` adds stock `mnld` and `mtk_agpsd` to the vendor binaries (the script's NEEDED walk then
pulls their closure: 36 files, 11 of them for GNSS: mnld, mtk_agpsd, libmnl, libDR, libsensorndkbridge,
android.frameworks.sensorservice@1.0, android.hardware.sensors@1.0, libandroid_net, libcurl, libnetd_client, libssl),
plus `MNL_Config.xml` and `/etc/gnss/` (agps_profiles_conf2.xml + carrier/), and fails the build if they are missing.
mtk_agpsd's dlopen candidates (libviagpsrpc, libapmonitor_vendor) are absent on stock too, so nothing else is needed.

mnld links the sensors bridge for dead reckoning (libDR); with no Android sensor service it must degrade gracefully
(check its log for a retry loop or wakeups). gps_drv.ko is already in the runtime.

## Runtime check

`check-gnss-runtime.sh <runtime>` reports the libraries the daemons need and whether each resolves (and names each
missing library or config file). It needs `readelf`, which the phone does not have: there it exits 99 ("CANNOT
CHECK"), it does not pass. Evidence on the phone is the hash manifest of the deployed files against a host-checked
runtime. `test-check-gnss-runtime.sh` tests the checker.

## Session runner

`gnss-session.sh [SECONDS]` (1-900; `FLIP_GNSS_ASSIST=1` for time and network): see
[E-gnss-e911.md](../../../docs/telephony/E-gnss-e911.md). Run on the phone; counts only.
