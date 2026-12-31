# UI previews

Rendered by the ARM/LVGL build under emulation with synthetic contacts, messages, media and network fixtures; no
subscriber data. Captures from the phone itself are in [screenshots](../../screenshots/README.md).

Regenerate all with `tools/ui-previews-all.sh`; `tools/ui-captures-changed.py --restore` then puts back the captures
that differ only by the status-bar clock. Left: main display 240×320. Right: outer display 128×128. The script reaches
each state by its keypad path. The right image is framebuffer content: with the lid open it can keep an inactive
earlier frame, so only scenes with the lid closed show the active outer display; the volume previews show the main
screen only.

The design documents in this directory describe each screen; [STANDARD.md](STANDARD.md) is the standard they are held
to.

| Screen | Preview |
| --- | --- |
| Home | ![Home](01-idle.png) |
| Menu | ![Menu](02-apps.png) |
| Menu, dark | ![Menu in dark appearance](280-apps-dark.png) |
| Could not open Menu | ![Page unavailable](284-page-unavailable.png) |
| Could not open Menu, dark | ![Page unavailable in dark appearance](285-page-unavailable-dark.png) |
| Wi-Fi networks | ![Wi-Fi networks](03-wifi.png) |
| Message threads | ![Message threads](04-messages.png) |
| Settings categories | ![Settings categories](05-settings.png) |
| Wi-Fi password | ![Wi-Fi password](06-wifi-password.png) |
| Phone | ![Phone](07-dialer.png) |
| Message composer | ![Message composer](08-sms-compose.png) |
| Incoming call | ![Incoming call](09-incoming-call.png) |
| Notifications | ![Notifications](10-new-sms.png) |
| Network settings | ![Network settings](11-settings-network.png) |
| Notification settings | ![Notification settings](12-settings-notifications.png) |
| Call history | ![Call history](13-call-history.png) |
| Call history, grouped calls | ![Grouped](956-call-history-grouped.png) ![Grouped, dark](957-call-history-grouped-dark.png) |
| A group's Details and Delete | ![Group details](958-call-history-group-details.png) ![Delete the group](959-call-history-group-delete.png) |
| Terminal (an app of the GUI): Medium (30 columns), Small (40), Large (24) | ![Terminal](960-terminal.png) ![Small](961-terminal-small.png) ![Large](962-terminal-large.png) |
| Terminal: Options, Keys, Close terminal, a second terminal and its Options | ![Options](963-terminal-options.png) ![Keys](964-terminal-keys.png) ![Close](965-terminal-close.png) ![Second](966-terminal-second.png) ![Two](967-terminal-two-options.png) |
| Recovery console (flip-session, when the GUI cannot run) | ![Recovery console](968-recovery-console.png) |
| Symbols (stock's table, `*` in any field and the Terminal; `*` again: page two) | ![Terminal](970-terminal-symbols.png) ![Dark](971-terminal-symbols-dark.png) ![Message](972-field-symbols.png) ![Page two](973-field-symbols-page.png) |
| Terminal, dark: the terminal, Options, Keys, Close terminal; Symbols from a field | ![Terminal](974-terminal-dark.png) ![Options](975-terminal-options-dark.png) ![Keys](976-terminal-keys-dark.png) ![Close](977-terminal-close-dark.png) ![Symbols](979-field-symbols-dark.png) |
| Settings ([the map](settings-map.md)): main list, the search over every page, a found row on its page, Hotspot & tethering, System | ![Settings](05-settings.png) ![Search](1329-settings-search-pages.png) ![Opened](1331-settings-search-opened.png) ![Sharing](1090-settings-sharing.png) ![System](1327-settings-system.png) |
| Conversation | ![Conversation](14-conversation.png) |
| Links in a message: underlined, one chosen, its Options ([links.md](links.md)) | ![Links](1298-conversation-links.png) ![Chosen](1300-conversation-link-chosen.png) ![Options](1302-link-options.png) ![Dark](1299-conversation-links-dark.png) ![Chosen, dark](1301-conversation-link-chosen-dark.png) ![Options, dark](1303-link-options-dark.png) |
| A part of a message: Options, the text, a part begun | ![Options](1304-message-options-select.png) ![Text](1306-select-text.png) ![Begun](1308-select-text-begun.png) ![Options, dark](1305-message-options-select-dark.png) ![Text, dark](1307-select-text-dark.png) ![Begun, dark](1309-select-text-begun-dark.png) |
| A received web page in the Browser, its Options; a received link | ![Page](1310-file-page-options.png) ![Link](1312-file-link-options.png) ![Page, dark](1311-file-page-options-dark.png) ![Link, dark](1313-file-link-options-dark.png) |
| The camera on the outer display ([outer-display.md](outer-display.md)) | ![Camera](1314-outer-camera.png) ![Saved](1315-outer-camera-saved.png) ![Unavailable](1316-outer-camera-unavailable.png) |
| Message | ![Message](15-message.png) |
| Message attachments | ![Message attachments](16-message-attachments.png) |
| Image viewer | ![Image viewer](17-image-viewer.png) |
| Draft attachments | ![Draft attachments](18-draft-attachments.png) |
| Contacts | ![Contacts](19-contacts.png) |
| Contact details | ![Contact details](20-contact-detail.png) |
| Contact editor | ![Contact editor](21-contact-edit.png) |
| Delete contact | ![Delete contact](22-contact-delete.png) |
| Contact T9 search | ![Contact T9 search](23-contact-search.png) |
| Files storage roots | ![Files storage roots](24-files.png) |
| Phone files | ![Phone files](25-files-phone.png) |
| vCard import preview | ![vCard import preview](26-vcard-import.png) |
| Contact import picker | ![Contact import picker](27-contact-import-picker.png) |
| Outer clock | ![Outer clock](28-outer-clock.png) |
| Outer incoming call | ![Outer incoming call](29-outer-incoming.png) |
| Voice note viewer | ![Voice note viewer](30-voice-note-viewer.png) |
| Full LTE signal | ![Full LTE signal](31-signal-full.png) |
| Weak LTE signal | ![Weak LTE signal](32-signal-weak.png) |
| Photo zoom | ![Photo zoom](33-image-zoom.png) |
| Emergency-alert settings | ![Emergency-alert settings](34-alert-settings.png) |
| Emergency warning | ![Emergency warning](35-emergency-alert.png) |
| Outer alert | ![Outer alert](36-outer-alert.png) |
| Alert history | ![Alert history](37-alert-history.png) |
| Saved warning | ![Saved warning](38-alert-details.png) |
| Long warning | ![Long warning](39-alert-scroll.png) |

Keypad behaviour: [Contacts and Files](contacts-and-files.md), [design](DESIGN.md).

Wi-Fi: [Details](120-wifi-details.png), [dark](121-wifi-dark.png),
[saved selection](122-wifi-saved.png), [literal names](123-wifi-literal-names.png),
[empty](124-wifi-empty.png), [scanning](125-wifi-scanning.png).

Loading: [motion and tested scope](shared-loading.md).

Service page: [sending](156-service-sending.png),
[answer](157-service-answer.png), [reply](158-service-question.png),
[scrolling](159-service-long.png), [not supported](160-service-unsupported.png),
[dark sending](161-service-sending-dark.png), [dark answer](162-service-answer-dark.png),
[dark reply](163-service-question-dark.png). [Behaviour and limits](service-codes.md).

Dialer routing errors: [unsupported](164-dialer-service-unsupported.png),
[dark](165-dialer-service-unsupported-dark.png),
[unknown carrier policy](166-dialer-policy-unavailable.png),
[dark](167-dialer-policy-unavailable-dark.png).

## Messages and drafts

| State | Light | Dark |
| --- | --- | --- |
| Messages loading | [View](300-messages-loading.png) | [View](301-messages-loading-dark.png) |
| Conversation loading | [View](302-conversation-loading.png) | [View](303-conversation-loading-dark.png) |
| Typing while a draft loads | [View](304-compose-typing-while-loading.png) | [View](305-compose-typing-while-loading-dark.png) |
| Opening a saved draft | [View](306-saved-draft-question.png) | [View](307-saved-draft-question-dark.png) |
| Sharing an attachment while drafts load | [View](308-share-while-draft-loads.png) | [View](309-share-while-draft-loads-dark.png) |
| Draft unavailable | [View](310-compose-draft-unavailable.png) | [View](311-compose-draft-unavailable-dark.png) |
| Recovered edit | [View](312-compose-typing-recovered.png) | [View](313-compose-typing-recovered-dark.png) |
| Messages Options | [View](314-messages-options.png) | [View](315-messages-options-dark.png) |
| Delete conversation | [View](316-messages-delete-thread.png) | [View](317-messages-delete-thread-dark.png) |
| Picture messages: three photos and a text (the first shown, "3 attachments"); two sent; OK: the viewer, "Photo 1/3" | [View](1037-conversation-photos.png) [Sent](1044-conversation-photos-sent.png) [Viewer](1039-conversation-photos-viewer.png) | [View](1038-conversation-photos-dark.png) |
| A video: its first frame under a play mark | [View](1040-conversation-video.png) | [View](1041-conversation-video-dark.png) |
| A video whose frame cannot be made: the mark alone | [View](1042-conversation-video-no-frame.png) | [View](1043-conversation-video-no-frame-dark.png) |

## Editing contacts

| State | Light | Dark |
| --- | --- | --- |
| Edit multiple numbers | [View](21-contact-edit.png) | [View](326-contact-edit-dark.png) |
| End of the six-number editor | [View](327-contact-edit-last-number.png) | [View](328-contact-edit-last-number-dark.png) |
| Empty new contact | [View](329-contact-new.png) | [View](330-contact-new-dark.png) |
| Invalid number | [View](331-contact-invalid-number.png) | [View](332-contact-invalid-number-dark.png) |
| Edit an email-only contact | [View](333-contact-edit-email-only.png) | [View](334-contact-edit-email-only-dark.png) |
| International message recipient | [View](335-message-recipient-prefix.png) | [View](336-message-recipient-prefix-dark.png) |

## SIM PIN and PUK

Built and host-tested only (ARM QEMU fixture against a simulated SIM); not on the phone yet. [Design](sim-pin.md).

| State | Light | Dark |
| --- | --- | --- |
| Unlock screen: SIM PIN | [View](850-sim-lock-pin.png) | [View](851-sim-lock-pin-dark.png) |
| Digits typed (masked) | [View](852-sim-lock-pin-typed.png) | [View](853-sim-lock-pin-typed-dark.png) |
| Wrong PIN, count as stock | [View](854-sim-lock-pin-wrong.png) | [View](855-sim-lock-pin-wrong-dark.png) |
| Last try (alert colour) | [View](856-sim-lock-pin-last.png) | [View](857-sim-lock-pin-last-dark.png) |
| Checking the code | [View](858-sim-lock-sending.png) | [View](859-sim-lock-sending-dark.png) |
| SIM PUK | [View](860-sim-lock-puk.png) | [View](861-sim-lock-puk-dark.png) |
| New PIN mismatch | [View](862-sim-lock-puk-mismatch.png) | [View](863-sim-lock-puk-mismatch-dark.png) |
| Confirmation before a PUK try | [View](864-sim-lock-puk-confirm.png) | [View](865-sim-lock-puk-confirm-dark.png) |
| Wrong PUK | [View](866-sim-lock-puk-wrong.png) | [View](867-sim-lock-puk-wrong-dark.png) |
| Emergency dialer, not an emergency number | [View](868-sim-lock-emergency.png) | [View](869-sim-lock-emergency-dark.png) |
| No PUK tries left: no screen, status bar says why | [View](870-sim-lock-unusable.png) | [View](871-sim-lock-unusable-dark.png) |
| Settings › Security › SIM lock | [View](872-sim-lock-settings-on.png) | [View](873-sim-lock-settings-on-dark.png) |
| Settings PIN, wrong | [View](874-sim-lock-settings-pin-wrong.png) | [View](875-sim-lock-settings-pin-wrong-dark.png) |
| No SIM | [View](876-sim-lock-settings-nosim.png) | [View](877-sim-lock-settings-nosim-dark.png) |
| Lock state unreadable | [View](878-sim-lock-settings-unavailable.png) | [View](879-sim-lock-settings-unavailable-dark.png) |


## Store outcomes and the unread count

Synthetic store outcomes, not faults on the phone. A store helper that exits 3, or that was dispatched and then timed
out, was cancelled or ended abnormally, shows Unconfirmed and the change is not replayed; a refusal known before
dispatch shows Failed. The unread total comes from the store, independently of dismissed notices.

| State | Light | Dark |
| --- | --- | --- |
| Single call deletion unconfirmed | [View](980-store-history-delete-unconfirmed.png) | [View](981-store-history-delete-unconfirmed-dark.png) |
| Batch call deletion unconfirmed | [View](982-store-history-batch-unconfirmed.png) | [View](983-store-history-batch-unconfirmed-dark.png) |
| Message deletion unconfirmed | [View](984-store-message-delete-unconfirmed.png) | [View](985-store-message-delete-unconfirmed-dark.png) |
| Conversation deletion unconfirmed | [View](986-store-conversation-delete-unconfirmed.png) | [View](987-store-conversation-delete-unconfirmed-dark.png) |
| Batch conversation deletion unconfirmed | [View](988-store-conversation-batch-unconfirmed.png) | [View](989-store-conversation-batch-unconfirmed-dark.png) |
| Mark all read unconfirmed | [View](990-store-mark-all-read-unconfirmed.png) | [View](991-store-mark-all-read-unconfirmed-dark.png) |
| Mark read unconfirmed | [View](992-store-mark-read-unconfirmed.png) | [View](993-store-mark-read-unconfirmed-dark.png) |
| Notice dismissal unconfirmed | [View](994-store-notification-dismiss-unconfirmed.png) | [View](995-store-notification-dismiss-unconfirmed-dark.png) |
| Confirmed unread 4 | [View](996-unread-before-reconcile.png) | [View](997-unread-before-reconcile-dark.png) |
| Reconciled unread 0 | [View](998-unread-after-reconcile.png) | [View](999-unread-after-reconcile-dark.png) |
| Dismissed notice, still unread 4 | [View](1000-unread-dismissed-still-unread.png) | [View](1001-unread-dismissed-still-unread-dark.png) |
| Call deletion after helper timeout | [View](1002-store-history-delete-timeout-unconfirmed.png) | [View](1003-store-history-delete-timeout-unconfirmed-dark.png) |
| Notice dismissal interrupted after dispatch | [View](1004-store-notification-dismiss-abnormal-unconfirmed.png) | [View](1005-store-notification-dismiss-abnormal-unconfirmed-dark.png) |

## Calculator

The shared single-line fitting covers the operator, the negative sign, grouping and the result prefix.
[Design](calculator.md).

| State | Light | Dark |
| --- | --- | --- |
| Empty | [View](813-calculator.png) | [View](814-calculator-dark.png) |
| Result | [View](815-calculator-result.png) | [View](816-calculator-result-dark.png) |
| Division by zero | [View](817-calculator-error.png) | [View](818-calculator-error-dark.png) |
| Full negative operands and operator | [View](1006-calculator-longest-input.png) | [View](1007-calculator-longest-input-dark.png) |

## Browser

The pages are drawn by a stand-in for Firefox. [Design](browser.md).

| State | Light | Dark |
| --- | --- | --- |
| In the Menu | [View](1158-menu-browser.png) | [View](1159-menu-browser-dark.png) |
| Start page with bookmarks | [View](1160-browser-start.png) | [View](1161-browser-start-dark.png) |
| A page | [View](1162-browser-page.png) | [View](1163-browser-page-dark.png) |
| Options | [View](1164-browser-options.png) | [View](1165-browser-options-dark.png) |
| Typing a password | [View](1166-browser-password.png) | [View](1167-browser-password-dark.png) |
| Loading | [View](1168-browser-loading.png) | [View](1169-browser-loading-dark.png) |
| Starting | [View](1170-browser-starting.png) | [View](1171-browser-starting-dark.png) |
| Stopped | [View](1172-browser-stopped.png) | [View](1173-browser-stopped-dark.png) |
