# Message notifications

A new message shows a heads-up with the sender and a short preview, on the outer display too, and one Notifications
entry per conversation. Open is on the centre key, Dismiss on the right. Calls and emergency alerts take priority.
One "Message previews" switch hides sender and content on both displays. Verified on the phone with texts from a
far-end line.

## Data

`flip-message notifications-ui [OFFSET]` gives six escaped TSV fields per conversation: thread ID, the newest
eligible incoming message ID, the eligible unread count, time, sender, preview; 50 rows a page. Only unread incoming
user messages qualify; service and WAP data and outgoing replies never become the shown sender or preview. An MMS
without text is "Picture message" (in the conversation list too). A new incoming MMS is retrieved at once (stock's
automatic retrieval) and announced when that ends, retrieved or not: `flip-sms-event` leaves it out of the arrival's
hint and starts `flip-mms download ID --announce`. Arrival order is the insertion order, so setting the network time
backwards does not hide a new arrival behind an older timestamp.

`flip-message notifications-dismiss [MESSAGE_ID]` stores a dismissal separately from Read. A message ID dismisses
only the arrivals in its conversation covered by that snapshot; a newer arrival stays visible even when its clock time
is earlier. Without an ID it dismisses the messages present in the write transaction. Reading a thread removes its
notifications; a dismissal never sends a read receipt or changes the read state. Records of deleted messages are
cleaned during synchronisation. The private SQLite store holds this state, with FULL synchronous transactions.

### Delivery

Indexing commits a notification outbox in the same transaction as the message, so whichever process indexes the
spool first (the SMS event hook or a helper the interface runs), the hint is still emitted. One hint covers a batch;
an unavailable event file leaves the outbox pending; interrupted and short writes are completed, failed writes keep
the outbox, and deleted messages lose their pending hints. The outbox stays durable until its hint reaches the tmpfs
event log, so an interface restart before reading the hint restores the unread rows and the outer glance at start
(without replaying an old heads-up). A fixture store cannot touch the real event file without an explicit override.

## Presentation

- The shared heads-up shows the contact or sender and a short preview. The centre key opens its conversation; the
  right key dismisses the snapshot; other navigation dismisses the banner and reaches the page underneath. It expires
  after 8 s of elapsed time. Back and Dismiss keep a draft and do not mark messages read. Home, the lid, page changes,
  calls and emergency alerts take priority.
- The shared outer card shows the sender and preview; call and emergency glances use the same component.
- Notifications lists flat sender, preview and time rows, one per conversation. The cache keeps at most 50 rows;
  when that window fills, All messages opens the paged Messages list. A failed fetch shows as unavailable; cached
  rows survive a failed refresh. Bursts of arrivals coalesce into bounded one-shot queries; there is no polling loop
  or resident interpreter.
- The interface guards announcements by message ID and accepts SMS identifiers of 32 and 64 characters with the
  validator the other message lists use.
- The event reader handles partial lines, oversized records and log rollover (a short anchor and the inode tell a
  rollover from an append, including same-size rewrites); an oversized line's tail is never read as a new event.

![Heads-up](135-message-headsup.png)
![Conversation rows](138-message-notifications.png)
![Private preview](139-message-private-preview.png)

## Tests

- 35 message store, CLI and delivery tests and 13 conversation tests (incoming versus outgoing, clock reversal,
  service filtering, read state, snapshot dismissal, persistence, delete cleanup, CLI output, MMS fallback,
  competing ingesters, a failed append and retry, short writes and EINTR, a FIFO destination).
- ARM interface fixtures, also run on the phone with mocked commands: Open and Dismiss over a draft, expiry, Home
  and lid, call priority, privacy, coalescing. `tools/ui-notifications-test.sh` makes a fresh SMS from a synthetic PDU
  in a private store, runs the real `flip-message notifications-ui` and feeds its row and an arrival hint to the ARM
  interface (sender, preview, heads-up).
- On the phone: two texts from the far-end line arrived as two rows of one thread; the second's preview was read
  from the main framebuffer, from the outer framebuffer with the lid closed, from Notifications and from the
  conversation; opening the conversation marked both read. Journey `mms_heads_up`: a picture from the far end is
  retrieved with no key pressed and announced as "Picture message" over Home.
  `tools/acceptance/check-sms-preview.py` sends one real text to the SIM's own number from an idle phone on Home and
  watches for the incoming row and its preview on screen (it needs Tesseract on the host and never resends).
