#!/bin/sh
# All UI rule checks in one command (docs/ui/STANDARD.md). Exit status = total findings.
#   tools/ui-checks.sh            softkeys + wording + shared-component allowance on build/gui/*.c, clipping on docs/ui previews,
#                                 no new copy-paste (tools/dup-lint.py)
# Run before every interface commit and at the end of tools/ui-previews-all.sh.
R=$(cd "$(dirname "$0")/.." && pwd)
total=0
for check in ui-softkey-lint.py ui-text-lint.py ui-clip-lint.py ui-component-lint.py; do
	out=$(python3 -I "$R/tools/$check"); n=$?
	[ "$n" -eq 0 ] || printf '%s\n' "$out"
	total=$((total + n))
done
out=$(python3 -I -B "$R/tools/dup-lint.py"); n=$?
[ "$n" -eq 0 ] || printf '%s\n' "$out"
total=$((total + n))
echo "ui-checks: $total finding(s)"
exit "$total"
