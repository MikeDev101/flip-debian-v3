#!/bin/sh
# Run on native Debian via: adb -s VORTEXV3-DIAG shell sh -s -- MODE < this-file
# MODE: pcm, capture, duplex, afe-input, afe-output. Capture requires a new WAV path.
set -eu
mode=${1:-pcm}
wave=${2:-/tmp/test.wav}
output=${3:-speaker}
case "$output" in speaker|earpiece) ;; *) echo 'Invalid output' >&2; exit 2 ;; esac
case "$mode" in
    pcm|capture|duplex) source=PCM ;;
    afe-input) source='AFE Sine I05 I06' ;;
    afe-output) source='AFE Sine O03 O04' ;;
    *) echo 'Usage: vortex-audio-diagnostic.sh pcm|capture|duplex|afe-input|afe-output' >&2; exit 2 ;;
esac
if [ "$mode" = capture ]; then
    [ "$#" -ge 2 ] && [ ! -e "$wave" ] && [ ! -L "$wave" ] || {
        echo 'Capture requires a new output WAV path; refusing to overwrite a file' >&2
        exit 2
    }
fi
lock=/run/vortex-audio-diagnostic.lock
mkdir "$lock" || { echo 'Another audio diagnostic owns the phone' >&2; exit 1; }
state=
player=
player2=
cleanup()
{
    result=$?
    trap - EXIT HUP INT TERM
    if [ -n "$player" ]; then
        kill -TERM "$player" 2>/dev/null || :
        wait "$player" 2>/dev/null || :
    fi
    if [ -n "$player2" ]; then
        kill -TERM "$player2" 2>/dev/null || :
        wait "$player2" 2>/dev/null || :
    fi
    if [ -n "$state" ]; then
        alsactl -f "$state" restore 0 || result=1
        rm -f "$state"
    fi
    echo 'AFTER'
    cat /sys/class/power_supply/battery/capacity || result=1
    # STOP must disable the AFE generator and disconnect its injection point.
    awk '/^(1dc|1f0):/' /sys/kernel/debug/regmap/11220000.audio/registers
    rmdir "$lock"
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM
battery()
{
    capacity=$(cat /sys/class/power_supply/battery/capacity)
    case "$capacity" in ''|*[!0-9]*) echo 'Invalid battery telemetry' >&2; exit 1 ;; esac
    [ "$capacity" -gt 25 ] || { echo "CUTOFF: ${capacity}%; vendor recharge required" >&2; exit 25; }
    if [ "$capacity" -le 30 ]; then echo "WARNING: battery ${capacity}%"; fi
    echo "capacity=$capacity"
}
battery
uname -a
amixer -c 0 cget name='AFE Next Playback Source' >/dev/null
state=$(mktemp /tmp/vortex-audio-mixer.XXXXXX)
alsactl -f "$state" store 0
amixer -q -c 0 cset name='AFE Next Playback Source' "$source"
amixer -q -c 0 cset name='DAC Mux' 'Normal Path'
amixer -q -c 0 cset name='Line Out Source' Playback
amixer -q -c 0 cset name='Lineout Volume' 0,0
amixer -q -c 0 cset name='Handset Volume' 0
amixer -q -c 0 cset name='Handset Source' Playback
amixer -q -c 0 cset name='Earpiece Switch' off
amixer -q -c 0 cset name='Speaker Switch' off
if [ "$output" = speaker ]; then
    amixer -q -c 0 cset name='Speaker Switch' on
else
    amixer -q -c 0 cset name='Earpiece Switch' on
