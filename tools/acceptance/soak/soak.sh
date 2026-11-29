#!/bin/bash
# Soak run on the phone: tools/acceptance/soak/soak.sh start [HOURS] | fetch | stop
# start: the sampler runs detached on the phone (one sample every 10 minutes, default 24 h) and survives this
# shell; fetch: copies the samples here and judges them (report.py); stop: ends the sampler and removes its files.
set -euo pipefail
here=$(dirname "$(realpath "$0")"); . "$here/../../flip-lib.sh"
dir=/var/lib/flip-soak
case "${1:-}" in
start)
	hours=${2:-24}; count=$((hours * 6 + 1))
	# Only the sampler goes to the background: a backgrounded list would read the script from /dev/null (2026-11-19:
	# "started" was printed twice while an empty script ran nothing). Started means running and one sample written.
	flip_ssh "set -e; mkdir -p $dir; cat > $dir/sample.sh; rm -f $dir/samples.txt
		setsid sh $dir/sample.sh $dir/samples.txt 600 $count </dev/null >/dev/null 2>&1 &
		sleep 5; pgrep -f '[s]h $dir/sample.sh' >/dev/null && grep -q '^T ' $dir/samples.txt && echo started: $count samples" \
		< "$here/sample.sh" | grep . || { echo "soak: the sampler is not running on the phone" >&2; exit 1; } ;;
fetch)
	out=${2:-$(mktemp -d)/samples.txt}
	flip_ssh "cat $dir/samples.txt" > "$out"
	echo "samples: $out"; python3 -I "$here/report.py" "$out" ;;
stop)
	# the sampler is a session leader (setsid): end its group, its sleep too (a plain pkill left the sleep running)
	flip_ssh "for p in \$(pgrep -f '[s]h $dir/sample.sh'); do kill -- -\$p 2>/dev/null; done; rm -rf $dir" ;;
*) echo "usage: soak.sh start [HOURS] | fetch [FILE] | stop" >&2; exit 2 ;;
esac
