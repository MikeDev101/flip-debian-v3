# Contacts, vCards and file opening

## Contacts

Contacts is in the Menu and on the Contacts key. It lists saved contacts, filters them by digits or T9, opens a
contact's numbers, calls through the ordinary call path and offers New, Edit and Delete. The editor holds the name,
an e-mail and up to six numbers with their labels; Save adds the number typed in the empty row, keeps existing
labels and gives new numbers Mobile. Back discards an edit. Saved names appear in calls, call history, message
threads and conversation titles.

- Hold 0 at the start of a number in Contacts or Messages to type +.
- Numbers that are the same once normalised merge; different prefixes and extensions are kept. Speed dial follows
  the remaining numbers, or clears when its number is removed.
- A failed write, or a contact changed elsewhere meanwhile, keeps the editor's unsaved input.
- Pressing Contacts again on the list, a contact or its editor stays on that page: the list keeps its selection,
  the editor its text.
- Captures: [editing contacts](README.md#editing-contacts).

### No photo in list rows (as stock)

A contact's photo is on its page and on an incoming call. No list row shows one, because stock shows none in any of
its three lists (traced in the stock 4058G system image, apps decompiled privately with jadx; display density 160,
so 1 dp = 1 px):

- **Contacts (FPContacts).** `PeopleActivity` shows `DefaultContactBrowseListFragment` (`TAG_ALL`), which turns the
  quick-contact badge off (`setQuickContactEnabled(false)`) and asks for a photo slot (`setDisplayPhotos(true)`,
  `ContactListItemView.getDefaultPhotoPosition(false)`). The slot never gets the contact's photo:
  `DefaultContactListAdapter.bindView` calls `ContactListAdapter.bindPhoto`, which only removes the photo view when
  the directory does not support photos (the loader, `ContactEntryListAdapter.bindQuickContact` /
  `getPhotoLoader().loadThumbnail`, is reached only from `PhoneEmailListAdapter` with the badge on). Then
  `Constants.setPhotoViewPic(cursor, photoView)` sets a fixed account icon: `ic_contact_sim_bg` for `com.android.sim`,
  else `ic_contact_phone_bg` (18 x 18 grey bitmaps `ic_contact_phone` / `ic_contact_sim`, `_selected` when focused).
  Row geometry (`values/dimens.xml`, `PeopleTheme`): `contact_browser_list_item_height` 38 dp (48 dp in the Dish
  "simple mode"), `contact_browser_list_item_photo_size` 18 dp, 15 dp between image and text, 7 dp top and bottom,
  0 left and 32 dp right, name 18 sp. No letter tile.
- **Messages (FPMessaging).** `conversation_list_item.xml` has no picture view: a 6 px spacer, an 18 x 18 px
  `indicator` (the multi-select check), an 18 x 18 px `status_icon` holding `read_lable` (`btn_read`, unread) or
  `error` (`failed`), then sender 18 sp, time 12 sp, preview 14 sp; `minHeight` 54 px. `ConversationListItem` still
  has AOSP's `setGroupAvatar` / `setContactDrawable` (QuickContactBadge, letter tile via
  `MaterialColorMapUtils.getLetterTitleDraw`), but nothing calls them.
- **Call history (GcsDialer, `CallLogActivity` / `MSimCallLogFragment`).** `call_log_list_item.xml` declares
  `quick_contact_photo` (`DialerQuickContactBadge`, `contact_photo_size` 48 dp) as `gone`.
  `CallLogListItemViewHolder.updatePhoto` loads into it, but only `CallLogAdapter.uncheckMarkCallLogEntry` (voicemail
  multi-select, which needs a `VoicemailPlaybackPresenter`) makes it visible, and
  `MSimCallLogFragment.getVoicemailPlaybackPresenter()` returns `null`. The row's left side is `call_log_type`
  (`calllog_made_selector`, `calllog_missed_selector`, `calllog_received_selector`, `calllog_blocknumber_selector`,
  `calllog_rejected_selector` or the voicemail icon), margin `call_log_icon_margin` 6 dp, name 18 sp, row 54 sp.

