# A4: Carrier compatibility from this phone's stock APN database

This phone's Android shipped its own `/system/etc/apns-conf.xml` (TCL/MediaTek curated,
3177 rows, 982 networks). Our `carriers.json` is the generic AOSP set. Neither is a
superset: 164 networks exist only in stock, and our set has networks stock lacks. Stock
also carries the carrier-required modem APNs (Verizon: `VZWINTERNET` default,dun,
`VZWADMIN` fota (class 2), `IMS` ims,ia, `VZWAPP` cbs,mms, emergency rows; Visible
GID variants `VSBL*`).

`tools/telephony/merge-apn-db.py STOCK.xml carriers.json OUT.json`: stock rows are
authoritative per MCC+MNC (as on this phone's Android); AOSP rows fill networks stock
lacks; the carrier-id rules section is unchanged; stock rows are tagged `"source":"stock"`.
Further stock files (other Flip 2 models, `FILE=LABEL`, newest first) only add networks no earlier stock source
covers, tagged `"stock_build"` (for example 708-02 from the 4058R NH7A build;
[multi-model](../../tools/platform/multi-model/README.md)).

Measured with the current `flip-carrier select` + `apn_table_commands`, one IMSI per network:

| DB | networks | select OK | with IMS APN | with MMS APN |
|---|---|---|---|---|
| carriers.json | 1272 | 1272 | 312 | 805 |
| **merged** | **1436** | **1436** | **733** | **962** |

US Mobile (override 2641) produces the same modem table on both (vzwinternet, VZWIMS,
VZWAPP, VZWADMIN, VZWEMERGENCY). The merged database is installed as `/usr/share/flip/carriers.json`.

## The product partition's APN file

Stock `super.img` → `product` partition has its own `/product/etc/apns-conf.xml` (2.9 MB, 7731 rows,
1216 networks; the system one is 693 KB). Android 11's TelephonyProvider (and the stock
MtkTelephonyProvider, which references `getProductDirectory` + `etc/apns-conf.xml`) uses the product
file when present. The merge now uses it:

| DB | networks | select + modem table OK | with IMS APN | with MMS APN |
|---|---|---|---|---|
| carriers.json (AOSP) | 1272 | 1272 | 312 | 805 |
| **product apns-conf merged** | **1579** | **1579** | **652** | **1039** |

Bitmask normalisation (as Android's `ServiceState.getBitmaskFromString`): the stock XML stores
`bearer_bitmask` / `network_type_bitmask` as `"13|14|20"` (technology numbers, `""` = all);
a plain `int()` fails on them for 1148 networks. The merge converts each to `sum(1 << (n-1))` and drops empty ones, and
`flip-carrier` also accepts the `|` form.
Super layout (liblp, parsed directly): `product` 83 MB, `vendor` 207 MB, `system` 1.4 GB (no system_ext).
