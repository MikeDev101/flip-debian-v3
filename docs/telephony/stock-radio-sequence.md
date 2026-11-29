# The stock Android radio bring-up, AT by AT (model this, nothing else)

Extracted from the stock `libmtk-ril.so` (per-handler AT strings, in order; raw extract `stock-ril-at-extract.txt`).
Since the stock RIL starts first and sends these itself ([Q](Q-ril-first-boot-order.md)), this matters for the
bootstrap frontend (the fallback), whose original command list differed from stock in ways that break a Verizon
(SBP 12) attach:

| stock Android | the original bootstrap list | why it matters |
|---|---|---|
| radio on: **`AT+EFUN=<sim mode>`** (`bootupSetRadioPower`, `requestRadioPower`); radio off `AT+EFUN=0`; `AT+CFUN?` is only ever **queried** | `AT+CFUN=1` / `CFUN=4` | MTK multi-SIM radio power is per-SIM via EFUN; the modem's VZW attach handler rejects locally on `RF is off, reject` |
| data attach: **`AT+EGTYPE=4`** (`handleDataConnectionAttachRequest`); `EGTYPE=0,1` / `EGTYPE=5` are the **detach** requests | `AT+EGTYPE=0,1` (EGTYPE? = 0) | we are explicitly asking the modem to detach PS |
| `AT+ICCID=1`, `AT+ESIMS=1` at boot (`RmcRadioRequestHandler` ctor) | not sent | modem attach handler: `not get ICCID, reject` |
| `AT+EIAREG=1`, `AT+ECCAUSE=1` (`RmcDcPdnManager::initAtCmds`) | added only for diagnosis | attach/reject reporting |
| `AT+EDSBP=<persist.vendor.radio.mtk_dsbp_support>` = 2 | same | keep (stock) |
| APN table `EAPNLOCK/EAPNSET/EAPNLOCK=0` (`requestSyncApnTable`) | sent by flip-carrier ([A2](A2-attach-apn.md)) | |
| IMS: `AT+CIREG=2`, `AT+CIREP=1`, `AT+ECFGSET="report_eimsreginfo_urc","1"`, `AT+EIMSESS=1`, `AT+EIMSCFG=1,0,0,0,1,1`, `AT+EIMS=1` + volte daemons | none | `flip-ims` (B) |

## Stock order (one SIM in slot 1)

    ATE0Q0V1
    AT+CMEE=1
    AT+CMER=1,0,0,2,0
    AT+EBOOT=1
    AT+ICCID=1
    AT+ESIMS=1
    AT+ECFGSET="disable_sms", "0"
    AT+EIAREG=1
    AT+ECCAUSE=1
    AT+EDSBP=2                          # persist.vendor.radio.mtk_dsbp_support
    (SIM ready, IMSI)  APN table: AT+EAPNLOCK=1 … AT+EAPNLOCK=0 ; AT+EIAAPN=…
    IMS: AT+ECFGSET="mtk_ct_volte_support","0", AT+CIREG=2, AT+CIREP=1,
         AT+ECFGSET="report_eimsreginfo_urc","1", AT+EIMSESS=1,
         AT+EIMSCFG=1,0,0,0,1,1, AT+EIMSVOLTE=1, AT+EIMS=1   (flip-ims starts the daemons)
    AT+EFUN=1                           # radio on, SIM1 bit (sim mode bitmask)
    AT+EGTYPE=4                         # data attach request (stock "data enabled")
    AT+COPS=0 / AT+EOPS=0               # only if not already automatic

`flip-ims` re-attaches with `AT+EFUN=0` → `AT+EFUN=1` (stock radio power), not CFUN. `FLIP_SIM_MODE` (default 1) is the EFUN bitmask.
