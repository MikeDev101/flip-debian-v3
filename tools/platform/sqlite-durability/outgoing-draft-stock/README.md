# Stock outgoing lifecycle: draft -> outbox -> sent / failed (SMS and MMS)

Static trace of the stock TCL Flip 2 4058G image (2026-11-23 19:27 EST). Evidence only: no design, nothing run on a
handset (stock Android is never booted, AGENTS.md), so every claim below is from code. Labels:
**TRACED** (read in stock code; location given), **INFERRED** (follows from traced code plus stated Android/SQLite
semantics that were not themselves traced in this image), **UNRESOLVED**.

## Sources (all byte-identical to stock/system/system.img, checked with debugfs dump + cmp/sha256)
- /system/priv-app/FPMessaging/FPMessaging.apk (sha256 760f17c9f0b6e81a...): package com.android.mms (CAF/AOSP "Mms"
  app). jadx 1.5.0; methods jadx could not decompile were read in smali (build/logs/smali/FPMessaging).
- /system/priv-app/MtkTelephonyProvider/MtkTelephonyProvider.apk (sha256 d50a7d0dd6000564...): SmsProvider,
  MmsProvider, MmsSmsDatabaseHelper (baksmali 2.5.2 for insertInner/update and the schema strings).
- /system/framework/framework.jar (android.provider.Telephony$Sms, android.telephony.SmsManager,
  com.google.android.mms.pdu.PduPersister), telephony-common.jar (SMSDispatcher and SmsTracker),
  mediatek-telephony-common.jar (MtkGsmSMSDispatcher), framework-res.apk (SQLite defaults).
- Stock FPMessaging sends MMS through its own TransactionService/SendTransaction/HttpUtils.httpConnection; it never
  calls SmsManager.sendMultimediaMessage, so the framework MmsService is not on the stock MMS send path. **TRACED**
  (no sendMultimediaMessage reference in the app; Transaction.sendPdu calls HttpUtils.httpConnection).

Column meanings: sms.type 1 inbox, 2 sent, 3 draft, 4 outbox, 5 failed, 6 queued. sms.status 32 pending delivery
report, values of 64 and above mean failed. pdu.msg_box 2 sent, 3 drafts, 4 outbox. pdu.m_type 128 is M-Send.req.
pending_msgs.err_type 1 means a transient failure and values of 10 and above mean a permanent one (ERR_TYPE_GENERIC_PERMANENT).

## 1. SMS: identity and lifecycle

**Identity: a new row; the draft is deleted afterwards. TRACED.** An SMS draft is its own sms row (type 3). Sending
inserts a different row, type 6, then deletes the thread's type-3 rows. The new row's URI `content://sms/<_id>` is
the message's only identity from then until the end.

