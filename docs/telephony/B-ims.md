# B: IMS (VoLTE, SMS over IMS) as the stock firmware does it

Sources: stock `vendor.img` `/etc/init/init.volte_*.rc`, `/bin/volte_*`, `libmtk-ril.so`
(`RmcImsControlRequestHandler`, `RmcDcImsDataChannel2ReqHandler`).
Tool: `tools/telephony/flip-ims` + `tools/telephony/android-init-socket`; tests
`tools/telephony/test-flip-ims.sh` (fake daemons check that they receive real inherited init sockets).

## Stock IMS daemons and Debian host integration

| stock | Debian (`flip-ims start`) |
|---|---|
| `volte_md_status` (class core): reads `/dev/ccci_mdx_sta`, sets `vendor.volte_md_status` | started via `android-run`; property lands in `/run/android-props` through android-shim |
| `on vendor.volte_md_status=ready`: restart `volte_imsm_93`, `vendor.volte_stack`, `vendor.volte_ua`, `vendor.volte_imcb` | `flip-ims-watch` follows the property ([ims-event-supervision](ims-event-supervision.md)) and restarts all four |
| `on …=reset/stop/flightmode/exception`: stop all, `rm /dev/radio/ptty{,2,3,4}ims` | same |
| init `socket` lines: imcb `volte_imsa1`,`volte_imsa2`,`volte_ut`; stack `volte_stack`; ua `volte_ua` (stream 660) | `android-init-socket` binds them in `/dev/socket`, passes `ANDROID_SOCKET_<name>` fds |
| `volte_imsm_93` ↔ modem IMS manager `/dev/ccci_imsm`; SIP config/P-CSCF come from the modem | unchanged binaries |

## AT sequence (stock RIL order)

Constructor: `AT+ECFGSET="mtk_ct_volte_support","1"`, `AT+CIREG=2`, `AT+CIREP=1`,
`AT+ECFGSET="report_eimsreginfo_urc","1"`, `AT+EIMSESS=1`.
ImsService: `AT+EIMSCFG=<volte>,<vilte>,<vowifi>,<viwifi>,<sms>,<eims>` (field order from
the RIL log string) = `1,0,0,0,1,1` for OP12, `AT+EIMSVOLTE=1`, `AT+EIMS=1`.
`AT+EIMSPDN="onoff",1` is required by the working stock trace. The native
IMSM daemon manages the interface and SIP stack; the RIL's default
`notifyImsBearerRequest` path acknowledges each bearer notification with
`AT+EIMSPDN="confirm",<aid>,0` when there is no framework bearer-notification
client. Java is not required for that default acknowledgement.

With the bootstrap frontend, those confirmations are serialised on stock CMUX command channel 10, apart from command
channel 1, data 4, radio 9 and both notification channels, and the confirmation's own final reply is consumed before
another command. The stock trace uses `mtk_ct_volte_support=1` on this device. Verified on the phone: IMS registers
with the stock RIL under Debian at every boot; calls and texts go over it.

Robustness: a dead daemon restarts the whole stack (like the ready trigger). If `volte_md_status` never reports (no
`/dev/ccci_mdx_sta`), the stack starts anyway 60 s after the modem frontend is up. `flip-ims start` runs at the end of
`flip-modem up`, `flip-ims stop` in the modem stop paths; `volte_md_status` comes from the stock `vendor.img` `/bin/`. Log: the supervisor and the vendor daemons write to `/var/log/android-shim.log` (bounded collector); `flip-ims status`.