Stock's Contacts rows carry the 18 px phone/SIM account icon; ours have no leading icon, because every contact here
is a phone contact and the icon would carry no information until SIM contacts exist.

## vCard import and export

Contacts › Options › Import opens phone storage and mounted microSD volumes; Files offers the same roots and the
same vCard handler. Folders come first; lists page 40 rows at a time; the import picker shows only vCards. Phone
storage is `/var/lib/flip/media`; card mounts are found in mountinfo, not at a fixed path.

- Opening a `.vcf` whose header agrees shows **Import contacts** with the number of contacts and how many are
  already saved. The preview runs in a short-lived helper and never writes the book; Cancel, Back and Home leave it
  untouched. OK confirms once (repeated keys cannot submit twice); a confirmed import can finish after Home, merges
  saved contacts and shows how many were added. A source file changed since the preview is refused. Malformed or
  unreadable input and write failures show a short failure state. File names and contents never reach a shell.
- Contacts › Options › Export writes a timestamped vCard to phone storage through the contacts tool's private,
  atomic export that never replaces a file; existing destinations and links are refused.
- The contacts library streams photo-heavy files with a 1 KiB line buffer, keeps UTF-8 and favourites, and saves
  atomically into private 0600 files. No import or export daemon stays resident.

Tests: 116 contacts library checks under ASan/UBSan (streaming, duplicate merge, unreadable books, atomic saves,
private export); 10 ARM interface tests under qemu (preview and Cancel, confirmation once, Home during preview,
Files dispatch, header mismatch, unknown files, image dispatch, edit and call a saved number, delete). On the phone:
journeys `contacts` (make, search, edit, route to voicemail, delete, import a card from Files) and
`contacts_export`.

## Opening files

Files hands images, audio, video and text to the media viewer and vCards to Contacts (also MMS attachments stored
under an opaque name). The header must agree with the extension. Unknown formats show the file's Details; devices
and pipes are refused; nothing is opened as text unless it is text.

## File actions

Files offers Share, Rename, Details, Select and Delete; Gallery and its viewer share Details, Delete and Share. One
implementation supplies the metadata, the checks before a change, the confirmation and the outcome. Cancel and Back
keep the file; the viewer closes only after the file is actually deleted, including when the final sync fails. The
neighbouring or renamed file takes the focus.

- The selected file must still match its device, inode, size, nanosecond mtime and ctime; links and changes outside
  storage are refused. These checks detect a replaced or changed file before the action; they are not an atomic
  compare-and-unlink against another writer at the final system call, nor a content hash on filesystems with coarse
  timestamps.
- A failed directory sync is reported after the change itself; the browser shows what happened and does not retry
  a completed operation.
- Rename keeps the extension and uses only `renameat2(RENAME_NOREPLACE)`, never a check-then-overwrite. Measured on
  the stock kernel with loop images:

| Filesystem | Vacant destination | Existing destination | Case-only rename | Directory sync |
| --- | --- | --- | --- | --- |
| ext4 | succeeds | EEXIST | succeeds | succeeds |
| VFAT | succeeds | EEXIST | EEXIST | succeeds |
| exFAT | EINVAL | EEXIST | EEXIST | succeeds |

So rename works on phone storage and VFAT cards without overwriting another file. On exFAT, and for a case-only
rename on a case-insensitive card, rename fails visibly and keeps the original.

Tests: `tools/ui-file-actions-test.sh` (the ARM interface under qemu and on the phone with synthetic files and mock
jobs: every action, Cancel and Back, replaced, changed and linked files, nanosecond changes, unsupported no-replace,
failed syncs, the viewer's Details and Delete). On the phone: journey `files` (a photo taken with the camera:
Details, Rename, Delete with Cancel first).

## Not covered

- No microSD card has been inserted in the test phone: card insertion, mounting and removal are untested, and
  automatic card mounting is not built. Export writes to phone storage only.
- vCard import keeps Hebrew and other scripts, but the interface's fonts and T9 are Latin only.
- Choosing a number's label in the editor, SIM phonebook import, contact groups, and copy or move in Files are not
  built.
- Folder scans are synchronous and capped at 8192 entries.
