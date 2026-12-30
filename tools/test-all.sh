#!/bin/sh
# Run tracked host-side suites under tools/ (C with ASan/UBSan, Python isolated). Builds in a temporary
# directory. Exit status = number of suites that failed or could not run.
#   tools/test-all.sh            all suites
#   tools/test-all.sh contacts   only suites whose name contains "contacts"
#   FLIP_TEST_JOBS=N             run up to N Python suites at once (default 1: one after another); each suite
#                                runs as before in its own process and temporary files, the counts are the same
# First, the inputs the selected suites read that Git does not hold are made by their tracked build steps, into build/
# as build/build-all.sh makes them (tools/test-inputs.sh; FLIP_TEST_INPUTS=check makes nothing). A suite whose input
# is still missing is not run: it is named with the input, never counted as passed.
set -u
root=$(cd "$(dirname "$0")/.." && pwd)
# Short and private whatever TMPDIR is: suites put AF_UNIX sockets under it, and their paths are limited to 108 bytes.
failed=0; ran=0; skipped=; deferred=; notrun=; held=0
if [ "${1:-}" = --py-one ]; then
	# A child of a parallel run (FLIP_TEST_JOBS): the parent's temporary directory (no trap: the parent removes it)
	# and its inputs; nothing is built here.
	tmp=$FLIP_TEST_TMP; only=; pairs=$(cat "$tmp/pairs"); absent=${FLIP_TEST_ABSENT:-}; kept=$FLIP_TEST_KEPT; needed=
else
	tmp=$(mktemp -d /tmp/flip-test.XXXXXX); trap 'rm -rf "$tmp"' EXIT
	trap 'exit 130' INT; trap 'exit 143' TERM HUP   # stopped: the EXIT trap still removes $tmp (found 2026-11-20: 2.5 GB of
	                                                    # killed runs left in /tmp filled the quota mid-suite)
	only=${1:-}
	pairs=$(sh "$root/tools/test-inputs.sh" --pairs); printf '%s\n' "$pairs" >"$tmp/pairs"
	needed=$(printf '%s\n' "$pairs" | awk -v only="$only" 'only == "" || index($1, only) { print $2 }' | sort -u)
	absent=
fi
if [ -n "$needed" ]; then
	[ "${FLIP_TEST_INPUTS:-make}" = check ] && mode=--check || mode=
	missing=$(sh "$root/tools/test-inputs.sh" $mode $needed)
	[ -z "$missing" ] || printf '%s\n' "$missing"
	absent=$(printf '%s\n' "$missing" | sed -n 's/^missing \([^:]*\):.*/\1/p' | tr '\n' ' ')
fi
CC=${CC:-cc}; FLAGS="-std=c11 -D_DEFAULT_SOURCE -D_POSIX_C_SOURCE=200809L -O1 -g -Wall -Wextra -fsanitize=address,undefined"

