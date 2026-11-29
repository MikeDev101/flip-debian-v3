# Stock vendor services and init actions against our startup

Source: all 87 stock `vendor.img` init `.rc` files (`/etc/init/*.rc`, `/etc/init/hw/*.rc`), 112 service definitions;
the full table is `stock-services.tsv` (name, binary, how stock starts it, rc file). The classification says what each
service does on stock and what this port does about it; a named service is not proof that it runs on this hardware.

## Services stock starts automatically

| Service (binary) | Stock start | What it does | Risk if absent | This port |
|---|---|---|---|---|
| `thermal_manager`, `thermalloadalgod` | class main | MediaTek thermal policy (CPU, charging and modem throttling, shutdown thresholds) | overheating, no throttling | run as stock ([thermal-charging](../platform/thermal-charging.md)) |
| `thermal` | class main | modem RF temperature for the PA thermal zone | no PA zone input | run as stock |
| `vendor.muxreport-daemon` (`muxreport`) | on `vendor.ril.muxreport=1` | the RIL sets that property when the modem channel is broken; muxreport resets the modem | a hung modem is never recovered | run on the trigger ([radio-recovery](../telephony/radio-recovery.md)) |
| `spm_script` (`spm_loader`) | class core | loads SPM (System Power Manager) firmware for suspend and deep idle | battery drain | not needed: the binary is not in this product's vendor image, and this kernel queries SPM status from the secure monitor ([power-boot-votes](../platform/power-boot-votes.md)) |
| `poad` | class main | power-off alarm daemon | alarm cannot wake the phone from off | not needed: the binary is not shipped; the power-off alarm uses the kernel's power-on alarm ([power-off-charging](../platform/power-off-charging.md)) |
| `netdagent` | late_start | MTK network agent: the RIL configures data and IMS interfaces through it (`NETAGENT_IFST_STATUS`) | interfaces not configured | replaced by our own route code (`data_connection.py`, `flip-cellular-ipv6`; [L](../telephony/L-mobile-data.md)) |
| `mnld`, `agpsd` | class main | GNSS and assisted GPS | no location (E911, maps) | run only by the GNSS session runner ([E](../telephony/E-gnss-e911.md)) |
| `vendor.bip` (`bip`) | on `volte_md_status=ready` | SIM Bearer Independent Protocol (SIM OTA over data) | carrier SIM updates fail | not run |
| `wfca`, `vtservice_hidl` | class core / hal | Wi-Fi-calling agent; video-call service; `volte_ua` connects to `/dev/socket/wfca` and `volte_vt` | missing IPC peers for the IMS stack (retries, log noise) | not run (Wi-Fi and video calling are off) |
| `ipsec_mon` | class main | IPsec monitor for IMS security associations | some carriers' IMS IPsec may fail | not run |
| `wifi_sar0/1`, `wifi_default_power` (`iwpriv_system`), `wlan_assistant` | on SAR and headset properties; on Wi-Fi driver ready | Wi-Fi SAR transmit-power limits; factory Wi-Fi calibration and MAC | regulatory (SAR); random MAC | `flip-wifi-sar` with the stock values ([F](../telephony/F-sar.md)); `wlan_assistant` run as stock ([wifi-calibration](../platform/wifi-calibration.md)) |
| `aee_aedv` | post-fs | crash and exception dump daemon | no modem crash dumps | not run |
| `md_monitor` | on `persist.vendor.mdmmonitor=1` | modem monitor | off by default on stock | not run |
| `fuelgauged_nvram`, `vendor.light-default` | on `charger` | fuel-gauge NVRAM and lights in power-off charging | charging mode | the charging runlevel runs the fuel gauge; this phone has no charging LED |
| `health-hal-2-1`, `power-hal-1-0`, `merged_hal_service` | class hal | battery health HAL, performance hints, MTK merged HAL | | not run; the battery code reads the kernel directly |
| `mobicore` | class core | Trustonic TEE registry daemon (`mcDriverDaemon`) | the kernel's RPMB session opener (`rpmb_open`) polls for it every 10 ms: about 63 wakeups/s | run by `flip-tee` |
| `tee-1-1`, `vendor.keymaster-*`, `gatekeeper` | class hal | Trustonic TEE HAL, keystore | only for DRM and secure storage | not run |
| `camerahalserver`, `mediacodec` | class main | camera, media codecs | | the camera provider runs lazily under `flip-camera` ([camera](../platform/camera.md)); media codecs are not used |
| `vendor.sensors-hal-2-0` | class main | sensors | | not run |

