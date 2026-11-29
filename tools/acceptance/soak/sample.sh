#!/bin/sh
# Soak sampler (read-only): every INTERVAL seconds, COUNT times, append one sample to OUT:
#   T <epoch> <uptime-s>            M <MemTotal-kB> <MemAvailable-kB>
#   P <pid> <starttime-ticks> <rss-kB> <fds> <comm>   (user processes; kernel threads have no RSS)
#   F <bytes> <path>                (files in /var/log, /state/logs and /run, top level)
# One sleep per interval and nothing else: it must not change what it measures. Run by tools/acceptance/soak/soak.sh.
[ $# = 3 ] || { echo "usage: sample.sh OUT INTERVAL COUNT" >&2; exit 2; }
out=$1; interval=$2; count=$3; n=0
while [ "$n" -lt "$count" ]; do
	{
		echo "T $(date +%s) $(cut -d' ' -f1 /proc/uptime)"
		awk '/^MemTotal:/{t=$2} /^MemAvailable:/{a=$2} END{print "M", t, a}' /proc/meminfo
		for d in /proc/[0-9]*; do
			rss=$(awk '/^VmRSS:/{print $2}' "$d/status" 2>/dev/null) || continue
			[ -n "$rss" ] || continue
			start=$(cut -d')' -f2 "$d/stat" 2>/dev/null | awk '{print $20}')
			fds=$(ls "$d/fd" 2>/dev/null | wc -l)
			echo "P ${d#/proc/} $start $rss $fds $(cat "$d/comm" 2>/dev/null)"
		done
		find /var/log /state/logs /run -maxdepth 1 -type f -printf 'F %s %p\n' 2>/dev/null
	} >> "$out"
	n=$((n + 1))
	[ "$n" -lt "$count" ] && sleep "$interval"
done
echo "E $(date +%s)" >> "$out"
