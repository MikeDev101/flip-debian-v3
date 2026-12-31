#!/usr/bin/python3 -B
"""Shareable grid of every distinct UI screen, labelled; nothing else on the image.

    tools/ui-overview.py [OUT.png]          default: build/out/flip-ui-overview.png (+ a 1600 px wide copy)

Real phone captures (screenshots/*-main.png 240x320, *-outer.png 128x128) are used where they exist, newest
capture of each screen; synthetic previews (docs/ui, 2x, main display at x 0..479) fill screens never captured
on the phone. Personal data in real captures (own number, home Wi-Fi name) is pixelated beyond recovery via the
boxes below (native 240x320 coordinates). Check the result by eye before sharing.
"""
import sys
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SHOTS, UI = ROOT / "screenshots", ROOT / "docs/ui"
FONT = ROOT / "build/gui/lvgl/demos/multilang/assets/fonts/Montserrat-SemiBold.ttf"

# (source, label, private boxes). source: "real:<capture name>", "outer:<capture name>" or "ui:<docs/ui name>"
SCREENS = [
    ("ui:1006-calculator-longest-input", "Calculator, longest operands", []),
    ("ui:1007-calculator-longest-input-dark", "Calculator, longest operands, dark", []),
    ("ui:1002-store-history-delete-timeout-unconfirmed", "Call deletion timeout", []),
    ("ui:1003-store-history-delete-timeout-unconfirmed-dark", "Call deletion timeout, dark", []),
    ("ui:1004-store-notification-dismiss-abnormal-unconfirmed", "Dismissal interrupted", []),
    ("ui:1005-store-notification-dismiss-abnormal-unconfirmed-dark", "Dismissal interrupted, dark", []),
    ("ui:996-unread-before-reconcile", "Unread count before reconciliation", []),
    ("ui:997-unread-before-reconcile-dark", "Unread count before reconciliation, dark", []),
    ("ui:998-unread-after-reconcile", "Unread count reconciled", []),
    ("ui:999-unread-after-reconcile-dark", "Unread count reconciled, dark", []),
    ("ui:1000-unread-dismissed-still-unread", "Dismissed notices, messages unread", []),
    ("ui:1001-unread-dismissed-still-unread-dark", "Dismissed notices, messages unread, dark", []),
    ("ui:980-store-history-delete-unconfirmed", "Call deletion unconfirmed", []),
    ("ui:981-store-history-delete-unconfirmed-dark", "Call deletion unconfirmed, dark", []),
    ("ui:982-store-history-batch-unconfirmed", "Call batch unconfirmed", []),
    ("ui:983-store-history-batch-unconfirmed-dark", "Call batch unconfirmed, dark", []),
    ("ui:984-store-message-delete-unconfirmed", "Message deletion unconfirmed", []),
    ("ui:985-store-message-delete-unconfirmed-dark", "Message deletion unconfirmed, dark", []),
    ("ui:986-store-conversation-delete-unconfirmed", "Conversation deletion unconfirmed", []),
    ("ui:987-store-conversation-delete-unconfirmed-dark", "Conversation deletion unconfirmed, dark", []),
    ("ui:988-store-conversation-batch-unconfirmed", "Conversation batch unconfirmed", []),
    ("ui:989-store-conversation-batch-unconfirmed-dark", "Conversation batch unconfirmed, dark", []),
    ("ui:990-store-mark-all-read-unconfirmed", "Mark all read unconfirmed", []),
    ("ui:991-store-mark-all-read-unconfirmed-dark", "Mark all read unconfirmed, dark", []),
    ("ui:992-store-mark-read-unconfirmed", "Mark read unconfirmed", []),
    ("ui:993-store-mark-read-unconfirmed-dark", "Mark read unconfirmed, dark", []),
    ("ui:994-store-notification-dismiss-unconfirmed", "Dismissal unconfirmed", []),
    ("ui:995-store-notification-dismiss-unconfirmed-dark", "Dismissal unconfirmed, dark", []),
    ("ui:21-contact-edit", "Edit contact numbers", []),
    ("ui:326-contact-edit-dark", "Edit contact numbers, dark", []),
    ("ui:327-contact-edit-last-number", "Edit six numbers and email", []),
    ("ui:328-contact-edit-last-number-dark", "Edit six numbers and email, dark", []),
    ("ui:329-contact-new", "New contact", []),
    ("ui:330-contact-new-dark", "New contact, dark", []),
    ("ui:331-contact-invalid-number", "Contact number rejected", []),
    ("ui:332-contact-invalid-number-dark", "Contact number rejected, dark", []),
    ("ui:333-contact-edit-email-only", "Edit email-only contact", []),
    ("ui:334-contact-edit-email-only-dark", "Edit email-only contact, dark", []),
    ("ui:335-message-recipient-prefix", "International message recipient", []),
    ("ui:336-message-recipient-prefix-dark", "International message recipient, dark", []),
    ("ui:230-contact-no-number", "Contact with an email address", []),
    ("ui:231-contact-no-number-dark", "Contact with an email address: dark", []),
    ("ui:300-messages-loading", "Messages loading", []),
    ("ui:301-messages-loading-dark", "Messages loading: dark", []),
    ("ui:302-conversation-loading", "Conversation loading", []),
    ("ui:303-conversation-loading-dark", "Conversation loading: dark", []),
    ("ui:304-compose-typing-while-loading", "Typing while the draft loads", []),
    ("ui:305-compose-typing-while-loading-dark", "Typing while the draft loads: dark", []),
    ("ui:306-saved-draft-question", "Saved draft offered", []),
    ("ui:307-saved-draft-question-dark", "Saved draft offered: dark", []),
    ("ui:308-share-while-draft-loads", "Share into a new message", []),
    ("ui:309-share-while-draft-loads-dark", "Share into a new message: dark", []),
    ("ui:310-compose-draft-unavailable", "Draft unavailable", []),
    ("ui:311-compose-draft-unavailable-dark", "Draft unavailable: dark", []),
    ("ui:312-compose-typing-recovered", "Typing recovered beside a saved draft", []),
    ("ui:313-compose-typing-recovered-dark", "Typing recovered beside a saved draft: dark", []),
    ("ui:314-messages-options", "Messages options", []),
    ("ui:315-messages-options-dark", "Messages options: dark", []),
    ("ui:316-messages-delete-thread", "Delete conversation", []),
    ("ui:317-messages-delete-thread-dark", "Delete conversation: dark", []),
    ("ui:228-composer-after-call", "Draft after ending a call", []),
    ("ui:229-composer-after-call-dark", "Draft after ending a call: dark", []),
    ("ui:182-wallpaper-settings", "Wallpaper choices", []),
    ("ui:183-wallpaper-settings-dark", "Wallpaper choices: dark", []),
    ("ui:184-home-ocean-wallpaper", "Home with Ocean wallpaper", []),
    ("ui:185-home-photo-wallpaper", "Home with a photo wallpaper", []),
    ("ui:180-call-keypad", "In-call keypad", []),
    ("ui:181-call-keypad-dark", "In-call keypad: dark", []),
    ("ui:178-held-settings-end", "Held Down at the end of Settings", []),
    ("ui:179-held-settings-end-dark", "Held Down at the end of Settings: dark", []),
    ("ui:176-busy-scan-stopped", "Scan stopped", []),
    ("ui:177-busy-scan-stopped-dark", "Scan stopped: dark", []),
    ("ui:174-busy-bluetooth-on", "Bluetooth starting", []),
    ("ui:175-busy-bluetooth-on-dark", "Bluetooth starting: dark", []),
    ("ui:286-bluetooth-list", "Bluetooth devices", []),
    ("ui:287-bluetooth-list-dark", "Bluetooth devices: dark", []),
    ("ui:288-bluetooth-options", "Bluetooth device options", []),
    ("ui:289-bluetooth-options-dark", "Bluetooth device options: dark", []),
    ("ui:290-bluetooth-forget", "Forget Bluetooth device", []),
    ("ui:291-bluetooth-forget-dark", "Forget Bluetooth device: dark", []),
    ("ui:292-bluetooth-empty", "Bluetooth: no devices", []),
    ("ui:293-bluetooth-empty-dark", "Bluetooth: no devices, dark", []),
    ("ui:294-bluetooth-unavailable", "Bluetooth unavailable", []),
    ("ui:295-bluetooth-unavailable-dark", "Bluetooth unavailable: dark", []),
    ("ui:296-bluetooth-not-saved", "Bluetooth pairing not saved", []),
    ("ui:297-bluetooth-not-saved-dark", "Bluetooth pairing not saved: dark", []),
    ("ui:298-bluetooth-unreachable", "Bluetooth device unreachable", []),
    ("ui:299-bluetooth-unreachable-dark", "Bluetooth device unreachable: dark", []),
    ("ui:168-busy-scan", "Cancellable scan", []),
    ("ui:169-busy-scan-dark", "Cancellable scan: dark", []),
    ("ui:170-busy-composer", "Sending message", []),
    ("ui:171-busy-composer-dark", "Sending message: dark", []),
    ("ui:172-busy-power-failed", "Power request failed", []),
    ("ui:173-busy-power-failed-dark", "Power request failed: dark", []),

    ("ui:164-dialer-service-unsupported", "Service not supported", []),
    ("ui:165-dialer-service-unsupported-dark", "Service not supported: dark", []),
    ("ui:166-dialer-policy-unavailable", "Carrier rules unavailable", []),
    ("ui:167-dialer-policy-unavailable-dark", "Carrier rules unavailable: dark", []),
    ("ui:320-voicemail-loading", "Looking up voicemail", []),
    ("ui:321-voicemail-loading-dark", "Looking up voicemail: dark", []),
    ("ui:322-voicemail-empty", "Voicemail number not set", []),
    ("ui:323-voicemail-empty-dark", "Voicemail number not set: dark", []),
    ("ui:324-voicemail-unavailable", "Voicemail unavailable", []),
    ("ui:325-voicemail-unavailable-dark", "Voicemail unavailable: dark", []),
    ("ui:156-service-sending", "Service: sending", []),
    ("ui:157-service-answer", "Service: answer", []),
    ("ui:158-service-question", "Service: reply", []),
    ("ui:159-service-long", "Service: scrolling", []),
    ("ui:160-service-unsupported", "Service: not supported", []),
    ("ui:161-service-sending-dark", "Service: sending dark", []),
    ("ui:162-service-answer-dark", "Service: answer dark", []),
    ("ui:163-service-question-dark", "Service: reply dark", []),
    ("real:debian-boot-animation-preview", "Boot animation", []),
    ("real:@home", "Home screen", []),
    ("ui:191-home-wifi-disconnected", "Home with Wi-Fi disconnected", []),
    ("ui:200-settings-search-restored", "Settings focus after clearing search", []),
    ("ui:201-settings-search-restored-dark", "Settings focus after clearing search: dark", []),
    ("real:@menu", "App menu", []),
    ("ui:280-apps-dark", "App menu, dark", []),
    ("real:@shortcuts", "Shortcuts", []),
    ("ui:282-contacts-shortcut", "Saved Contacts shortcut", []),
    ("ui:283-contacts-shortcut-dark", "Saved Contacts shortcut, dark", []),
    ("ui:284-page-unavailable", "Page unavailable", []),
    ("ui:285-page-unavailable-dark", "Page unavailable, dark", []),
    ("real:@notifications", "Notifications", []),
    ("real:@dialer", "Dialer", []),
    ("ui:09-incoming-call", "Incoming call", []),
    ("real:volte-call-with-stock-audio", "VoLTE call", [(18, 131, 222, 158)]),
    ("ui:13-call-history", "Missed calls", []),
    ("real:@call-history", "Call history", [(30, 50, 140, 67), (30, 103, 124, 120)]),
    ("real:@messages", "Messages (handset)", []),
    ("real:@conversation", "Conversation", [(74, 20, 164, 37)]),
    ("real:@message", "Message details", [(6, 48, 132, 64)]),
    ("real:@message-delete", "Delete message", []),
    ("real:@composer", "New message", []),
    ("real:@message-options", "Attach", []),
    ("real:@stored-message-options", "Message options", []),
    ("real:@message-attachments", "Attachments", []),
    ("real:@draft-attachments", "Draft attachments", []),
    ("real:@video-playback", "Video playback", []),
    ("real:@image-viewer", "Photo viewer", []),
    ("real:@image-viewer-zoom", "Photo zoom", []),
    ("real:@voice-note-recording", "Recording a voice note", []),
    ("ui:187-voice-review-dark", "Voice note review: dark", []),
    ("real:@audio-playback", "Voice note playback", []),
    ("ui:19-contacts", "Contacts", []),
    ("ui:40-camera", "Camera", []),
    ("ui:41-gallery", "Gallery", []),
    ("ui:42-gallery-photo", "Camera photo", []),
    ("ui:43-camera-unavailable", "Camera unavailable", []),
    ("ui:44-gallery-empty", "Gallery empty", []),
    ("ui:186-gallery-empty-dark", "Gallery empty: dark", []),
    ("ui:45-gallery-scroll", "Gallery scrolling", []),
    ("ui:46-gallery-unavailable-thumb", "Gallery unavailable thumbnail", []),
    ("ui:47-settings-display", "Display and Home", []),
    ("ui:48-settings-sound", "Sound and vibration", []),
    ("ui:49-settings-time", "Date and time", []),
    ("ui:50-settings-devices", "Bluetooth and USB", []),
    ("ui:51-settings-power", "Power", []),
    ("ui:192-confirm-reboot", "Reboot confirmation", []),
    ("ui:193-confirm-power-off", "Power off confirmation", []),
    ("ui:194-confirm-reboot-dark", "Reboot confirmation: dark", []),
    ("ui:195-confirm-power-off-dark", "Power off confirmation: dark", []),
    ("ui:52-message-details", "Message details", []),
    ("ui:53-devices-dark", "Bluetooth and USB: dark", []),
    ("ui:54-conversation-dark", "Conversation: dark", []),
    ("ui:55-display-dropdown", "Display: focus moved", []),
    ("ui:56-call-active", "Call active", []),
    ("ui:57-call-muted", "Call muted", []),
    ("ui:58-call-speaker", "Call speaker", []),
    ("ui:59-call-dialing", "Call dialing", []),
    ("ui:60-call-ended", "Call ended", []),
    ("ui:61-wifi-options", "Wi-Fi options", []),
    ("ui:62-contacts-options", "Contacts options", []),
    ("ui:63-contact-options", "Contact options", []),
    ("ui:64-voice-review", "Voice note: review", []),
    ("ui:65-voice-options", "Voice note: options", []),
    ("ui:233-voice-discard", "Discard voice note", []),
    ("ui:234-voice-discard-dark", "Discard voice note: dark", []),
    ("ui:66-about-phone", "About phone", []),
    ("ui:67-message-delete", "Delete message", []),
    ("ui:68-toast-light", "Toast", []),
    ("ui:69-appearance-dropdown", "Appearance choices", []),
    ("ui:70-dialer-empty", "Empty dialer", []),
    ("ui:196-dialer-home-symbols", "Dialer symbols from Home", []),
    ("ui:197-dialer-international-prefix", "Dialer international prefix", []),
    ("ui:198-dialer-home-symbols-dark", "Dialer symbols from Home: dark", []),
    ("ui:199-dialer-international-prefix-dark", "Dialer international prefix: dark", []),
    ("ui:71-storage", "Storage", []),
    ("ui:72-battery", "Battery", []),
    ("ui:188-battery-unavailable", "Battery reading unavailable", []),
    ("ui:189-battery-unavailable-dark", "Battery reading unavailable: dark", []),
    ("ui:190-home-battery-unavailable", "Home and cover without a battery reading", []),
    ("ui:202-low-battery", "Low battery", []),
    ("ui:203-low-battery-dark", "Low battery: dark", []),
    ("ui:204-critical-battery", "Critical battery", []),
    ("ui:205-low-battery-cover", "Low battery on the cover", []),
    ("ui:206-wifi-forget-options", "Saved Wi-Fi options", []),
    ("ui:207-wifi-forget-confirm", "Forget network confirmation", []),
    ("ui:208-wifi-forget-confirm-dark", "Forget network confirmation: dark", []),
    ("ui:209-wifi-details-dark", "Wi-Fi details: dark", []),
    ("ui:210-call-answering", "Incoming call connecting", []),
    ("ui:211-call-answering-dark", "Incoming call connecting: dark", []),
    ("ui:212-speed-dial", "Speed dial", []),
    ("ui:213-speed-dial-dark", "Speed dial: dark", []),
    ("ui:214-speed-dial-assign", "Assign a speed dial", []),
    ("ui:215-speed-dial-assign-dark", "Assign a speed dial: dark", []),
    ("ui:216-contacts-return", "Contacts: previous selection", []),
    ("ui:217-contacts-return-dark", "Contacts: previous selection, dark", []),
    ("ui:218-contacts-no-match-options", "Contacts: options from empty search", []),
    ("ui:219-contacts-no-match-options-dark", "Contacts: options from empty search, dark", []),
    ("ui:220-vcard-import-dark", "Import contacts: dark", []),
    ("ui:221-conversation-photo-placeholder", "Conversation thumbnail placeholder", []),
    ("ui:222-conversation-photo-placeholder-dark", "Conversation placeholder: dark", []),
    ("ui:223-message-details-dark", "Message details: dark", []),
    ("ui:224-photo-loading", "Photo loading", []),
    ("ui:225-photo-loading-dark", "Photo loading: dark", []),
    ("ui:73-security", "SIM", []),
    ("ui:74-language", "Language and input", []),
    ("ui:800-mobile-network", "Mobile network", []),
    ("ui:801-mobile-network-dark", "Mobile network: dark", []),
    ("ui:802-mobile-data-off", "Mobile data off", []),
    ("ui:803-mobile-data-off-dark", "Mobile data off: dark", []),
    ("ui:804-mobile-roaming-question", "Allow data roaming?", []),
    ("ui:805-mobile-roaming-question-dark", "Allow data roaming?: dark", []),
    ("ui:806-mobile-roaming-on", "Roaming on", []),
    ("ui:807-mobile-roaming-on-dark", "Roaming on: dark", []),
    ("ui:808-mobile-data-no-plan", "No data plan", []),
    ("ui:809-mobile-data-no-plan-dark", "No data plan: dark", []),
    ("ui:810-hotspot-no-plan", "Hotspot: no data plan", []),
    ("ui:811-hotspot-no-plan-dark", "Hotspot: no data plan, dark", []),
    ("ui:76-shortcuts-empty", "Shortcuts empty", []),
    ("ui:77-shortcuts-add", "Add shortcuts", []),
    ("ui:281-shortcuts-add-dark", "Add shortcuts, dark", []),
    ("ui:78-compose-options", "Compose options", []),
    ("ui:79-empty-messages", "Messages empty", []),
    ("ui:80-empty-contacts", "Contacts empty", []),
    ("ui:81-empty-calls", "Calls empty", []),
    ("ui:82-empty-files", "Files empty", []),
    ("ui:83-empty-notifications", "Notifications empty", []),
    ("real:@contacts-search", "Contact search", []),
    ("real:@contact-details", "Contact details", []),
    ("real:@contact-editor", "Edit contact", []),
    ("real:@contact-delete", "Delete contact", []),
    ("real:@contacts-import-picker", "Import: pick a file", []),
    ("real:@contacts-import-preview", "Import contacts", []),
    ("real:@files", "Files", []),
    ("real:@settings", "Settings", []),
    ("real:@settings-network", "Network & internet", [(30, 69, 150, 88)]),
    ("ui:03-wifi", "Wi-Fi networks", []),
    ("ui:06-wifi-password", "Wi-Fi password", []),
    ("real:@notification-settings", "Notification settings", []),
    ("real:@alert-settings", "Emergency alert settings", []),
    ("real:@emergency-alert", "Emergency alert", []),
    ("real:@alert-history", "Alert history", []),
    ("outer:@outer-clock", "Outer screen: clock", []),
    ("outer:@outer-alert", "Outer screen: alert", []),
    ("ui:84-inline-voice", "Inline voice note", []),
    ("ui:85-inline-voice-dark", "Inline voice dark", []),
    ("ui:86-gallery-share", "Gallery Share", []),
    ("ui:87-photo-share", "Photo Share", []),
    ("ui:88-share-draft-confirm", "Addressed draft confirmation", []),
    ("ui:89-share-compose", "Shared attachment draft", []),
    ("ui:90-files-options", "Files Options", []),
    ("ui:04-messages", "Messages", []),
    ("ui:232-messages-dark", "Messages dark", []),
    ("real:messages-list-dark-current", "Messages dark (handset)", []),
    ("ui:91-messages-search", "Messages search", []),
    ("ui:92-calls-search", "Call history search", []),
    ("ui:93-files-search", "Files search", []),
    ("ui:94-settings-search", "Settings search", []),
    ("ui:95-search-no-matches", "No matching messages", []),
    ("ui:96-settings-search-dark", "Settings search dark", []),
    ("ui:97-search-empty-dark", "Empty search dark", []),
    ("ui:98-share-confirm-dark", "Share confirm dark", []),
    ("ui:99-gallery-share-dark", "Gallery share dark", []),
    ("ui:100-files-search-dark", "Files search dark", []),
    ("ui:101-messages-search-dark", "Messages search dark", []),
    ("ui:102-calls-search-dark", "Calls search dark", []),
    ("ui:103-files-options-dark", "Files options dark", []),
    ("ui:104-photo-share-dark", "Photo share dark", []),
    ("ui:105-share-compose-dark", "Share compose dark", []),
    ("ui:106-file-rename", "Rename file", []),
    ("ui:107-file-details", "File details", []),
    ("ui:108-file-delete", "Delete file", []),
    ("ui:109-photo-details", "Photo details", []),
    ("ui:110-photo-delete", "Delete photo", []),
    ("ui:114-rename-unavailable", "Rename unsupported", []),
    ("ui:115-rename-unavailable-dark", "Rename unsupported dark", []),
    ("ui:116-file-sync-failed", "Storage sync failure", []),
    ("ui:117-file-sync-failed-dark", "Storage sync failure dark", []),
    ("ui:118-settings-save-failed", "Settings save failure", []),
    ("ui:119-settings-save-failed-dark", "Settings save failure dark", []),
    ("ui:120-wifi-details", "Wi-Fi details", []),
    ("ui:121-wifi-dark", "Wi-Fi dark", []),
    ("ui:122-wifi-saved", "Saved network selected", []),
    ("ui:123-wifi-literal-names", "Wi-Fi exact names", []),
    ("ui:124-wifi-empty", "No Wi-Fi networks", []),
    ("ui:125-wifi-scanning", "Scanning Wi-Fi", []),
    ("ui:126-loading-overlay", "Loading", []),
    ("ui:127-camera-loading", "Camera loading", []),
    ("ui:128-loading-overlay-dark", "Loading dark", []),
    ("ui:129-camera-loading-dark", "Camera loading dark", []),
    ("ui:130-gallery-next", "Next photo", []),
    ("ui:131-gallery-next-dark", "Next photo dark", []),
    ("ui:132-gallery-previous-end", "First photo", []),
    ("ui:133-gallery-image-unavailable", "Photo unavailable", []),
    ("ui:134-gallery-image-unavailable-dark", "Photo unavailable dark", []),
    ("ui:135-message-headsup", "Message heads-up", []),
    ("ui:136-message-headsup-dark", "Message heads-up dark", []),
    ("ui:137-outer-message-preview", "Outer message", []),
    ("ui:138-message-notifications", "Conversation notifications", []),
    ("ui:139-message-private-preview", "Private message preview", []),
    ("ui:140-message-preview-setting", "Message preview setting", []),
    ("ui:141-message-notifications-dark", "Conversation notifications dark", []),
    ("ui:142-message-notifications-empty", "No notifications", []),
    ("ui:143-message-notifications-empty-dark", "No notifications dark", []),
    ("ui:144-message-notifications-unavailable", "Notifications unavailable", []),
    ("ui:145-message-notifications-unavailable-dark", "Notifications unavailable dark", []),
    ("ui:146-camera-saving", "Saving photo", []),
    ("ui:147-camera-saving-light", "Saving photo light", []),
    ("ui:148-camera-saved", "Photo saved", []),
    ("ui:149-camera-photo-not-saved", "Photo not saved", []),
    ("ui:150-camera-photo-not-confirmed", "Photo unconfirmed", []),
    ("ui:152-volume-call-steps", "Call volume", []),
    ("ui:153-volume-call-key", "Call volume key", []),
    ("ui:154-volume-media", "Media volume", []),
    ("ui:235-sound-preview", "Sound preview active", []),
    ("ui:236-sound-preview-dark", "Sound preview active: dark", []),
    ("ui:237-sound-muted", "Muted sound preview", []),
    ("ui:238-sound-muted-dark", "Muted sound preview: dark", []),
    ("ui:239-home-earthrise-wallpaper", "Earthrise wallpaper", []),
    ("ui:240-home-alpenglow-wallpaper-dark", "Alpenglow wallpaper: dark", []),
    ("ui:241-home-desert-night-wallpaper", "Desert Night wallpaper", []),
    ("ui:242-stock-wallpaper-choices", "Stock wallpaper choices", []),
    ("ui:243-stock-wallpaper-choices-dark", "Stock wallpaper choices: dark", []),
    ("ui:244-stock-wallpaper-unavailable", "Unavailable stock wallpaper", []),
    ("ui:245-ringtone-picker", "Stock ringtone picker", []),
    ("ui:246-ringtone-picker-dark", "Stock ringtone picker: dark", []),
    ("ui:247-ringtone-preview", "Ringtone preview", []),
    ("ui:248-ringtone-preview-dark", "Ringtone preview: dark", []),
    ("ui:249-ringtone-off", "Ringtone off option", []),
    ("ui:250-ringtone-save-failed", "Ringtone save failed", []),
    ("ui:251-live-appearance-dark", "Settings after switching to dark", []),
    ("ui:252-live-appearance-light", "Settings after switching to light", []),
    ("ui:253-row-action-file-folder", "Files: folder focus", []),
    ("ui:254-row-action-file-folder-dark", "Files: folder focus dark", []),
    ("ui:255-row-action-gallery-folder", "Gallery: folder focus", []),
    ("ui:256-row-action-gallery-folder-dark", "Gallery: folder focus dark", []),
    ("ui:257-row-action-withheld-caller", "Call history: withheld number", []),
    ("ui:258-row-action-withheld-caller-dark", "Call history: withheld number dark", []),
    ("ui:259-row-action-empty-thread", "Empty conversation", []),
    ("ui:260-row-action-empty-thread-dark", "Empty conversation dark", []),
    ("ui:261-sound-invalid-media", "Media volume fallback", []),
    ("ui:262-sound-invalid-media-dark", "Media volume fallback dark", []),
    ("ui:263-sound-invalid-call", "Call volume fallback", []),
    ("ui:264-sound-invalid-call-dark", "Call volume fallback dark", []),
    ("ui:265-toast-incoming-call", "Save result deferred during a call", []),
    ("ui:266-toast-incoming-call-dark", "Save result deferred during a call dark", []),
    ("ui:267-toast-save-after-call", "Save result after a call", []),
    ("ui:268-toast-save-after-call-dark", "Save result after a call dark", []),
    ("ui:269-toast-live-alert", "Save result deferred during an alert", []),
    ("ui:270-toast-live-alert-dark", "Save result deferred during an alert dark", []),
    ("ui:271-toast-save-after-alert", "Save result after an alert", []),
    ("ui:272-toast-save-after-alert-dark", "Save result after an alert dark", []),
    ("ui:155-camera-storage-full", "Camera: storage full", []),
    ("ui:151-camera-shutter", "Shutter feedback", []),
]

