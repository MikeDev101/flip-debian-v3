# Note

Stock ships `Note` (`/system/app/Note`, package `com.android.note`). Ours is verified on the phone (journeys `note`
and `note_editor`). Traced offline from the APK (jadx and apktool, private copies): `NotesListActivity`,
`NewNoteActivity`, `EditNoteActivity`, `NoteDetailsActivity`, `NoteAdapter`, `DateUtils`, default strings. Some
methods did not decompile (the list's `onResume`, the save routine); those were read in smali.

## Storage (stock)
- Each note is a text file `<external storage>/Note/<milliseconds since 1970>.txt`, written whole, registered in
  MediaStore with `title` = the note's text (its first 99 characters when longer than 100), `_size`, `date_added`,
  `date_modified`, `mime_type` `text/plain`. Editing deletes the old file and its row and writes a new one.
- The list reads MediaStore rows under `/Note/` written by the app, newest modified first.

## Screens (stock)
- **List**, title "Note List". A row: the title (the text), and under it the date `yyyy/MM/dd` and the weekday
  ("Monday"...). Empty: "No note". Softkeys: left "New", centre opens the note, right "Options": Edit, Delete
  ("Delete this note?", No / Yes), Share (the text), Select (multi-select), Details.
- **Multi-select**: a check box per row; left "Select all" / "Deselect all", centre "Select" / "Deselect", right
  "Options": Delete ("Delete these notes?"), Share (the texts, one after another). Nothing selected: "Please select
  Notes!". Done: "Note deleted" / "Notes deleted".
- **New / Edit**: a full-page text field. Save on the centre key ("Saved"); empty text: "There is nothing to save".
  Leaving with unsaved text asks "Your changes have not been saved." with Discard / Save; with empty text it just
  leaves.
- **Details**: size (Bytes / KB / MB / GB), "Last modified date": date `yyyy/MM/dd` and time `HH:mm`.

## Ours
- Files under the media root as stock under external storage: `/var/lib/flip/media/Note/<ms>.txt` (Files shows them,
  as stock's file manager does), written whole and durably (`tools/platform/atomic-file`), 0600.
- No MediaStore: the list reads the folder (bounded: the newest 200), the title is the text's first 99 characters
  read from the file (stock stores that same text as the title), the date the file's modification time.
- Shared components only: the list rows (title + date line), Options, confirmation, the text field and its
  Erase/Back, the information rows for Details, Share (the existing message share with the text), the empty state.
- Words: stock's ("Note List", "No note", "Delete this note?", "Delete these notes?", "Saved", "There is nothing
  to save", "Your changes have not been saved."), our softkey roles (the right key Back/Erase; Options on the left).

- `build/gui/note.c`; Menu › Note (last). List rows are the shared notice row (pencil, the text, the date and
  weekday); a note's page shows its text; Details is the Files component (Name, Type, Size, Date) on the note's file.
- Differences from stock, chosen: Options sits on the left and holds New (our right key is Back); leaving the editor
  keeps what was typed (saved as a draft is; stock asks Discard / Save); Details as Files shows any file.
- Multi-select (stock Select): the shared component `page_select_mode` / `page_select_toggle` / `page_select_all` /
  `page_selected` (ui_components.c). In the mode a row's icon place is empty, or a tick when
  selected (as the OS's choice lists mark the chosen one); centre Select / Deselect, Options: Select all / Deselect
  all, Share (the texts one after another), Delete ("Delete these notes?"); Back leaves the mode. Stock's "Please
  select Notes!" is ours "No note selected".

## Acceptance
1. New, type, Save: the list shows it first with today's date and weekday; the file exists, 0600.
2. Edit changes it (newest first again); Back with changes asks Discard / Save; with nothing typed, leaves.
3. Delete one ("Delete this note?"); Select, Select all, Delete ("Delete these notes?"): gone from list and folder.
4. Share puts the text into a new message. Details shows size and last modified date and time.
5. Empty "No note". Light and dark captures of list, editor, details, confirmations, empty.
