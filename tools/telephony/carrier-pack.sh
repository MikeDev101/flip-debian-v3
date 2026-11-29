#!/bin/sh
# Reproduce MediaTek Carrier Express (USP) operator-pack selection on Debian.
#
#   carrier-pack.sh MCCMNC            print the Android properties the stock
#                                     CarrierExpress.apk would set for this SIM
#   carrier-pack.sh MCCMNC --write F  write them to F (e.g. /etc/flip/carrier-pack.props)
#
# Evidence (see docs/telephony/A-registration-sbp.md):
#  - CarrierExpress.apk res array operator_map_list: "mccmnc_lo, mccmnc_hi, OPnn[, sbp]"
#    getOperatorPackForSim() -> "OP"+nn ; getSbpIdForOperator() -> 4th field or nn
#  - setProperties(): applies [Property-start..end] of /system/usp/usp-content-OPnn.txt
#  - persist.vendor.mtk_usp_md_sbp_code is read by ccci_mdinit at modem boot and
#    takes precedence over nvdata APCFG/APRDCL/CXP_SBP (current value "08").
set -eu
D=$(dirname "$0")/data
[ -d "$D" ] || D=/usr/local/share/flip/carrier-pack
mccmnc=${1:?usage: carrier-pack.sh MCCMNC [--write FILE]}
line=$(awk -F', *' -v m="$mccmnc" '$1+0 <= m+0 && m+0 <= $2+0 { print; exit }' "$D/operator_map_list.txt")
[ -n "$line" ] || { echo "no operator pack for $mccmnc (OP00/open market)" >&2; exit 2; }
op=$(echo "$line" | awk -F', *' '{print $3}')
sbp=$(echo "$line" | awk -F', *' 'NF==4 {print $4} NF==3 {print $3+0}')
optr="OP$op"
props=$(sed -n '/^\[Property-start\]/,/^\[Property-end\]/p' "$D/usp-content-$optr.txt" | grep -v '^\[')
out() {
	echo "# carrier pack for SIM $mccmnc: $optr (table line: $line)"
	echo "$props"
	echo "persist.vendor.mtk_usp_md_sbp_code=$sbp"
	echo "ro.vendor.mtk_md_sbp_custom_value=$sbp"   # what this phone's legacy ccci_mdinit flow reads
}
if [ "${2:-}" = --write ]; then out > "${3:?file}"; echo "wrote ${3}"; else out; fi