COLS, TILE_W, TILE_H, GAP, MARGIN, PAD, LABEL_H = 7, 300, 400, 40, 90, 16, 58
BG, CARD, TEXT = (17, 21, 29), (26, 32, 41), (233, 238, 245)


def capture(name, suffix):
    if name.startswith('@'):
        current=json.loads((SHOTS/'current.json').read_text())
        path=SHOTS/(current[name[1:]]+'-'+suffix+'.png')
        return Image.open(path).convert('RGB')
    found = sorted(SHOTS.glob(f"*-{name}-{suffix}.png"))
    if not found:
        raise SystemExit(f"no screenshot named {name}")
    return Image.open(found[-1]).convert("RGB")


def hide(im, boxes):
    for box in boxes:
        region = im.crop(box)
        w, h = region.size
        region = region.resize((max(1, w // 10), max(1, h // 10)), Image.BILINEAR).resize((w, h), Image.NEAREST)
        im.paste(region.filter(ImageFilter.GaussianBlur(3)), box)
    return im


def rounded(im, radius):
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, im.width - 1, im.height - 1), radius, fill=255)
    out = Image.new("RGBA", im.size)
    out.paste(im, (0, 0), mask)
    return out


def tile(source, boxes):
    kind, name = source.split(":", 1)
    if kind == "real":
        im = hide(capture(name, "main"), boxes).resize((TILE_W, TILE_H), Image.LANCZOS)
    elif kind == "ui":
        im = Image.open(UI / f"{name}.png").convert("RGB").crop((0, 0, 480, 640)).resize((TILE_W, TILE_H), Image.LANCZOS)
    else:
        im = Image.new("RGB", (TILE_W, TILE_H), (8, 10, 14))
        outer = capture(name, "outer").resize((256, 256), Image.NEAREST)
        ox, oy = (TILE_W - 256) // 2, (TILE_H - 256) // 2
        ImageDraw.Draw(im).rounded_rectangle((ox - 10, oy - 10, ox + 265, oy + 265), 18, fill=(0, 0, 0),
                                             outline=(52, 60, 74), width=2)
        im.paste(outer, (ox, oy))
    return rounded(im, 12)


def build():
    rows = -(-len(SCREENS) // COLS)
    card_w, card_h = TILE_W + 2 * PAD, TILE_H + PAD + LABEL_H
    width = 2 * MARGIN + COLS * card_w + (COLS - 1) * GAP
    height = 2 * MARGIN + rows * card_h + (rows - 1) * GAP
    poster = Image.new("RGBA", (width, height), BG + (255,))
    shadow = Image.new("RGBA", poster.size, (0, 0, 0, 0))
    places = []
    for i, entry in enumerate(SCREENS):
        r, c = divmod(i, COLS)
        x0, y0 = MARGIN + c * (card_w + GAP), MARGIN + r * (card_h + GAP)
        places.append((x0, y0, entry))
        ImageDraw.Draw(shadow).rounded_rectangle((x0 + 4, y0 + 14, x0 + card_w + 4, y0 + card_h + 14), 24,
                                                 fill=(0, 0, 0, 120))
    poster = Image.alpha_composite(poster, shadow.filter(ImageFilter.GaussianBlur(14)))
    draw = ImageDraw.Draw(poster)
    label_font = ImageFont.truetype(str(FONT), 23)
    for x0, y0, (source, label, boxes) in places:
        draw.rounded_rectangle((x0, y0, x0 + card_w, y0 + card_h), 24, fill=CARD, outline=(40, 48, 61), width=2)
        poster.alpha_composite(tile(source, boxes), (x0 + PAD, y0 + PAD))
        draw.text((x0 + PAD + 2, y0 + PAD + TILE_H + 16), label, font=label_font, fill=TEXT)
    return poster.convert("RGB")


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build/out/flip-ui-overview.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    image = build()
    image.save(out, optimize=True)
    small = out.with_name(out.stem + "-1600" + out.suffix)
    image.resize((1600, round(image.height * 1600 / image.width)), Image.LANCZOS).save(small, optimize=True)
    print(out, image.size, len(SCREENS), "screens")