| Step | Row state after the step | Evidence |
|---|---|---|
| Save draft | sms row type 3 (thread_id, body, address); the provider first deletes the thread's other type-3 rows, then inserts. These are separate statements, with no transaction. | WorkingMessage.updateDraftSmsMessage inserts into content://sms with type=3. SmsProvider.insertInner runs `delete ... "thread_id=? AND type=?"` and then insert; insertInner has no beginTransaction (TRACED). |
| Send pressed | Nothing is written yet. A worker thread runs preSendSmsWorker. | WorkingMessage.send, then composeAndSendSms, which starts the "WorkingMessage.send SMS" thread (TRACED). |
| Queue | A **new** row per recipient, inserted into `content://sms/queued`. The provider sets type=6 (URI match 26). Columns: sub_id, address, date = the time Send was pressed, read=1, body, thread_id, status=32 if a delivery report was requested. date_sent and seen are not written. | SmsMessageSender.queueMessage, then MmsUtils.addMessageToUri (TRACED). |
| Kick | Broadcast `com.android.mms.transaction.SEND_MESSAGE` (extra subscription) to SmsReceiver, which starts SmsReceiverService. | SmsMessageSender.queueMessage (TRACED). |
| Draft removed | Deletes `content://sms/conversations/<thread>` where "type=3". This runs **after** the queue insert, and it also runs when queueing threw or was skipped. | WorkingMessage.preSendSmsWorker then deleteDraftSmsMessage. sendSmsWorker catches and only logs exceptions (TRACED). |
| Pick | Per subscription, one message in flight. The worker takes the oldest queued row (`content://sms/queued`, "sub_id=?", "date ASC"), but only when the in-memory map `mSending[sub]` is false. | SmsReceiverService.handleSendMessage and sendFirstQueuedMessage (TRACED). |
| Outbox | `Telephony.Sms.moveMessageToFolder(uri, 4, 0)`: UPDATE type=4, read=1, error_code=0 on `content://sms/<id>`. It must affect exactly 1 row; otherwise MmsException, and the row goes to Failed with error 1. | SmsSingleRecipientSender.sendMessage, and framework Telephony$Sms.moveMessageToFolder (TRACED). |
| Submit | `SmsManager.sendMultipartTextMessage(dest, smsc, parts, sentIntents, deliveryIntents, priority, expectMore, validity)`. Each part has a sentIntent: broadcast MESSAGE_SENT, data = the row URI, to SmsReceiver. The last part's intent carries extra "SendNextMsg"=true and requestCode 1; the other parts use requestCode 0. Only the last part has a deliveryIntent (MessageStatusReceiver, data = the row URI). | SmsSingleRecipientSender.sendMessage (TRACED). |
| Sent | Result OK with "SendNextMsg": moveMessageToFolder(uri, 2, errorCode) sets type=2, read=1, error_code=<errorCode extra>. date is not changed. Then the next queued row is sent. | SmsReceiverService.handleSmsSent (TRACED). |
| No service | Result RADIO_OFF(2) or NO_SERVICE(4): moveMessageToFolder(uri, 6, err) sets type=6, read=0, error_code. It registers for service state. When the service returns, sendFirstQueuedMessage sends the **same row** again, all its parts. | handleSmsSent, handleServiceStateChanged (TRACED). |
| Failed | FDN failure (6), any other error, or MmsException at submit: messageFailedToSend runs moveMessageToFolder(uri, 5, err), which sets type=5, read=0, error_code. A send-failed notification follows. On a sentIntent failure, the next queued row is sent only when the failing intent carried "SendNextMsg". | handleSmsSent, messageFailedToSend, sendFirstQueuedMessage (TRACED). |
| Delivery report | `content://sms/status/<id>` gets status=<TP-Status> and date_sent=now. | MessageStatusService.updateMessageStatus (TRACED). |
| Thread side effects | The thread's error count changes when type enters or leaves 5, or when status crosses 64 (trigger update_threads_error_on_update_sms). The thread's date and snippet change on any update of date, body or type. | MmsSmsDatabaseHelper trigger strings (TRACED). |

"Sending" in the stock UI means an SMS whose box is 4 or 6 (5 shows as failed). MessageItem.isOutgoingMessage,
isSending and isFailedMessage (TRACED).

## 2. MMS: identity and lifecycle

**Identity: the same pdu row from draft to sent. TRACED.** The row moves between boxes by
`PduPersister.move(uri, box)`, which is a single UPDATE of msg_box on that _id and returns `<box URI>/<_id>`. The
retry and failure state lives in a pending_msgs row keyed by `msg_id = pdu._id`.

