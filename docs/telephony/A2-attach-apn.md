# A2: Initial-attach APN and the Gen93 modem APN table

`flip-carrier` picks the initial-attach APN by the `ia` type and programs the modem's own APN table, as the stock RIL
does. Tests: `tools/telephony/test_flip_carrier_ia.py`, `tests/test_carrier.py`.

## The initial-attach APN

The initial attach must not use the **default** profile (`vzwinternet`): both data sources say the Verizon-family
initial-attach APN is the **IMS APN**:

- AOSP APN DB (`carriers.json`): `IMS` type **`ims,ia`**; `VZWINTERNET` type `default,ia,supl`
- The US Mobile override (carrier 2641): `VZWIMS` type **`ims,ia`**; `vzwinternet` type
  **`default,supl`** (no `ia`)

For the selected US Mobile profile set, the only `ia` APN is `VZWIMS`. Android picks the
initial-attach APN by the `ia` type; `ia_profile()` takes the profile whose types include `ia`, preferring ims, then
default, then mms, and falls back to default when none has `ia`.

## The modem APN table

On MediaTek Gen93 the RIL provisions APNs into the modem itself, and the modem
chooses the initial attach ("self IA") from that table. Exact sequence, from
`libmtk-ril.so` `RmcDcCommonReqHandler::requestSyncApnTable` (0x1aeeb8,
string references traced in order):

```
AT+EAPNLOCK=1
AT+EAPNSET                                   (clear table)
[AT+EPDNCFG="ims_mtu",N]  [AT+EPDNCFG="eims_mtu",N]       (optional)
per APN:  AT+EAPNSET="<apn>",1,"<user>","<password>"
          AT+EAPNSET="<apn>",2,"type=<types>;protocol=<p>;roaming_protocol=<rp>;authtype=<a>;
                carrier_enabled=<0|1>;max_conns=<n>;max_conns_time=<t>;wait_time=<w>;
                bearer_bitmask=<b>;inactive_timer=<i>"
if no IMS APN: AT+EAPNSET="ims",1,"","" + AT+EAPNSET="ims",2,"type=ims;protocol=IPV4V6;..."
AT+EAPNLOCK=0
-> RFX_MSG_EVENT_QUERY_SELF_IA
```

The stock RIL refuses `*` ("support all types") APNs. `apn_table_commands()` builds this sequence and `apply()` sends
it after CGDCONT and before EIAAPN, always unlocking (`AT+EAPNLOCK=0`) on failure. Bearer bitmasks in the stock XML's
`"13|14|20"` form are accepted.

Generated table for US Mobile (from the tests):

```
AT+EAPNLOCK=1
AT+EAPNSET
AT+EAPNSET="vzwinternet",1,"",""
AT+EAPNSET="vzwinternet",2,"type=default,supl;protocol=IPV4V6;roaming_protocol=IPV4V6;authtype=0;carrier_enabled=1;max_conns=0;max_conns_time=0;wait_time=0;bearer_bitmask=0;inactive_timer=0"
AT+EAPNSET="VZWIMS",1,"",""
AT+EAPNSET="VZWIMS",2,"type=ia,ims;protocol=IPV4V6;roaming_protocol=IPV4V6;authtype=0;carrier_enabled=1;..."
AT+EAPNSET="VZWAPP",1,"",""
AT+EAPNSET="VZWAPP",2,"type=cbs,mms;..."
AT+EAPNLOCK=0
AT+EIAAPN="VZWIMS",0,"IPV4V6","IPV4V6",0,"",""
```

It runs after the modem is on the right SBP ([A](A-registration-sbp.md)), with CFUN=1 and `AT+COPS=0`; `AT+EREGINFO=1`
URCs (`+EIAREG`, `+EMMRRS`) and `AT+CEREG?` show the attach. With this table the test line registers with IMS.

Open: the `type` order (`ia,ims`, sorted) differs from Android's (`ims,ia`), which the modem accepts on this line;
`bearer_bitmask=0` means "any", while the stock RIL may compute LTE-only masks through `adjustBearerBitmask`.
