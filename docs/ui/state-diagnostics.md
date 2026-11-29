# UI state diagnostics

An opt-in state dump for the journey harness. Set
`FLIPUI_STATE_DUMP` to a path in the isolated fixture directory. It records
one JSON line before each scripted key and at normal timed completion.

Text is available when both mocked commands and a fake framebuffer are
active. Password fields omit their content. Metadata mode omits user text
and titles. The writer requires a private regular file, rejects links and
stops appending after 8 MiB. A normal session has the feature disabled
and incurs no idle work.

`python3 -I tools/ux/journeys/state-dump/check_state_dump.py --binary build/gui/flip-ui`
checks structure and redaction. On the phone the dump is not used: the
on-phone journeys read the screen and the stores instead.