| Step | Row state after the step | Evidence |
|---|---|---|
| Save draft | A pdu row with msg_box=3 (persist to `content://mms/drafts`, returning `content://mms/drafts/<id>`), plus addr and part rows. | WorkingMessage.asyncUpdateDraftMmsMessage and createDraftMmsMessage, then PduPersister.persist (TRACED). |
| Send with no saved draft | First a placeholder pdu is inserted **directly into `content://mms/outbox`**: msg_box=4, m_type=128, thread_id, text_only, sub_id. PduPersister.persist(sendReq, thatUri) then fills that **same** row: persist with an id in the URI does an UPDATE rather than an insert. | WorkingMessage.sendMmsWorker (smali; the decompiler failed), and PduPersister.persist (TRACED). |
| Send from a saved draft | updateDraftMmsMessage brings the headers and parts on `content://mms/drafts/<id>` up to date. Any SMS draft of the thread is deleted. finalResize runs. sub_id is updated. | sendMmsWorker (smali, TRACED). |
| Outbox + pending | MmsMessageSender.sendMessage loads the PDU, then updateHeaders(date = now/1000, message class, size, report flags). For a drafts URI it calls move(uri, `content://mms/outbox`): the trigger insert_mms_pending_on_update (m_type 128, msg_box changes to 4) inserts pending_msgs(proto_type 1, msg_id, msg_type 128, err_type 0, err_code 0, retry_index 0, due_time 0) in the same statement. For any other URI it inserts that pending_msgs row explicitly. It then starts TransactionService. | MmsMessageSender.sendMessage; trigger in createMmsTriggers (TRACED). |
| Too many pending | When the outbox size is over the limit, markMmsMessageWithError moves the row to the outbox and sets pending_msgs err_type=10, which shows as failed. | WorkingMessage.markMmsMessageWithError (TRACED). |
| Submit | TransactionService.onNewIntent (no "uri" extra) queries PduPersister.getPendingMessages(now), which is pending_msgs WHERE "err_type < 10 AND due_time <= now". It launches a SendTransaction for each M-Send.req. SendTransaction.run updates pdu `date` (in seconds), composes the PDU, and runs Transaction.sendPdu, which is an HTTP POST. | TransactionService.onNewIntent (smali), PduPersister.getPendingMessages, SendTransaction.run (smali) (TRACED). |
| Sent | M-Send.conf with status 128: update resp_st, then update m_id, then move(uri, `content://mms/sent`). The trigger delete_mms_pending_on_update deletes the pending_msgs row. These are three separate statements. | SendTransaction.run (smali), trigger (TRACED). |
| Send failure | resp_st is written when the MMSC answers with an error. The transaction state becomes FAILED. RetryScheduler.scheduleRetry sets retry_index+1, last_try=now and due_time=now+interval, where retry_scheme is {0, 60 s, 5 min, 10 min, 30 min}, limit 5 (def_retry_times -1). Below the limit err_type=1 and an alarm (ACTION_ONALARM) fires TransactionService again. At the limit, or for certain resp_st codes, err_type=10, pdu read=0, and a send-failed notification. **msg_box stays 4 (outbox) in both cases**: a failed MMS is outbox + err_type >= 10. | RetryScheduler.update and scheduleRetry (smali), DefaultRetryScheme, FPMessaging resources (TRACED). |
| No data / APN | onNetworkUnavailable also runs scheduleRetry, which spends a retry, then sets the alarm. | TransactionService.onNetworkUnavailable (smali, TRACED). |
| Thread side effects | threads.error rises when err_type reaches 10 or more for m_type 128, and falls when the row leaves box 4/5 or is deleted (update_threads_error_on_update_mms, ..._on_move_mms, ..._on_delete_mms). | Trigger strings (TRACED). |

UI: an MMS is failed when err_type >= 10 (or err_type 3 with config_manual_resend, which is false in stock). It is
"sending" when msg_box=4 and not failed. MessageItem (TRACED).

## 3. Durability relative to the first submission

- SMS: the queued insert and then the outbox UPDATE are each committed by the provider **before**
  sendMultipartTextMessage is called. Order: addMessageToUri (type 6) -> SEND_MESSAGE broadcast -> moveMessageToFolder
  (4), which must return 1 row -> sendMultipartTextMessage. The draft delete comes after the queued insert. **TRACED.**