report() { # name status detail [Python source path: independent log identity]
	ran=$((ran + 1))
	if [ "$2" = ok ]; then printf '  ok    %-28s %s\n' "$1" "$3"; else printf '  FAIL  %-28s %s\n' "$1" "$3"; failed=$((failed + 1))
		# a failure stays diagnosable after the run removes its temporary directory (a load-dependent one cannot
		# simply be run again: 2026-11-19, py-gui failed once in a full run and passed alone, its log gone)
		[ -n "${kept:-}" ] || kept=$(mktemp -d /tmp/flip-test-failed.XXXXXX)
		if [ -n "${4:-}" ]; then
			mkdir -p "$kept/py/$4"
			printf '%s\n' "$3" >"$kept/py/$4/result"
			[ -f "$tmp/py/$4/log" ] && cp "$tmp/py/$4/log" "$kept/py/$4/log"
			[ -f "$tmp/py/$4/out" ] && cp "$tmp/py/$4/out" "$kept/py/$4/out"
		else
			[ -f "$tmp/$1.log" ] && cp "$tmp/$1.log" "$kept/"
		fi
	fi
}
c_suite() { # name dir sources...   (first source is the test)
	name=$1; dir=$root/$2; shift 2
	case $name in *"$only"*) ;; *) return ;; esac
	srcs=; for s in "$@"; do srcs="$srcs $dir/$s"; done
	if ! $CC $FLAGS -I"$dir" -o "$tmp/$name" $srcs >"$tmp/$name.log" 2>&1; then report "$name" fail "build: $(tail -1 "$tmp/$name.log")"; return; fi
	if (cd "$dir" && TMPDIR=$tmp "$tmp/$name") >"$tmp/$name.log" 2>&1; then report "$name" ok "$(tail -1 "$tmp/$name.log")"
	else report "$name" fail "$(tail -1 "$tmp/$name.log")"; fi
}
py_report() { report "$1" "$2" "$3 [$py_path]" "$py_path"; }
py_suite() { # name path
	case $1 in *"$only"*) ;; *) return ;; esac
	# Basename labels stay as selectors/input aliases. The exact tracked path is the storage identity:
	# two test_snapshot_inputs.py suites must never share a log or parallel child's result.
	py_path=$2; py_log=$tmp/py/$py_path/log
	mkdir -p "$tmp/py/$py_path" || { report "$1" fail "log directory unavailable [$2]"; return; }
	for input in $(printf '%s\n' "$pairs" | awk -v suite="$1" '$1 == suite { print $2 }'); do
		case " $absent " in *" $input "*)
			printf '  -     %-28s not run: %s is missing [%s]\n' "$1" "$input" "$2"
			notrun="$notrun $1[$2]($input)"; held=$((held + 1)); return ;;
		esac
	done
	# tests/ holds modules without a main of their own (run by path they would run nothing): unittest finds them.
	# Either way a run of no tests proves nothing and fails.
	if (case $2 in
	    tests/*) cd "$root" && TMPDIR=$tmp exec python3 -I -B -m unittest discover -s tests -p "$(basename "$2")" ;;
	    *) cd "$(dirname "$root/$2")" && TMPDIR=$tmp exec python3 -I -B "$(basename "$2")" ;;
	    esac) >"$py_log" 2>&1 && ! grep -q '^Ran 0 tests' "$py_log"
	then
		# A skipped test proved nothing: say so by name, never inside a plain "ok" (FLIP_STRICT_SKIPS=1 fails it).
		skips=$(sed -n 's/^OK (skipped=\([0-9]*\)).*/\1/p' "$py_log" | tail -1)
		if [ -n "$skips" ]; then
			skipped="$skipped $1[$2]($skips)"
			if [ -n "${FLIP_STRICT_SKIPS:-}" ]; then py_report "$1" fail "$skips test(s) skipped"; return; fi
			py_report "$1" ok "$(grep -E '^Ran ' "$py_log" | head -1), $skips SKIPPED"; return
		fi
		py_report "$1" ok "$(grep -E '^Ran |checks? passed|^OK' "$py_log" | head -1)"; else py_report "$1" fail "$(grep -vE '^$' "$py_log" | tail -1)"; fi
}

# A child of a parallel run (FLIP_TEST_JOBS): one Python suite, its report and its notes on standard output as
# tagged lines the parent counts; its log copied where the parent keeps failed logs.
if [ "${1:-}" = --py-one ]; then
	mkdir -p "$tmp/py/$3" || exit 1
	exec >"$tmp/py/$3/out" 2>&1                  # source path, read back in the suites' order
	py_suite "$2" "$3"
	[ -z "$skipped" ] || echo "SKIPPED$skipped"   # one leading space: read splits it off
	[ -z "$notrun" ] || echo "NOTRUN$notrun"
	echo "COUNT $ran $failed $held"
	exit 0
fi

c_suite contacts        tools/ux/contacts        test_contacts.c contacts.c
c_suite calculator      tools/ux/calculator      test_calc.c calc.c
c_suite low-battery     build/gui                ../../tests/test_low_battery.c
c_suite clock-timer     tools/ux/clock-timer     test_timer_rules.c timer_rules.c
c_suite nanp            tools/ux/nanp            test_nanp.c nanp.c
c_suite textutil        tools/ux/textutil        test_textutil.c textutil.c
c_suite links           tools/ux/links           test_links.c links.c
c_suite t9rules         tools/ux/t9rules         test_t9rules.c t9rules.c
c_suite datausage       tools/ux/datausage       test_datausage.c datausage.c
c_suite mmi             tools/ux/mmi             test_mmi.c mmi.c
c_suite dial-policy     tools/ux/mmi             test_dial_policy.c dial_policy.c mmi.c
c_suite stk             tools/telephony/stk      test_cat.c cat.c
c_suite wifi-sar        tools/telephony/sar      test_wifi_sar.c wifi_sar.c
c_suite emergency       tools/telephony/emergency test_ecc.c ecc.c
c_suite voicemail       tools/telephony/voicemail test_mwi.c mwi.c
c_suite atomic-file     tools/platform/atomic-file test_flip_write_file.c
c_suite read-setting    tools/platform/settings  test_flip_read_setting.c
# The same test as the phone will run it: 32-bit ARM, static, under the emulator. Without the tools it is named
# as skipped, never counted as passed.
case atomic-file-arm in *"$only"*)
	if command -v arm-linux-gnueabihf-gcc >/dev/null 2>&1 && command -v qemu-arm >/dev/null 2>&1; then
		if arm-linux-gnueabihf-gcc -std=c11 -static -O2 -Wall -Wextra -Werror -o "$tmp/atomic-file-arm" "$root/tools/platform/atomic-file/test_flip_write_file.c" >"$tmp/atomic-file-arm.log" 2>&1 \
			&& TMPDIR=$tmp qemu-arm "$tmp/atomic-file-arm" >>"$tmp/atomic-file-arm.log" 2>&1
		then report atomic-file-arm ok "$(tail -1 "$tmp/atomic-file-arm.log")"; else report atomic-file-arm fail "$(tail -1 "$tmp/atomic-file-arm.log")"; fi
	else skipped="$skipped atomic-file-arm(no ARM compiler or emulator)"; fi ;;
