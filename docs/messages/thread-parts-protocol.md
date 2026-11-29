# Optional attachment markers in conversation rows

The one-shot UI adapter accepts `flip-message thread-ui THREAD --parts`.
The default output remains one six-field row per message. With the option,
each message that has a non-text/non-SMIL stored attachment is followed by a
six-field marker: message ID, `part`, content type, then three empty fields.
No content path or private payload is exposed. An SMS-only database without
the MMS parts table remains valid.

The GUI uses the marker for a small attachment glyph beside the timestamp.
Parts are still opened through Options; this does not download or decode an
attachment in the conversation hot path. There is no resident worker.

Today's compact rows show a local time; older rows retain their date and time.
Full Details always retains the date. The CLI tests cover missing tables,
non-media parts, an image marker, unchanged body/status data, and preserving
the full Details date. Eleven CLI tests pass. GUI acceptance is separate.