- MMS: msg_box=4 and the pending_msgs row are committed before TransactionService is started. The HTTP POST happens
  later on the SendTransaction thread, after a further `date` UPDATE. **TRACED.**
- Atomicity: every step is a separate ContentResolver call, and each one is an autocommit statement in the provider:
  SmsProvider.insertInner/update and MmsProvider have no beginTransaction on these paths. Triggers make "move to
  outbox + insert pending row" atomic only on the draft path. **TRACED** (no transaction calls in the smali of
  insertInner/update).
- Journal: MmsSmsDatabaseHelper calls setWriteAheadLoggingEnabled(false) (TRACED). The stock framework-res defaults are
  db_default_journal_mode TRUNCATE and db_default_sync_mode FULL (TRACED). That this rollback-journal FULL mode is the
  one in effect for mmssms.db is **INFERRED** (it is AOSP SQLiteDatabase behaviour when WAL is disabled).
- The framework writes nothing to the provider for FPMessaging's SMS. It is the default SMS app,
  SmsTracker.persistSentMessageIfRequired is gated on SmsApplication.shouldWriteMessageForPackage, and the public API
  passes no message URI (tracker mMessageUri is null). TRACED gate; that the gate is false for the default app is
  **INFERRED** (AOSP semantics).
- FPMessaging stores no TP message reference or submission id: the MSG_REF_NUM extra is ignored. **TRACED** (no
  reader in the app).

## 4. Process death and reboot

| Situation | What stock does | Label |
|---|---|---|
| Reboot (BOOT_COMPLETED), SMS | SmsReceiverService.handleBootCompleted runs moveOutboxMessagesToFailedBox: UPDATE `content://sms/outbox` SET type=5, error_code=1, read=0 WHERE "type = 4". Every outbox row becomes **Failed**, is **not resent**, and a send-failed notification is raised when unread failed rows exist. Then, for each active subscription, sendFirstQueuedMessage runs: **queued (type 6) rows are resent automatically**, the same row. The path is BootReceiver (manifest BOOT_COMPLETED), which forwards the intent to SmsReceiverService. | TRACED |
| Reboot, MMS | BootReceiver starts TransactionService, which resends every pending_msgs row with err_type < 10 that is due. **Outbox MMS are resent automatically**, the same row and the same pending row (retry_index kept). Rows with err_type >= 10 stay failed. There is no MMS "mark failed at boot" sweep. MmsSystemEventReceiver also starts TransactionService on CONNECTIVITY_CHANGE (mobile data on, MMS network available), on SIM loaded and on airplane mode off. | TRACED |
| FPMessaging process killed after submission, phone process alive | The sentIntent PendingIntent is still fired. SmsReceiver is a manifest receiver for MESSAGE_SENT (scheme content), so the app is restarted and handleSmsSent updates the row normally. | TRACED receiver; survival of the PendingIntent across process death INFERRED (Android semantics) |
| FPMessaging killed between the outbox UPDATE and submission, or the phone process dies with trackers in flight | The row stays type 4 and shows "Sending" until the next boot sweep turns it Failed. Nothing sweeps it at app start. moveOutboxMessagesToQueuedBox (outbox to queued, which would resend) is reachable only through ACTION_SEND_INACTIVE_MESSAGE, whose only sender is MmsApp.activePendingMessages, which **has no caller** (dead code). | TRACED (no invoke of activePendingMessages in the smali) |
| mSending after app death | It is a static in-memory map, so it is lost. The next SEND_MESSAGE or service-state event sends the oldest *queued* row; a stuck type-4 row is never re-picked. | TRACED |
| Killed between the queued insert and the draft delete | Both rows survive: queued (sent later by boot or the next kick) and the type-3 draft. | INFERRED from the order |
| Killed during a new MMS, after the outbox placeholder insert but before the explicit pending_msgs insert | An outbox pdu with no pending_msgs row: never picked by TransactionService, never marked failed, shown "sending" indefinitely. | INFERRED from the order (no sweep found) |
| Killed after the MMSC accepted the message but before move to Sent | The pending row is still err_type 0 or 1, so the message is resent at the next TransactionService start. A duplicate on the MMSC side is possible: the stored tr_id is reloaded, but whether the MMSC deduplicates is unknown. | INFERRED; MMSC behaviour UNRESOLVED |

