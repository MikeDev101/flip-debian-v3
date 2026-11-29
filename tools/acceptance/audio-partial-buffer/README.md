# Partial PCM boundary checks

Offline review for the production integration. These checks build the
actual `build/tools/flip-audiod.c` with its existing fake HAL in a private
temporary directory. They never connect to the handset or modify production
sources. Run from any directory:

```sh
python3 tools/acceptance/audio-partial-buffer/test_partial_buffer.py
```

Exit zero means all six contracts passed. Failures remain failures, including
on the known-broken baseline. Registered in `tools/test-all.sh` (as
`py-partial_buffer`) since the production fix below.

The linker wrapper observes a completed 1920-byte-capacity socket read before
the test sends Pause. It forwards `read` and glibc's fortified `__read_chk`
unchanged and preserves errno. Thus the partial-buffer case waits for evidence
that the daemon read the prefix, rather than guessing from a sleep. A future
change to the PCM chunk size must update this marker. The HAL's existing
standby and PCM logs establish standby entry and exact emitted bytes.

## Reproduction on November 18

Baseline `bfd9d7b`, daemon SHA-256
`8de236563ca09ace044a1d045b59f5fef74fe9c8d728070deca2f65bef2ea1fd`.

| Contract | Baseline result |
| --- | --- |
| Pause before any PCM enters standby and reaches its deadline | PASS |
| Pause after a four-byte prefix enters standby | FAIL |
| Pause after that prefix reaches the shortened 300 ms deadline | FAIL, no answer within 1 s |
| Aligned four-byte EOF emits all bytes and succeeds | PASS |
| Pause/Resume retains prefix and following PCM byte for byte | PASS |
| Five-byte stereo EOF reports incomplete-frame failure | FAIL, drops byte five and answers OK |

The partial-read loop checks `want_pause && !got`. Once `got` is nonzero,
the pause wakeup returns to the same infinite PCM wait. It never reaches
the outer standby/deadline handler. Separately, EOF rounds `got` down to
the frame boundary and permits success despite the discarded tail.

An isolated, undeployed source experiment kept the PCM buffer and its byte
count across outer-loop iterations, honored Pause regardless of the current
byte count, and rejected an incomplete EOF frame. All six checks passed
against that experiment. This establishes that the checks can pass after
the relevant behavior changes. It is not production acceptance or a complete
audio audit. A reviewer can exercise a private candidate without replacing
the repository source:

```sh
FLIP_AUDIO_REVIEW_SOURCE=/absolute/path/to/flip-audiod.c \
  python3 tools/acceptance/audio-partial-buffer/test_partial_buffer.py
```

No acoustic, real HAL, handset suspend, CPU-current, decoder, or carrier behavior
has been verified here. Existing playback/recording, call/alert priority,
scoped ownership, cancel, and shutdown suites still belong in acceptance of
any production fix. The pause duration is shortened only by the daemon's
existing host-test environment hook; production uses 70 seconds.

## Fix (November 18, integrated)

`build/tools/flip-audiod.c` now keeps the PCM buffer and its byte count across
outer-loop iterations, honours Pause whatever the byte count, and answers an
error for an EOF that ends inside a frame (the reviewed candidate, applied unchanged).
Host results on the fixed source: this check 6/6; `tests/test_audiod.py` 23/23,
`tests/test_audio_call.py` 21/21, `sound-profile-service/test_ring.py` 13/13,
`clock-alarm/test_alarm_audio.py` 14/14. Not deployed; not verified on the phone.
