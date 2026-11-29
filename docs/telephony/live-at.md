# Live modem diagnostics on the factory SBP

Captured before the operator pack was applied (the modem on its factory SBP 8; [A](A-registration-sbp.md)).
SIM: US Mobile Warp, MCC/MNC 311/480, carrier ID 2641. Subscriber identifiers, the IMEI, tracking-area codes and
cell ids are redacted. Captured on `/dev/radio/pttycmd2`
with native RIL stopped; stock gsm0710muxd owns `/dev/ttyC0`.

### AT+CEER

```text
+CEER: 16,CM_NORMAL_CALL_CLR

OK
```

### AT+ESBP?

```text
+ESBP: 8,65535,"8480801808F4D35D907016200118F800F0090681A387400308008004407008BC0200620C311C088550028048104C5304143000000000072881225F785248500AC080C59508201286B7CB444412430840286D4400008100200000400017060C0000010014400180000029A00003000000406120110000000700","020112000C0002043900FF04010CFF00000000000010000100FFFE050A460101010000000101011E00010A0006000F033C0300080300180601001700000000001400"

OK
```

### AT+EDSBP?

```text
+EDSBP: 2

OK
```

### AT+EPOC?

```text
ERROR
```

### AT+CEREG?

```text
+CEREG: 3,0,"<tac>","<cell>",7,0,0

OK
```

### AT+ERAT?

```text
+ERAT: 7,0,6,4,0

OK
```

### AT+EIMS?

```text
ERROR
```

### AT+EIMSVOLTE?

```text
ERROR
```

### AT+CGDCONT?

```text
+CGDCONT: 3,"IPV4V6","VZWAPP","",,,,,,,,,,

+CGDCONT: 2,"IPV4V6","VZWIMS","",,,,,,,,,,

+CGDCONT: 1,"IPV4V6","vzwinternet","",,,,,,,,,,

OK
```

### AT+CFUN?

```text
+CFUN: 1

OK
```

### AT+CGSN

```text
IMEI redacted; 15-digit nonzero identity present
```

## Operator scan

```text
+COPS: (1,"311480","311480","311480","<tac>",7),(1,"310410","310410","310410","<tac>",7),(3,"313100","313100","313100","<tac>",7),(1,"310260","310260","310260","<tac>",7),,(0-3),(0-2)
OK
```

Manual `AT+COPS=1,2,"311480",7` returned `+CME ERROR: unknown`;
immediate CEREG was `3,3,"FFFF","0FFFFFFF",0,0,0`. CEER then was `0,NONE`.
A later query returned CEREG state 0 on LTE, as captured above.

## Native RIL SBP log excerpts