Correction to stale-sending/PROPOSAL.md ("on a return to service, moveOutboxMessagesToQueuedBox +
sendFirstQueuedMessage resends"): a return to service only calls sendFirstQueuedMessage on **queued** (type 6) rows.
moveOutboxMessagesToQueuedBox is dead in stock, as above. The boot half of that note is confirmed, with the exact
method and columns given above.

## 5. Delete, Cancel and Resend

- **Delete** (thread Options, "Delete"): DeleteMessageListener calls startDelete on the item URI (`content://sms/<id>` or
  the MMS URI), with "locked=0" unless the message is locked. The menu is built without any isSending check: it is
  removed only for an MMS notification (m_type 130) that is downloading. So **an outbox, queued or sending message can
  be deleted**. TRACED (ComposeMessageActivity menu construction and DeleteMessageListener).
  - SMS deleted in flight: the later MESSAGE_SENT still arrives with data `content://sms/<id>`. moveMessageToFolder
    updates 0 rows and logs "failed to move", nothing is recreated, and the queue moves on. TRACED (update by URI);
    the 0-row outcome is INFERRED.
  - **Hazard**: `sms._id` is `INTEGER PRIMARY KEY` **without AUTOINCREMENT** (TRACED, schema string). If the deleted
    row had the highest _id, the next sms insert (an incoming SMS, a new queued row) can reuse it. The late callback
    would then move that unrelated row to Sent, Failed or Queued. INFERRED (SQLite rowid reuse). `pdu._id` is
    `AUTOINCREMENT` (TRACED), so MMS ids are never reused.
  - MMS deleted in flight: the trigger delete_mms_pending_on_delete removes the pending row. A running SendTransaction
    keeps going: its later updates and the move to Sent hit 0 rows. A failure finds no pending row, and scheduleRetry
    does nothing when the count is not 1. TRACED triggers and scheduleRetry guard; the runtime outcome is INFERRED.
- **Cancel**: there is no cancel for an outgoing message. TransactionService's "canceluri" is sent only by
  MessageListItem's download-cancel dialog, and only RetrieveTransaction overrides cancelTransaction (Transaction's
  default is empty). TRACED.
- **Resend**, offered for failed outgoing items: SMS box 5; MMS err_type >= 10.
  - SMS (ComposeMessageActivity.resendMessage, then editSmsMessageItem): **deletes** the failed row
    (`content://sms/<id>`), puts its body back in the composer, then sends normally. The result is a **new row and a
    new _id** (queued insert). The folder view MailBoxMessageContent.resendShortMessage does the same in the reverse
    order: a new SmsMessageSender queue insert first, then a delete of the old URI. TRACED.
  - MMS (resendMessage, then WorkingMessage.load): move(uri, `content://mms/drafts`), which goes 4 -> 3. The trigger
    deletes the pending row and the thread error count drops. The message is then sent through sendMmsWorker and
    MmsMessageSender: move from drafts to outbox and a fresh pending row (retry_index 0). **Same pdu _id.** TRACED.
  - "Edit" of a failed SMS (editSmsMessageItem) deletes the row the same way. TRACED.

## 6. Multipart SMS and partial submission

- One sms row per message (per recipient). There is no per-part record in FPMessaging, and no part count is stored.
  TRACED.
- The framework (SMSDispatcher.sendMultipartText, MtkGsmSMSDispatcher.sendMultipartText) builds one SmsTracker per
  part with a shared AtomicInteger of unsent parts and an AtomicBoolean "any part failed". It submits all parts back to
  back (sendSubmitPdu per tracker, without waiting for acks). A part with SMS_FAIL_RETRY is retried up to 3 times,
  2 s apart. With the phone not in service (non-IMS), the part fails at once. TRACED.
