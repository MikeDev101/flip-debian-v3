# Loudspeaker acoustic check

`tools/acceptance/check-speaker.py` proves the loudspeaker and the built-in microphone through the stock media route:
the stock HAL probe plays a 1 kHz tone on the speaker and records it with the built-in microphone at the same time
(48,000 samples), and the check gates on the level, the adjacent frequencies and a silent baseline.

```sh
tools/build-stock-radio.sh tools/telephony/audio-stock-probe.c build/logs/speaker-probe.so
tools/acceptance/check-speaker.py build/logs/speaker-probe.so
```

The probe takes the same HAL ownership lock as `flip-audiod`, requires an idle phone and opens the media streams only
briefly. Both recordings stay in private temporary storage and are removed; the host receives only measurements.

Measured on the phone: the tone at 0.18 and 0.12 of full scale in two runs, against a silent baseline of about
0.000005. Calls on the loudspeaker are covered separately
([stock-audio-debian.md](../telephony/stock-audio-debian.md)): a speakerphone call at maximum volume recorded by the
built-in microphone recovers all four far-end tones in order.