## Every stock rc action (vendor 87 files + system 65 files: 3054 actions)

Counts: chmod 751, chown 739, write 425, mkdir 397, setprop 261, start 119, symlink 105, stop 54, other 103. Owners and
modes of kernel files and devices are applied from stock's own tables ([privileges](../platform/privileges.md)).

### Kernel and sysfs writes

| Area | Stock action | Why it matters | This port |
|---|---|---|---|
| Boot-time pins | `vcorefs/vcore_debug "KIR_BOOTUP 0"` at early-init, `"KIR_BOOTUP -1"` after boot; `perfmgr/boot_freq "0 0"` → `"-1 -1 -1 -1"` after boot | a kernel left pinned keeps SoC voltage and CPU frequency high | checked on the phone: no boot vote is retained ([power-boot-votes](../platform/power-boot-votes.md)) |
| CPU and scheduler | `scaling_governor schedutil`, `cpu/eas/enable 2`, `down_throttle_nsec 20000000`, cpusets, schedtune | responsiveness against battery | scheduler sysctls from `etc/sysctl.d/61-android-kernel.conf`; every stock line, applied or not and why, in `tools/platform/kernel-tunables/stock-writes.tsv` |
| Memory | swappiness 150, page-cluster 0, min_free_kbytes 2460, dirty_* | zram behaviour, write-back | from `61-android-kernel.conf` |
| Storage | mmcblk0 `read_ahead_kb 128`, `nr_requests 128` after boot; discard | eMMC performance and wear | see `stock-writes.tsv` |
| Network | ccmni0-2 `rps_cpus ff`, `rps_flow_cnt 1000`; rmem/wmem_max 8 MiB; `tcp_mtu_probing 1`; `netdagent.rc` writes `/proc/sys/net/optr=12` for OP12 and OP17 | cellular throughput, IMS packets, IPv6 router discovery | `60-android-network.conf`; `optr` from the operator pack ([kernel IPv6 policy](../telephony/carrier-pack-lifecycle.md#kernel-ipv6-policy)) |
| Battery | `Battery_Temperature 65535` (use the real sensor), fuel-gauge daemon flags | never force 25 °C | defaults kept |
| Security sysctls | `randomize_va_space 2`, `sysrq 0`, `mmap_min_addr 32768`, accept_redirects 0 | hardening | from `61-android-kernel.conf`; the silent check `38-kernel` reads them back |

### Kernel modules

The stock rc loads `fmradio_drv.ko` and `gps_drv.ko` on `vendor.connsys.driver.ready=yes`, and `fpsgo.ko` (frame pacing,
not needed). This port loads wmt, bt and wlan at boot and `gps_drv.ko` for a GNSS session; FM radio is not supported.

### Properties set by stock rc

About 140 vendor-relevant properties, among them `ro.vendor.md_apps.load_type=user`, `.load_verno`,
`.load_gencfg=GEN93_USER`, `.support=1` (read by IMS, epdg and muxreport gating), `vendor.ril.mux.report.case` /
`vendor.ril.muxreport` (recovery triggers, which native init handles), `vendor.mtk.atci.boot_completed` and
`vendor.ril.audio.iccid`. The `md_apps` set is not published.

### Directories vendor daemons expect (66)

`/data/vendor/{agps_supl,gps,ipsec/wo,radio,md_mon,mdlpm,audiohal,powerhal,sensor,aee_exp,tombstones,...}`,
`/mnt/vendor/{nvcfg,nvdata/md,nvdata/media,persist,persist/simlock,cct}`, `/dev/radio`, `/dev/socket/audioserver`,
`/dev/vendor/net`: missing directories make daemons fail quietly, so the ones the daemons this port runs need are made
at boot or by their launchers.

System-partition rc (`/system/etc/init`, 65 files) was read for services the vendor side depends on.
