# All-carrier data tables in the stock firmware (use these, never per-SIM hard-coding)

Every fix works for every carrier. These stock tables carry the per-operator/per-country
behaviour; each must be used by this port.

| Stock data | Content | Used? | Use |
|---|---|---|---|
| `/product/etc/apns-conf.xml` (7731 rows, 1216 networks) | APNs incl. MVNO GID/SPN/IMSI variants | **yes** (merged, 1579 networks) | keep regenerated |
| `/vendor/etc/vendor-apns-conf.xml` (52 rows) | **emergency ("SOS") APNs per network** (LTE + Wi-Fi), `type=emergency` | extracted for the RIL, which reads it | stock `updateMdDefaultEmergencyApn` also syncs it to the modem as the emergency APN (`AT+EAPNSET="",…` type emergency); not done |
| `/vendor/etc/ecc_list.xml` + `ecc_list_OP01/02/09/12/17/18/20/236.xml` + `ecc_list_preference.xml` (253 entries) | emergency numbers per MCC/PLMN, with/without SIM, service categories | **yes**: extracted for the stock RIL, which builds its emergency list from them ([emergency-stock-data](../telephony/emergency-stock-data.md)) | |
| `virtual-spn-conf-by-{efgid1,efpnn,efspn,imsi}.xml`, `spn-conf-op09.xml` | carrier **display name** for MVNOs (e.g. US Mobile vs Verizon) | **no** | network name display ([O](../telephony/O-operator-name.md)) |
| `/product/etc/plmn-list.conf` (52 KB) | network operator names by PLMN | **no** | network name display, manual network selection |
| `operator_map_list` (CarrierExpress, 399 ranges) + `usp-content-OP*.txt` | operator pack + SBP; **no pack → OP00 / SBP 0** (stock `getRefinedOperator`) | **yes** | `flip-carrier-pack`; tests include a 403-operator sweep |
| AOSP CarrierConfig `httpParams` + stock FPMessaging lists | MMS HTTP headers per carrier (21 ids, 76 operators) | **yes** (MMS) | |
| OP07/08/12/20 TeleService/Ims plugins, MtkTelephonyProvider | per-operator call/IMS/SS rules | **no** | not extracted |

## IMS feature config per carrier

Stock `ImsService.apk` `ImsConfigUtils.triggerSendCfg` computes `AT+EIMSCFG`, per SIM (bit `phoneId` of each
property):

| EIMSCFG field | stock source |
|---|---|
| volte | `persist.vendor.mtk.volte.enable` (operator pack; forced on if carrier config disallows turning IMS off) |
| vilte | `persist.vendor.mtk.vilte.enable` |
| vowifi | `persist.vendor.mtk.wfc.enable` |
| viwifi | `persist.vendor.mtk.viwifi.enable` |
| sms, eims | `persist.vendor.ims_support` |

`flip-ims-watch` reads these from the loaded pack properties at IMS enable and after any pack change
([ims-event-supervision](../telephony/ims-event-supervision.md)); vilte, vowifi and viwifi are reported as 0 because the
video-call and Wi-Fi-calling services do not run. OP00 (open market) sets volte=1, so VoLTE is attempted on every
carrier the pack allows, as stock does.
