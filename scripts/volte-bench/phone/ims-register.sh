#!/bin/sh
# Run on the V3 after start-modem.sh and start-ims.sh: sets the modem up as the stock RIL does and lets it register to IMS.
# It dials nothing, and leaves emergency IMS off (last number of EIMSCFG). Settings land in the modem's RAM copies only.
export T=15
at() { /run/lte/imsprobe2 at "$@"; }
at 'AT+CFUN=4' 'AT+EDSBP=2' 'AT+CFUN=0'; sleep 3  # carrier profile by SIM; taken over when the SIM starts again
at 'AT+CFUN=4'; sleep 10
at 'AT+ESBP?' 'AT+CPIN?' | cut -c1-20
at 'AT+EAPNLOCK=1' 'AT+EAPNSET="",1,"",""'
at 'AT+EAPNSET="ims",2,"type=ims;protocol=IPV4V6;roaming_protocol=IPV4V6;authtype=0;carrier_enabled=1;max_conns=0;max_conns_time=0;wait_time=0;bearer_bitmask=0;inactive_timer=0"'
at 'AT+EAPNLOCK=0' 'AT+EDALLOW=1' 'AT+ECNCFG=1,0,,0' 'AT+CIREG=2'
at 'AT+EIMSVOLTE=1' 'AT+EIMSCFG=1,0,0,0,1,0' 'AT+EIMS=1' 'AT+CFUN=1'
