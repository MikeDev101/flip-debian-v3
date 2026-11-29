# Smart dial: the dialler finds contacts as digits are typed

As digits are typed, the dialler lists the contacts they match. Verified on the phone (journeys `contacts` and
`smart_dial`).

## Stock
GcsDialer is AOSP Dialer underneath: `com.android.dialer.smartdial` (`SmartDialMap`, `LatinSmartDialMap`: the
keypad letters of each digit) and the search list of its dial pad (`searchfragment/list/NewSearchFragment`). As
digits are typed, contacts are listed whose name the digits spell on the keypad (whole words, word starts,
initials) or whose number contains them; choosing one calls it.

## Ours
The dialler (`build/gui/apps.c`, page "Phone"): under the number being typed, **at most three** contacts, best
first, each a row of the shared settings-row kind (the call symbol, name, the number under it):

1. a name the digits spell from its start ("2539": Alex),
2. initials or word starts ("27": Alex Rivera),
3. a number that contains the digits ("0100106").

The matching is `fc_search_digits` of the contacts library (tools/ux/contacts, host-tested; Contacts' own search
uses it), so the dialler and Contacts find the same people for the same keys. A contact without a number is not
listed (there is nothing to dial).

- **Typing stays in the number.** The rows are a Down away; Up from the first row is the number again. A digit
  typed while a row is focused goes into the number and the focus returns there. On a row the right key is Back
  (it says so); Erase is the number's.
- **OK or Call on a row** puts that contact's number into the field and calls it through the same path as a
  typed number (emergency check, service codes, the call page). On the field, OK and Call dial what was typed, as
  before.
- No rows for an empty field, for a service code (anything with `*` or `#`), on the emergency dialler (a locked
  SIM: no contacts are read there) or when nothing matches. No "no matches" line: the dialler is for numbers
  first.
- A leading `+` is ignored for matching, so "+1555" finds the same numbers as "1555".

Not done: formatting the number as it is typed (stock groups it by the country's rules: libphonenumber's
as-you-type formatter). Grouping only North American numbers would break the all-carriers rule; a table for every
country is its own piece of work.

## Acceptance
- Host, the real ARM interface (`tests/test_smart_dial.py`): a name by its digits, numbers by their digits and
  the limit of three, nothing for no match / a service code / an emptied field, Down and Up, typing with a row
  focused, OK and Call on a row and on the field.
- On the phone: journey `contacts` (its own fictional contact is found from Home by the digits that spell its
  name and by digits of its number; the row is focused; nothing is called) and journey `smart_dial` (the far-end
  line rings the phone, is saved as "Test" from Call history's "Add to contacts", is found by 8378, and Call on
  its row places a call that the far end answers; the contact and the calls are then deleted on the phone).
- Captures: 07 and 904 (matches under the number, light and dark), 905 (a name spelled on the keypad, its row
  focused).
- Every row carries the call symbol (it calls the number); the host test requires it on every row.
