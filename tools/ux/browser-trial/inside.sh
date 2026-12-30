#!/bin/bash
# inside.sh ENGINE URL NAME SECONDS : one start; time, cpu, memory and picture hash every ~2 s
. /t/env.sh; mkdir -p /t/out; L=/t/out/$1-$3
now(){ awk '{print $1}' /proc/uptime; }
CG=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)
c(){ awk '/usage_usec/{print $2/1e6}' $CG/cpu.stat; }
c0=$(c); t0=$(now); prev=; rm -rf /tmp/x/*
dbus-run-session cage -- sh -c "wlr-randr --output HEADLESS-1 --custom-mode 240x264 >/dev/null 2>&1; exec $C" >$L.log 2>&1 &
while :; do sleep 1.5
 e=$(awk "BEGIN{printf \"%.0f\",$(now)-$t0}"); export WAYLAND_DISPLAY=$(ls /tmp/x 2>/dev/null | grep -m1 '^wayland-[0-9]*$')
 grim /tmp/s.png 2>/dev/null; h=$(md5sum </tmp/s.png | cut -c1-6)
 if [ "$h" != "$prev" ]; then cp /tmp/s.png $L-$(printf %03d $e).png; prev=$h; echo -n "[$e s $h cpu $(awk "BEGIN{printf \"%.0f\",$(c)-$c0}")] "; fi
 [ $e -ge $4 ] && break; done; echo
echo "$1 $3 end: cpu=$(awk "BEGIN{printf \"%.1f\",$(c)-$c0}")s anon=$(awk '/^anon /{print int($2/1048576)}/^shmem /{print "+shm " int($2/1048576)}' $CG/memory.stat | xargs)MB current=$(($(cat $CG/memory.current)/1048576))MB peak=$(($(cat $CG/memory.peak)/1048576))MB oom=$(awk '/oom_kill /{print $2}' $CG/memory.events)"
pkill -TERM -f 'firefox-esr|gtk.py'; sleep 8; pkill cage; sleep 2; pkill -KILL -f 'firefox-esr|gtk.py|WebKit'; sleep 1; rm -rf /tmp/x/*; true
