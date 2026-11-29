# Shared by the shell checks in checks/ (sourced, never run on its own). One line per item,
# "PASS|FAIL|INFO|TODO  item  text"; exit status = number of FAIL lines (call finish). TODO = not checked by a machine, never a pass.
#
# Every file is read under FLIP_ROOT (empty on the phone), so the host tests (test_regress_checks.py) can point a
# check at a fixture tree: FLIP_ROOT=/tmp/x makes /proc/1/comm be read from /tmp/x/proc/1/comm.
R=${FLIP_ROOT:-}
fails=0
say() { printf '%-5s %-22s %s\n' "$1" "$2" "$3"; [ "$1" = FAIL ] && fails=$((fails + 1)); return 0; }
finish() { exit "$fails"; }
mode() { stat -c %a "$1" 2>/dev/null; }
is_number() { case "$1" in '' | *[!0-9]*) return 1 ;; esac; return 0; }
# Last value of a property in the vendor property file (/run/android-props, written by flip-android and android-shim).
prop() { sed -n "s/^$1=//p" "$R/run/android-props" 2>/dev/null | tail -n 1; }

# The pid of a process with this exact name (kernel comm), the first one found; status 1 when none. Read from /proc
# directly: a missing pgrep must never read as "not running".
pid_of() {
	for comm in "$R"/proc/[0-9]*/comm; do
		[ -r "$comm" ] || continue
		read -r name 2>/dev/null < "$comm" || continue
		[ "$name" = "$1" ] && { comm=${comm%/comm}; echo "${comm##*/}"; return 0; }
	done
	return 1
}
running() { pid_of "$1" > /dev/null; }
# A missing text tool would turn "no match" into a PASS: stop without a result line instead (BROKEN in the runner).
need_tools() {
	for tool in "$@"; do
		command -v "$tool" > /dev/null 2>&1 || { echo "missing tool: $tool" >&2; exit 2; }
	done
}
# A check that cannot see any process must not report every service as stopped: it stops without a result line,
# which the runner records as BROKEN.
need_proc() {
	for comm in "$R"/proc/[0-9]*/comm; do [ -r "$comm" ] && return 0; done
	echo "cannot read any process under $R/proc" >&2
	exit 2
}