esac
c_suite nitz            tools/telephony/nitz     test_nitz.c nitz.c
c_suite sntp            tools/telephony/nitz     test_sntp.c sntp.c
sh_suite() { # name script   (prints "N/N checks passed" and exits non-zero on failure)
	case $1 in *"$only"*) ;; *) return ;; esac
	if sh "$root/$2" >"$tmp/$1.log" 2>&1; then report "$1" ok "$(tail -1 "$tmp/$1.log")"; else report "$1" fail "$(tail -1 "$tmp/$1.log")"; fi
}
sh_suite check-radio-start tools/telephony/boot-order/test-check-radio-start.sh
sh_suite check-gnss-runtime tools/telephony/gnss/test-check-gnss-runtime.sh
# The helper end to end (fixture root, no device writes) and the hardware-clock operation on a simulated RTC.
case nitz-tool in *"$only"*)
	# Built in a private copy: the source directory is shared with other sessions running the same target. The copy
	# keeps the tree layout, because nitz.c includes the shared settings reader by its path relative to the tree.
	n=$tmp/nitz-src/tools/telephony/nitz; mkdir -p "$n" "$tmp/nitz-src/tools/platform/settings"
	cp "$root"/tools/telephony/nitz/*.[ch] "$root"/tools/telephony/nitz/Makefile "$root"/tools/telephony/nitz/tool-test.sh "$n/"
	cp "$root"/tools/platform/settings/flip_read_setting.h "$tmp/nitz-src/tools/platform/settings/"
	if make -s -C "$n" test >"$tmp/nitz-tool.log" 2>&1; then report nitz-tool ok "$(tail -1 "$tmp/nitz-tool.log")"
	else report nitz-tool fail "$(tail -1 "$tmp/nitz-tool.log")"; fi ;;
esac
# The interface's device fixtures (tools/ui-*-test.sh: the real ARM pages, shell and apps under QEMU, each with
# stand-ins of its own). One after the other: they build from the same object files. They were run by hand only
# until 2026-11-20, and three had stopped working unnoticed; a fixture that is not run proves nothing.
if command -v qemu-arm >/dev/null 2>&1 && command -v arm-linux-gnueabihf-gcc >/dev/null 2>&1; then
	for fixture in "$root"/tools/ui-*-test.sh; do
		name=$(basename "$fixture" -test.sh)
		case $name in *"$only"*) ;; *) continue ;; esac
		if TMPDIR=$tmp "$fixture" >"$tmp/$name.log" 2>&1; then report "$name" ok "$(grep -vE '^$' "$tmp/$name.log" | tail -1 | cut -c1-70)"
		else report "$name" fail "$(grep -E 'Assertion|FAIL|error' "$tmp/$name.log" | tail -1 | cut -c1-160)"; fi
	done
else
	for fixture in "$root"/tools/ui-*-test.sh; do
		name=$(basename "$fixture" -test.sh)
		case $name in *"$only"*) printf '  -     %-28s not run: qemu-arm or the ARM compiler is missing\n' "$name"; notrun="$notrun $name(tools)"; held=$((held + 1)) ;; esac
	done
fi
c_suite signal-level    tools/telephony/signal   test_signal_level.c signal_level.c
c_suite cell-info       tools/telephony/signal   test_cell_info.c cell_info.c
c_suite data-registration tools/telephony/signal test_data_registration.c data_registration.c
if [ "$(git -C "$root" rev-parse --show-toplevel 2>/dev/null)" = "$root" ]; then
	# In a shared checkout, unreleased agent fixtures can be incomplete.
	python_tests=$(git -C "$root" ls-files -- ':(glob)tools/**/test_*.py')