- Callbacks (SmsTracker.onSent and onFailed):
  - A part that completes while others are still pending fires its own sentIntent with that part's result. A failure
    also carries "errorCode". "SendNextMsg" is not added.
  - The **last part to complete** (in completion order, not position) fires its sentIntent through
    AsyncPersistOrUpdateTask with "SendNextMsg"=true. Its result code is **that part's own result**: RESULT_OK if it
    succeeded, even when an earlier part failed.
  - TRACED (decompiled SmsTracker).
- What FPMessaging records:
  - A failed non-final part moves the row to Failed (type 5).
  - A final OK with "SendNextMsg" then moves it to **Sent (type 2)**. Stock can therefore end with "Sent" for a
    message one of whose parts failed.
  - When the last-completing part failed, the row ends Failed.
  - INFERRED: needs Intent.fillIn's extra merge (AOSP semantics) and the completion order. The individual handlers are
    TRACED.
- A no-service result on any part puts the row back to Queued (6). When service returns, the **whole message, all
  parts**, is submitted again under the same row. A part that had already gone is sent twice. INFERRED from the
  handlers (TRACED).
- Process death mid-multipart:
  - The app dying alone: callbacks still arrive (section 4).
  - The phone process or the device dying: the row stays type 4 and becomes Failed (error_code 1) at boot. Stock does
    not know whether any part went out.
  - TRACED sweep; partial knowledge INFERRED.

## 7. What stock evidence implies for the smallest association between an outgoing row and its submission (stock facts only)

1. Stock's only link between a submission and its row is the row's content URI (`content://sms/<_id>`), carried as
   the Intent data of every per-part sentIntent and of the delivery intent. MMS uses `pending_msgs.msg_id = pdu._id`.
   There is no separate submission id, no part ledger and no stored message reference.
2. SMS state is one column, `type`: 3 draft (a separate row), 6 queued, 4 outbox (submitting), 2 sent, 5 failed.
   Detail is in `error_code`, `read` and `status`. Sending a draft creates a new row and deletes the draft. Resend
   creates another new row.
3. MMS state is `pdu.msg_box` (3, 4, 2) plus one `pending_msgs` row: err_type, retry_index, due_time, last_try.
   Failure is "msg_box 4 with err_type >= 10". Draft, send and resend keep the same `pdu._id`.
4. The outbox or pending state is committed before the PDU reaches the radio or the MMSC, step by step and without a
   multi-statement transaction.
5. After a reboot, stock turns every SMS in outbox (type 4) into Failed (error_code 1, unread), with no resend. It
   resends every queued SMS (type 6) and every outbox MMS with a live pending row.
6. Stock lets a sending message be deleted and has no cancel. A late callback addresses the row by _id. SMS _ids can
   be reused (no AUTOINCREMENT); MMS _ids cannot.
7. For multipart SMS the final state follows the last part to complete, not all the parts: a partial failure can end
   as Sent, and a no-service retry resends every part.

## Unresolved
- Per-carrier overlays (RRO, MCC/MNC-qualified resources) of retry_scheme, def_retry_times (flagged
  config-varying), config_manual_resend and config_retry_always: only the default config was read.
- The exact form of the URI that MmsProvider.insert returns for the outbox placeholder. It is not a drafts URI, so the
  explicit pending_msgs insert path applies either way. MmsProvider.update and delete were not decompiled; the smali
  string constants of update show no msg_box or date rewrite.
- The SMS-over-IMS path (ImsSmsDispatcher, MtkImsSmsDispatcher) is assumed to share the SmsTracker callbacks; it was
  not traced part by part.
- Whether an MMSC deduplicates a resent M-Send.req that has the same stored transaction id.
- The completion order of parts on this modem, which decides the multipart final state in section 6. That needs a
  runtime trace on the phone; nothing here was observed at runtime.