fi
if [ "$mode" = capture ] || [ "$mode" = duplex ]; then
    amixer -q -c 0 cset name='Speaker Switch' off
    amixer -q -c 0 cset name='Earpiece Switch' off
    amixer -q -c 0 cset name='Mic Switch' on
    amixer -q -c 0 cset name='Mic Type Mux' ACC
    amixer -q -c 0 cset name='PGA L Mux' AIN0
    amixer -q -c 0 cset name='PGA R Mux' AIN0
    amixer -q -c 0 cset name='Mic Volume' 2,2
    if [ "$mode" = duplex ]; then
        for first_stop in playback capture; do
            pduration=4
            cduration=1
            expected=3
            remaining=/proc/asound/card0/pcm0p/sub0/status
            if [ "$first_stop" = playback ]; then
                pduration=1
                cduration=4
                expected=9
                remaining=/proc/asound/card0/pcm0c/sub0/status
            fi
            echo "DUPLEX: stopping $first_stop first"
            timeout -k 2 6 aplay -D hw:0,0 -t raw -f S16_LE -r 48000 -c 2 -d "$pduration" --period-size=2048 --buffer-size=8192 /dev/zero &
            player=$!
            timeout -k 2 6 arecord -D hw:0,0 -t raw -f S16_LE -r 48000 -c 1 -d "$cduration" --period-size=2048 --buffer-size=8192 /dev/null &
            player2=$!
            sleep 0.3
            grep 'state: RUNNING' /proc/asound/card0/pcm0p/sub0/status
            grep 'state: RUNNING' /proc/asound/card0/pcm0c/sub0/status
            sleep 1
            battery
            if [ "$first_stop" = playback ]; then
                wait "$player"; player=
            else
                wait "$player2"; player2=
            fi
            grep 'state: RUNNING' "$remaining"
            dac=$(awk '/^010:/ {print "0x" $2}' /sys/kernel/debug/regmap/11220000.audio/registers)
            adda=$(awk '/^124:/ {print "0x" $2}' /sys/kernel/debug/regmap/11220000.audio/registers)
            [ "$((dac & 11))" -eq "$expected" ]
            [ "$((adda & 1))" -eq 1 ]
            echo "Shared gates retained: DAC_CON0=$dac ADDA=$adda"
            for sample in 1 2; do sleep 1; battery; done
            if [ -n "$player" ]; then wait "$player"; player=; fi
            if [ -n "$player2" ]; then wait "$player2"; player2=; fi
        done
        echo 'DUPLEX STOP ORDER CHECKS PASSED'
        exit 0
    fi
    echo 'RECORDING: speak now for six seconds'
    timeout -k 2 10 arecord -D hw:0,0 -f S16_LE -r 48000 -c 1 -d 6 --period-size=2048 --buffer-size=8192 "$wave" &
    player=$!
    sleep 0.3
    grep -q 'state: RUNNING' /proc/asound/card0/pcm0c/sub0/status
    cat /proc/asound/card0/pcm0c/sub0/status
    awk '/^(000|010|014|06c|080|088|08c|114|124|3a0|3ac|3b4|3f8|440|444|e00|e20|e34|e38|e40):/' /sys/kernel/debug/regmap/11220000.audio/registers
    grep mt6739-afe /proc/interrupts
    for sample in 1 2 3 4 5; do sleep 1; battery; done
    wait "$player"
    player=
    grep mt6739-afe /proc/interrupts
    echo 'RECORDING COMPLETE; playing recording'
    if [ "$output" = speaker ]; then
        amixer -q -c 0 cset name='Speaker Switch' on
    else
        amixer -q -c 0 cset name='Earpiece Switch' on
    fi
fi
echo "BEGIN $mode ($output, -10 dB analog gain, codec Normal Path)"
amixer -c 0 cget name='DAC Mux'
if [ "$mode" = pcm ] || [ "$mode" = capture ]; then
    test -s "$wave"
    timeout -k 2 8 aplay -D hw:0,0 --period-size=2048 --buffer-size=8192 "$wave" &
else
    timeout -k 2 8 aplay -D hw:0,0 -t raw -f S16_LE -r 48000 -c 2 -d 6 --period-size=2048 --buffer-size=8192 /dev/zero &
fi
player=$!
sleep 0.3
grep -q 'state: RUNNING' /proc/asound/card0/pcm0p/sub0/status
cat /proc/asound/card0/pcm0p/sub0/status
awk '/^(000|010|014|024|02c|030|040|044|048|108|10c|120|124|1dc|1f0|e00|e14|e20|e34|e38|e40):/' /sys/kernel/debug/regmap/11220000.audio/registers
grep mt6739-afe /proc/interrupts
for widget in AIF_RX DACL DACR 'DL SRC' 'AUDIF_CK'; do
    cat "/sys/kernel/debug/asoc/vortex-v3-audio/mt6357-sound/dapm/$widget"
done
if [ "$mode" != pcm ]; then
    for sample in 1 2 3 4 5; do sleep 1; battery; done
fi
wait "$player"
player=
grep mt6739-afe /proc/interrupts
echo "END $mode"
