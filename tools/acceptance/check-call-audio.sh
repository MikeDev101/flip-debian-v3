#!/bin/sh
# Read-only look at the audio path WHILE A REAL CALL IS UP, to tell apart the reasons an earpiece can be silent
# (field report 2026-11-17; docs/telephony/stock-audio-debian.md):
#   A. our audio service never opened the speech route          -> "service"  line
#   B. the route is open but no speech PCM is running (digital)  -> "pcm"      lines
#   C. the analog earpiece path is off or at its floor           -> "mixer"    lines
#   D. all of that is right: modem downlink, the unit, or the far end (needs ears and the HAL log)
#   Run ON THE PHONE as root during a call:   check-call-audio.sh        (run it again after "speaker")
# One line per check: PASS / FAIL / INFO / TODO. Exit status = number of FAIL. Changes nothing: no mixer write,
# no audio command other than `status`, no call action, nothing audible, no number or identity printed.
# This is not an acoustic test: PASS on every line still does not mean anyone can hear anything.
set -u
AUDIO=${FLIP_AUDIO_STATUS:-flip-audio-native status}
ASOUND=${FLIP_ASOUND:-/proc/asound}
CALLS=${FLIP_CALLS:-/run/flip-modem.sock.calls}
DEVICE=${FLIP_DEVICE_DIR:-/run/flip-device}
MIXER=${FLIP_AMIXER:-amixer}
VOLUME=${FLIP_VOLUME_FILE:-/etc/flip/volume}
fails=0
say() { printf '%-5s %-9s %s\n' "$1" "$2" "$3"; [ "$1" = FAIL ] && fails=$((fails + 1)); return 0; }

# Is there a call at all? States 0-3 are active, dialing, alerting (4-5 incoming/waiting). Numbers are not printed.
states=$(sed -n 's/^+FLIPCALL: \([0-5]\),.*/\1/p' "$CALLS" 2>/dev/null | tr '\n' ' ')
if [ ! -r "$CALLS" ]; then say TODO call "no call list at $CALLS: confirm by eye that a call is connected"
elif [ -z "$states" ]; then say FAIL call "no call in the radio's list: run this during a connected call"
else say INFO call "states: $states(0 active, 2 dialing, 3 alerting, 4 incoming)"; fi

# A. the service's own state
status=$($AUDIO 2>/dev/null | head -1)
route=$(printf '%s\n' "$status" | sed -n 's/.*\bcall=\([0-9]\).*/\1/p')
case "$route" in
1) say PASS service "speech route open on the earpiece ($status)" ;;
2) say PASS service "speech route open on the loudspeaker ($status)" ;;
0) say FAIL service "no speech route although a call is expected ($status): cause A" ;;
*) say FAIL service "audio service gave no status: cause A" ;;
esac
published=$(cat "$DEVICE/earpiece" 2>/dev/null)
[ -n "$published" ] && say INFO service "earpiece flag for transmit-power limits: $published"

# B. which PCM streams are running right now
running=0; seen=0
for state in "$ASOUND"/card*/pcm*/sub*/status; do
	[ -r "$state" ] || continue
	seen=$((seen + 1))
	grep -q '^state: RUNNING' "$state" 2>/dev/null || continue
	running=$((running + 1))
	info=${state%/status}/info
	name=$(sed -n 's/^name: //p' "$info" 2>/dev/null | head -1); id=$(sed -n 's/^id: //p' "$info" 2>/dev/null | head -1)
	stream=$(sed -n 's/^stream: //p' "$info" 2>/dev/null | head -1)
	say INFO pcm "running: ${id:-?} / ${name:-?} (${stream:-?}) ${state#"$ASOUND"/}"
done
if [ "$seen" -eq 0 ]; then say TODO pcm "no PCM status files under $ASOUND: not checked"
elif [ "$running" -eq 0 ]; then
	case "$route" in 1|2) say FAIL pcm "route open but no PCM stream is running: cause B (speech not started)" ;; *) say INFO pcm "no PCM stream running" ;; esac
elif [ "$running" -lt 2 ]; then say INFO pcm "one stream running: a call normally shows playback and capture of the speech device"
else say PASS pcm "$running streams running (expect the modem speech device in both directions)"; fi

# C. the analog path (values only; `amixer cget` reads)
value() { $MIXER cget name="$1" 2>/dev/null | sed -n 's/.*: values=\([0-9]*\).*/\1/p' | head -1; }
if ! command -v "${MIXER%% *}" >/dev/null 2>&1; then say TODO mixer "no ${MIXER%% *} here: not checked"
else
	amp=$(value Voice_Amp_Switch); twoinone=$(value Receiver_Speaker_Switch); speaker=$(value Speaker_Amp_Switch)
	external=$(value Ext_Speaker_Amp_Switch); gain=$(value Handset_PGA_GAIN); hac=$(value Hac_Switch)
	say INFO mixer "Voice_Amp=${amp:-?} Receiver_Speaker=${twoinone:-?} Speaker_Amp=${speaker:-?} Ext_Speaker_Amp=${external:-?} Handset_PGA index=${gain:-?} Hac=${hac:-?}"
	if [ "$route" = 1 ]; then
		if [ -z "$amp" ]; then say TODO mixer "Voice_Amp_Switch not readable: not checked"
		elif [ "$amp" = 1 ]; then say PASS mixer "earpiece amplifier on"
		else say FAIL mixer "earpiece amplifier off with the route on the earpiece: cause C"; fi
		if [ -z "$gain" ]; then say TODO mixer "Handset_PGA_GAIN not readable: not checked"
		elif [ "$gain" -ge 19 ]; then say FAIL mixer "earpiece gain at its floor (index $gain = -40 dB): cause C"
		else
			# The level the audio service derives from the stored volume (floor rule, default 4), and the earpiece
			# gain the stock tables give that level: narrowband 18 16 13 10 7 4 1, wideband 18 17 14 11 8 5 2
			# (control index; docs/ui/volume.md). Which band the call uses is not known here: either is accepted.
			stored=$(sed -n '1s/^\([0-9][0-9]*\)$/\1/p' "$VOLUME" 2>/dev/null)
			if [ -n "$stored" ] && [ "$stored" -le 100 ]; then level=$((stored * 7 / 100 + 1)); [ "$level" -le 7 ] || level=7; else level=4; fi
			narrow=$(echo 18 16 13 10 7 4 1 | cut -d' ' -f"$level"); wide=$(echo 18 17 14 11 8 5 2 | cut -d' ' -f"$level")
			if [ "$gain" = "$narrow" ] || [ "$gain" = "$wide" ]; then say PASS mixer "earpiece gain index $gain ($((8 - gain)) dB) is the stock value for call level $level"
			else say FAIL mixer "earpiece gain index $gain ($((8 - gain)) dB), but call level $level should give $narrow (narrowband) or $wide (wideband): the level did not reach the analog side"; fi
		fi
	elif [ "$route" = 2 ]; then
		if [ "${speaker:-0}" = 1 ] || [ "${external:-0}" = 1 ]; then say PASS mixer "a loudspeaker amplifier is on"
		else say FAIL mixer "no loudspeaker amplifier on with the route on the loudspeaker: cause C"; fi
	fi
fi

[ "$fails" -eq 0 ] && say TODO ears "nothing above explains silence: listen (both directions), then the HAL log and the far end: cause D"
exit "$fails"
