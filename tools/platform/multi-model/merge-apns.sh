#!/bin/bash
# The stock APN database of every Flip 2 build into build/rootfs-overlay/usr/share/flip/carriers.json
# (tools/telephony/merge-apn-db.py), from scratch: the AOSP rows of carriers.json (its stock rows dropped), then each
# build's own apns-conf.xml read from its stock super (sources.tsv): ours (the base: authoritative for every network it
# covers), the family newests, then the older builds, each adding only networks no earlier file covers.
#   merge-apns.sh [--check]     --check: make nothing, exit 1 when carriers.json would change
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../../.." && pwd)
DUMPS=${FLIP_MODEL_DUMPS:-$HOME/flip2-variants/dumps}
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
args=()
# rows in sources.tsv order of role: family (newest of each), then build; the base's own APNs are already in carriers.json
for role in base family build; do
	while IFS=$'\t' read -r family build r path; do
		[ "$r" = "$role" ] || continue
		source=$DUMPS/$path; [ "$role" = base ] && source=$ROOT/$path
		python3 -I "$ROOT/tools/lpsuper.py" extract "$source" product "$W/product.img" >/dev/null
		debugfs -R "dump /etc/apns-conf.xml $W/$build.xml" "$W/product.img" 2>/dev/null
		rm -f "$W/product.img"
		[ -s "$W/$build.xml" ] || { echo "merge-apns: no apns-conf.xml in $family $build" >&2; exit 1; }
		if [ "$role" = base ]; then args+=("$W/$build.xml"); else args+=("$W/$build.xml=$family $build"); fi
	done < <(grep -v '^#' "$HERE/sources.tsv")
done
OUT=$ROOT/build/rootfs-overlay/usr/share/flip/carriers.json
python3 -I - "$OUT" "$W/aosp.json" <<'PY'
import json, sys
db = json.load(open(sys.argv[1]))
db["apns"] = [a for a in db["apns"] if a.get("source") != "stock"]
db.pop("merge", None)
json.dump(db, open(sys.argv[2], "w"), ensure_ascii=False)
PY
python3 -I "$ROOT/tools/telephony/merge-apn-db.py" "${args[@]}" "$W/aosp.json" "$W/carriers.json" >/dev/null
if [ "${1:-}" = --check ]; then
	cmp -s "$W/carriers.json" "$OUT" || { echo "merge-apns: carriers.json is not the merge of every build" >&2; exit 1; }
	echo "merge-apns: carriers.json is the merge of every build"; exit 0
fi
cp "$W/carriers.json" "$OUT"
echo "merge-apns: carriers.json merged from ${#args[@]} stock builds"