else
	python_tests=$(cd "$root" && find tools -name 'test_*.py' | sort)
fi
python_tests="$python_tests $(cd "$root" && ls tests/test_*.py 2>/dev/null)"   # the GUI and daemon tests
jobs=${FLIP_TEST_JOBS:-1}
case $jobs in ''|*[!0-9]*|0) echo "FLIP_TEST_JOBS: a positive number" >&2; exit 2 ;; esac
list=$tmp/py-suites; : >"$list"
for t in $python_tests; do
	name="py-$(basename "$t" .py | sed 's/^test_//')"; case $t in tests/*) name="tests-${name#py-}" ;; esac
	# A deferred/ folder keeps the design and tests of work that was set aside; its README says why and what
	# rebuilding it needs. Its tests target code that is not in the tree, so they are named here, never run.
	case $t in */deferred/*) case $name in *"$only"*) deferred="$deferred $name" ;; esac; continue ;; esac
	if [ "$jobs" -eq 1 ]; then py_suite "$name" "$t"; else case $name in *"$only"*) echo "$name $t" >>"$list" ;; esac; fi
done
if [ "$jobs" -gt 1 ] && [ -s "$list" ]; then
	[ -n "${kept:-}" ] || kept=$(mktemp -d /tmp/flip-test-failed.XXXXXX)
	launcher_status=0; incomplete=0
	FLIP_TEST_KEPT=$kept FLIP_TEST_TMP=$tmp FLIP_TEST_ABSENT=$absent \
		xargs -P "$jobs" -L 1 sh "$0" --py-one <"$list" 2>"$tmp/parallel-python-runner.log" || launcher_status=$?
	# the same report, in the same order and words, as one at a time
	while read -r name path; do
		out=$tmp/py/$path/out
		# One planned path has one canonical completion, agreeing with its report row. Validate BEFORE
		# printing an ok row: a killed child or damaged/duplicate COUNT must never yield a partial green.
		if [ ! -f "$out" ] || ! completion=$(awk '
		    $1 ~ /^COUNT/ {
		        records++
		        if ($1 != "COUNT" || NF != 4 || $2 !~ /^[01]$/ || $3 !~ /^[01]$/ || $4 !~ /^[01]$/) bad=1
		        r=$2; f=$3; h=$4
		    }
		    /^  ok / { oks++ }
		    /^  FAIL / { fails++ }
		    /^  - / { holds++ }
		    END {
		        if (records != 1 || bad || r+h != 1 || f>r || oks != r-f || fails != f || holds != h) exit 1
		        print r, f, h
		    }' "$out"); then
			incomplete=$((incomplete + 1))
			report "$name" fail "incomplete child result [$path]" "$path"
			continue
		fi
		set -- $completion; ran=$((ran + $1)); failed=$((failed + $2)); held=$((held + $3))
		grep -E '^  (ok|FAIL|-) ' "$out"
		while read -r tag rest; do
			case $tag in
			SKIPPED) skipped="$skipped $rest" ;;
			NOTRUN) notrun="$notrun $rest" ;;
			esac
		done <"$out"
	done <"$list"
	if [ "$launcher_status" -ne 0 ]; then
		printf 'parallel Python launcher exited %s\n' "$launcher_status" >>"$tmp/parallel-python-runner.log"
		# Missing children were already counted by path. An otherwise complete batch still cannot hide
		# a launcher failure: report the runner separately rather than changing successful suite outcomes.
		if [ "$incomplete" -eq 0 ]; then report parallel-python-runner fail "launcher exited $launcher_status"
		else cp "$tmp/parallel-python-runner.log" "$kept/"; fi
	fi
	cat "$tmp/parallel-python-runner.log" >&2
	[ -n "$(ls -A "$kept" 2>/dev/null)" ] || { rmdir "$kept"; kept=; }
fi
if [ "$ran" -eq 0 ] && [ -z "$skipped" ] && [ -z "$deferred" ] && [ -z "$notrun" ]; then
	echo "No suites matched '$only'" >&2
	exit 2
fi
[ -z "$skipped" ] || echo "skipped tests (not run, prove nothing):$skipped"
[ -z "$deferred" ] || echo "deferred work, not run (see each deferred/README.md):$deferred"
[ -z "$notrun" ] || echo "not run, input missing (tools/test-inputs.sh says how to make it):$notrun"
[ -z "${kept:-}" ] || echo "logs of the failed suites: $kept"
echo "$((ran - failed))/$((ran + held)) suites passed"
exit $((failed + held))
