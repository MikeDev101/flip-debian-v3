# Which network name the phone shows: the stock rule

TCL ships its own `TctCarrierDisplayNameResolver` (tct-telephony-common), but it is selected only when
`enable_tct_carrier_display_name_resolver_bool` is set, and **no** carrier file or default in this firmware sets
it (nor its two other switches). So stock uses the AOSP 11 `CarrierDisplayNameResolver`. Rule, in priority
order:

1. **Carrier override.** If `carrier_name_override_bool` is true, show `carrier_name_string` and nothing else
   (24 stock carrier files use it: Verizon → "Verizon", AT&T, T-Mobile, Google Fi, XFINITY, Rogers, EE, …;
   already in `/run/flip/carrier-config.json`). If the override is false but `carrier_name_string` is set and
   the SIM has no SPN, that string stands in for the SPN.
2. **SIM files.** SPN from EF_SPN (flip-carrier already reads it, file 28486) with its display-condition byte:
   bit 1 = also show the network name when on the home network; bit 2 = do *not* require the SPN when roaming.
   "Roaming" for this rule = registered network not in the SIM's home/equivalent-home list and not in EF_SPDI.
   Network name: EF_PNN record selected through EF_OPL by registered PLMN (+ area code), else the first PNN
   record when on the home network.
3. **Network.** Otherwise the operator name the network sends (NITZ operator name, `AT+COPS` long alpha).
4. **No service.** "No service"; registered for emergency calls only → "Emergency calls only".

Show SPN alone, network name alone, or both as two lines, as the condition bits say (home network: SPN, plus the
network name if bit 1; roaming: network name, plus SPN unless bit 2).

Not built yet: Settings › Mobile network shows flip-carrier's APN-database carrier name (`fact("carrier")`), a database
label rather than what the SIM or carrier config says, and Home shows no network name. The plan is to compute the name
in flip-carrier at SIM setup (override and SPN are known there) and in the RIL bridge on registration changes (network
name, roaming, out of service), published as one line in the existing status file, with no daemon or polling.
