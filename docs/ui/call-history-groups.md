# Call history: grouped calls, as stock's

Call history shows one row per group of consecutive calls with the same number, with the count, as stock does.
Options › Details gives each call's kind, time, duration and place. Verified on the phone (journey `call_groups`).

## Stock (GcsDialer, `com.android.dialer.app.calllog.CallLogGroupBuilder`, read from the stock image)
- Walking the log newest first, a call joins the group above it when **the number is the same**
  (`PhoneNumberUtils.compare`, loose: formats and a country prefix do not matter; SIP addresses compared as
  addresses), **the account is the same** (one SIM here), the post-dial digits and the "via" number are the same,
  and **neither is a voicemail** and both are blocked or both are not. Any other call in between ends the group.
- **Not** part of the rule: the kind of call (missed, received and outgoing calls of one number group together)
  and the day (a group can span days; the day header only follows the first call).
- The list shows one row per group: the name, the count "(3)" when more than one, the icons of the newest calls'
  kinds, the newest call's time. Opening it shows the details of every call in the group; Delete on it deletes every
  call in the group (stock offers no way to delete one call of a group from the list).

## Ours
- `history_loaded` (`build/gui/apps.c`) keeps one item per call and gives a row only to the first call of each
  group; the others are counted under it. Numbers are compared by their digits; when both have ten or more, by the
  last ten (loose, like stock's, and the same for every country's long numbers); an empty number (withheld,
  unknown) never groups.
- The row's icon and colour are the newest call's. The count sits beside the time ("(3)  10:18 AM"), where stock's
  second line puts it, so a long name or number cut with "..." never takes the count with it.
- Options › Details on a group: Name, Number or Location, then one row per call: its kind, time and duration
  ("Incoming · 10:18 AM · 1:05"), on the information row that stacks a long value.
- Delete on a group asks "Delete calls?" with the count and deletes every call of it; in Select mode a tick takes the
  whole group, and "Delete calls?" counts calls, not rows. Delete all is unchanged.
- The list's pages hold 100 calls; a group's Details and Delete take every call of it up to that page. A group cut
  by a page boundary shows as two rows.

## Tests and captures
- Host: `tests/test_call_history_groups.py` (rows, Details, Delete of a group and of a single call, Select-delete
  counting calls, a group of 40).
- On the phone: journey `call_groups`; the far-end journeys (`far_end_delete`, `smart_dial`, `ringer`,
  `caller_place`) tick their own call's row and check its count before deleting, so an older call can never be
  taken with theirs.
- Captures 956-959: the list with a group (light and dark), a group's Details, the Delete question.