```text
log D/ccci_mdinit: (1):Read 2 bytes from /mnt/vendor/nvdata/APCFG/APRDCL/CXP_SBP,sbp_id:08
log I/ccci_mdinit: (1):Get: usp_sbp=8
log I/ccci_mdinit: (1):SBP_SUB_ID:persist.vendor.operator.subid not exist
log I/ccci_mdinit: (1):set md boot data:mdl=0 sbp=8 dbg_dump=-1 sbp_sub=0
log D/ccci_mdinit: (1):Read 2 bytes from /mnt/vendor/nvdata/APCFG/APRDCL/CXP_SBP,sbp_id:08
log I/ccci_mdinit: (1):Get: usp_sbp=8
log I/ccci_mdinit: (1):SBP_SUB_ID:persist.vendor.operator.subid not exist
log I/ccci_mdinit: (1):set md boot data:mdl=0 sbp=8 dbg_dump=-1 sbp_sub=0
log D/ccci_mdinit: (1):Read 2 bytes from /mnt/vendor/nvdata/APCFG/APRDCL/CXP_SBP,sbp_id:08
log I/ccci_mdinit: (1):Get: usp_sbp=8
log I/ccci_mdinit: (1):SBP_SUB_ID:persist.vendor.operator.subid not exist
log I/ccci_mdinit: (1):set md boot data:mdl=0 sbp=8 dbg_dump=-1 sbp_sub=0
log D/ccci_mdinit: (1):Read 2 bytes from /mnt/vendor/nvdata/APCFG/APRDCL/CXP_SBP,sbp_id:08
log I/ccci_mdinit: (1):Get: usp_sbp=8
log I/ccci_mdinit: (1):SBP_SUB_ID:persist.vendor.operator.subid not exist
log I/ccci_mdinit: (1):set md boot data:mdl=0 sbp=8 dbg_dump=-1 sbp_sub=0
log D/ccci_mdinit: (1):Read 2 bytes from /mnt/vendor/nvdata/APCFG/APRDCL/CXP_SBP,sbp_id:08
log I/ccci_mdinit: (1):Get: usp_sbp=8
log I/ccci_mdinit: (1):SBP_SUB_ID:persist.vendor.operator.subid not exist
log I/ccci_mdinit: (1):set md boot data:mdl=0 sbp=8 dbg_dump=-1 sbp_sub=0
log D/ccci_mdinit: (1):Read 2 bytes from /mnt/vendor/nvdata/APCFG/APRDCL/CXP_SBP,sbp_id:08
log I/ccci_mdinit: (1):Get: usp_sbp=8
log I/ccci_mdinit: (1):SBP_SUB_ID:persist.vendor.operator.subid not exist
log I/ccci_mdinit: (1):set md boot data:mdl=0 sbp=8 dbg_dump=-1 sbp_sub=0
log I/AT: [0] AT> AT+ESBP=5,"SBP_ETWS_FOR_AOSP_DESIGN",1 (RIL_CMD_RADIO_9 tid:3006808512)
log I/AT: [0] AT> AT+EDSBP=2 (RIL_CMD_RADIO_9 tid:3006808512)
log I/AT: [0] AT> AT+EPOC (RIL_CMD_RADIO_9 tid:3006808512)
log I/AT: [0] AT> AT+ESBP=7,"SBP_DISABLE_AUTO_RETURN_PRE_RPLMN" (RIL_CMD_READER_1 tid:3022598592)
log I/AT: [0] AT< +ESBP: 0 (RIL_CMD_READER_1, tid:3023651264)
log I/AT: [0] AT> AT+ESBP=7,"SBP_T_PLUS_W" (RIL_CMD_RADIO_9 tid:3007627712)
log I/AT: [0] AT> AT+ESBP=7,"SBP_GEMINI_LG_WG_MODE" (RIL_CMD_RADIO_9 tid:3007627712)
log I/AT: [0] AT< +ESBP: 0 (RIL_CMD_RADIO_9, tid:3008680384)
log I/AT: [0] AT> AT+ESBP=5,"SBP_ETWS_FOR_AOSP_DESIGN",1 (RIL_CMD_RADIO_9 tid:3007627712)
log I/AT: [0] AT> AT+EDSBP=2 (RIL_CMD_RADIO_9 tid:3007627712)
log I/AT: [0] AT> AT+EPOC (RIL_CMD_RADIO_9 tid:3007627712)
log I/AT: [0] AT> AT+ESBP=7,"SBP_DISABLE_AUTO_RETURN_PRE_RPLMN" (RIL_CMD_READER_1 tid:3022365120)
log I/AT: [0] AT< +ESBP: 0 (RIL_CMD_READER_1, tid:3023417792)
log I/AT: [0] AT< +ESBP: 1 (RIL_CMD_RADIO_9, tid:3008360896)
log I/AT: [0] AT> AT+ESBP=7,"SBP_GEMINI_LG_WG_MODE" (RIL_CMD_RADIO_9 tid:3007308224)
log I/AT: [0] AT< +ESBP: 0 (RIL_CMD_RADIO_9, tid:3008360896)
log I/AT: [0] AT> AT+ESBP=5,"SBP_ETWS_FOR_AOSP_DESIGN",1 (RIL_CMD_RADIO_9 tid:3007308224)
log I/AT: [0] AT> AT+EDSBP=2 (RIL_CMD_RADIO_9 tid:3007308224)
log I/AT: [0] AT> AT+EPOC (RIL_CMD_RADIO_9 tid:3007308224)
log I/AT: [0] AT> AT+ESBP=7,"SBP_DISABLE_AUTO_RETURN_PRE_RPLMN" (RIL_CMD_READER_1 tid:3022045632)
log I/AT: [0] AT< +ESBP: 0 (RIL_CMD_READER_1, tid:3023098304)
```
