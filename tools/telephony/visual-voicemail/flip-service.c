/* The mailbox side of vvmd as this phone uses it: included at the end of the upload part of vvmd's src/service.c, in the
 * place of vvmd's own sync, download and delete. What differs from vvmd, and why:
 *
 *  - A voicemail stays in the carrier's mailbox until the person deletes it. vvmd empties the mailbox as it downloads, so
 *    a reset or lost phone would lose every voicemail, and calling voicemail would find none.
 *  - Messages are known by their UID (and the mailbox's UIDVALIDITY), so one is downloaded once, and one deleted or heard
 *    by calling voicemail is deleted or heard here too.
 *  - Deleting and hearing work without service: what the carrier has not been told is kept in the settings file and told
 *    by the next sync.
 *  - What the interface shows is two small files beside vvmd's store, each replaced whole: "state", one word (enum
 *    flip_state), then " new" while the carrier told of a voicemail not fetched yet and " busy" during an exchange with
 *    the mailbox; and "list", one line a voicemail, newest first: id, time (Unix), heard (0 or 1), seconds (0 unknown),
 *    caller, sound file; separated by tabs.
 *
 * GPL-2.0-or-later, as vvmd. */

#define FLIP_DELETE "DeletePending"     /* UIDs the person deleted, not yet deleted in the mailbox */
#define FLIP_HEARD "HeardPending"       /* heard here, not yet marked there */
#define FLIP_UNHEARD "UnheardPending"   /* marked there by our own download, to be taken back */
#define FLIP_SKIP "Unreadable"          /* in the mailbox, but not a voicemail this phone can decode */

static const char *const flip_state_words[] = { "waiting", "ready", "offline", "refused", "unavailable" };

static char *
flip_file (const char *name)
{
  return g_build_filename (g_get_home_dir (), name, NULL);
}

static void
flip_write (const char *name, const char *text)
{
  g_autofree char *path = flip_file (name);
  g_autoptr(GError) error = NULL;

  if (!g_file_set_contents_full (path, text, -1, G_FILE_SET_CONTENTS_CONSISTENT, 0600, &error))
    g_warning ("%s not written: %s", name, error->message);
}

static void
flip_show_state (struct vvm_service *service, gboolean exchange)
{
  g_autofree char *text = g_strdup_printf ("%s%s%s\n", flip_state_words[flip_service_known (service)],
    g_key_file_get_boolean (service->settings, SETTINGS_GROUP_SERVICE, "Announced", NULL) ? " new" : "", exchange ? " busy" : "");

  flip_write ("state", text);
}

/* The SIM's state is kept with its settings, so that it is the same after this service ended and started again. */
void
flip_service_state (struct vvm_service *service, enum flip_state state)
{
  g_key_file_set_integer (service->settings, SETTINGS_GROUP_SERVICE, "State", state);
  vvm_settings_sync (service->identity, SETTINGS_STORE, service->settings);
  flip_show_state (service, FALSE);
}

/* The carrier told of a new voicemail: said even while its mailbox cannot be reached. */
void
flip_service_announced (struct vvm_service *service, gboolean announced)
{
  g_key_file_set_boolean (service->settings, SETTINGS_GROUP_SERVICE, "Announced", announced);
}

enum flip_state
flip_service_known (struct vvm_service *service)        /* a SIM just turned on has none: FLIP_WAITING, 0 */
{
  return CLAMP (g_key_file_get_integer (service->settings, SETTINGS_GROUP_SERVICE, "State", NULL), FLIP_WAITING, FLIP_UNAVAILABLE);
}

/* The sound's length: AMR and AMR-WB by their frames (20 ms each), WAV by its header; 0 for anything else. */
int
flip_sound_seconds (const unsigned char *data, gsize length)
{
  static const guint8 narrow[16] = { 13, 14, 16, 18, 20, 21, 27, 32, 6, 1, 1, 1, 1, 1, 1, 1 };
  static const guint8 wide[16] = { 18, 24, 33, 37, 41, 47, 51, 59, 61, 6, 1, 1, 1, 1, 1, 1 };
  gboolean is_wide = length > 9 && !memcmp (data, "#!AMR-WB\n", 9);
  gsize frames = 0;

  if (is_wide || (length > 6 && !memcmp (data, "#!AMR\n", 6)))
    {
      for (gsize at = is_wide ? 9 : 6; at < length; at += (is_wide ? wide : narrow)[data[at] >> 3 & 15])
        frames++;
      return (frames + 25) / 50;
    }
  if (length > 44 && !memcmp (data, "RIFF", 4) && !memcmp (data + 8, "WAVEfmt ", 8))
    {
      guint32 rate = data[28] | data[29] << 8 | data[30] << 16 | (guint32) data[31] << 24;

      return rate ? (length - 44 + rate / 2) / rate : 0;
    }
  return 0;
}

static gint
flip_newest_first (gconstpointer a, gconstpointer b)
{
  const struct voicemail *one = *(struct voicemail *const *) a, *two = *(struct voicemail *const *) b;
  time_t first = curl_getdate (one->message_date, NULL), second = curl_getdate (two->message_date, NULL);

  return first == second ? g_strcmp0 (two->uid, one->uid) : first < second ? 1 : -1;
}

void
flip_service_list (struct vvm_service *service)
{
  g_autoptr(GPtrArray) messages = g_hash_table_get_values_as_ptr_array (service->messages);
  g_autoptr(GString) text = g_string_new (NULL);

  g_ptr_array_sort (messages, flip_newest_first);
  for (guint i = 0; i < messages->len; i++)
    {
      const struct voicemail *message = messages->pdata[i];
      g_auto(GStrv) files = g_strsplit (message->attachments ? message->attachments : "", ";", -1);
      g_autofree char *caller = g_strdelimit (g_strdup (message->message_sender), "\t\r\n", ' ');
      const char *sound = "";
      int seconds = 0;

      for (int f = 0; files[f] && !*sound; f++)
        {
          g_autofree char *data = NULL;
          gsize length = 0;

          if (!g_file_get_contents (files[f], &data, &length, NULL))
            continue;
          seconds = flip_sound_seconds ((unsigned char *) data, length);
          if (seconds || g_str_has_suffix (files[f], ".amr") || g_str_has_suffix (files[f], ".wav"))
            sound = files[f];
        }
      g_string_append_printf (text, "%s\t%ld\t%d\t%d\t%s\t%s\n", message->file_uuid,
                              (long) curl_getdate (message->message_date, NULL),
                              message->lifetime_status == VVM_LIFETIME_STATUS_READ, seconds, caller, sound);
    }
  flip_write ("list", text->str);
}

/* --- what the carrier has not been told yet: lists of UIDs in the settings file --------------------------------- */
static char **
flip_uids (struct vvm_service *service, const char *list)
{
  char **uids = g_key_file_get_string_list (service->settings, SETTINGS_GROUP_SERVICE, list, NULL, NULL);

  return uids ? uids : g_new0 (char *, 1);
}

static void
flip_uids_set (struct vvm_service *service, const char *list, const char *const *uids)
{
  if (uids && *uids)
    g_key_file_set_string_list (service->settings, SETTINGS_GROUP_SERVICE, list, uids, g_strv_length ((char **) uids));
  else
    g_key_file_remove_key (service->settings, SETTINGS_GROUP_SERVICE, list, NULL);
  vvm_settings_sync (service->identity, SETTINGS_STORE, service->settings);
}

static void
flip_uids_add (struct vvm_service *service, const char *list, const char *uid)
{
  g_auto(GStrv) uids = flip_uids (service, list);
  g_autoptr(GStrvBuilder) builder = g_strv_builder_new ();
  g_auto(GStrv) all = NULL;

  if (!uid || g_strv_contains ((const char *const *) uids, uid))
    return;
  g_strv_builder_addv (builder, (const char **) uids);
  g_strv_builder_add (builder, uid);
  all = g_strv_builder_end (builder);
  flip_uids_set (service, list, (const char *const *) all);
}

/* --- the mailbox ------------------------------------------------------------------------------------------------- */
static size_t
flip_validity_cb (char *line, size_t size, size_t count, void *user_data)
{
  g_autofree char *text = g_strndup (line, size * count);
  const char *found = strstr (text, "[UIDVALIDITY ");
  guint64 *validity = user_data;

  if (found)
    *validity = g_ascii_strtoull (found + strlen ("[UIDVALIDITY "), NULL, 10);
  return size * count;
}

/* COMMAND in the open mailbox; its untagged answer, or NULL. */
static char *
flip_command (struct vvm_service *service, const char *command, guint64 *validity)
{
  struct struct_string chunk = { g_string_new (NULL) };
  CURLcode res;

  curl_easy_setopt (service->curl, CURLOPT_URL, service->mailbox_URI);
  curl_easy_setopt (service->curl, CURLOPT_CUSTOMREQUEST, command);
  curl_easy_setopt (service->curl, CURLOPT_WRITEFUNCTION, curl_string_cb);
  curl_easy_setopt (service->curl, CURLOPT_WRITEDATA, (void *) &chunk);
  curl_easy_setopt (service->curl, CURLOPT_HEADERFUNCTION, validity ? flip_validity_cb : NULL);
  curl_easy_setopt (service->curl, CURLOPT_HEADERDATA, validity);
  vvm_service_set_host_resolve (service);
  res = curl_easy_perform (service->curl);
  curl_easy_setopt (service->curl, CURLOPT_CUSTOMREQUEST, NULL);
  curl_easy_setopt (service->curl, CURLOPT_HEADERFUNCTION, NULL);
  curl_easy_setopt (service->curl, CURLOPT_HEADERDATA, NULL);
  flip_last = res;
  if (res == CURLE_OK)
    return g_string_free (chunk.response, FALSE);
  g_warning ("%.10s failed: %s", command, curl_easy_strerror (res));
  g_string_free (chunk.response, TRUE);
  return NULL;
}

/* The UIDs of "* SEARCH 4 8 15" (one line or several, any or none), or NULL when the mailbox did not answer. */
static char **
flip_search (struct vvm_service *service, const char *what, guint64 *validity)
{
  g_autofree char *command = g_strdup_printf ("UID SEARCH %s", what);
  g_autofree char *answer = flip_command (service, command, validity);
  g_autoptr(GStrvBuilder) builder = g_strv_builder_new ();
  g_auto(GStrv) lines = NULL;

  if (!answer)
    return NULL;
  lines = g_strsplit_set (answer, "\r\n", -1);
  for (int i = 0; lines[i]; i++)
    {
      g_auto(GStrv) words = NULL;

      if (g_ascii_strncasecmp (lines[i], "* SEARCH", 8))
        continue;
      words = g_strsplit (lines[i] + 8, " ", -1);
      for (int w = 0; words[w]; w++)
        if (*words[w] && strspn (words[w], "0123456789") == strlen (words[w]))
          g_strv_builder_add (builder, words[w]);
    }
  return g_strv_builder_end (builder);
}

/* Tell the mailbox what a pending list holds; the list is kept until it has answered. */
static gboolean
flip_tell (struct vvm_service *service, const char *list, const char *flags)
{
  g_auto(GStrv) uids = flip_uids (service, list);
  g_autofree char *joined = NULL, *command = NULL, *answer = NULL, *expunged = NULL;

  if (!*uids)
    return TRUE;
  joined = g_strjoinv (",", uids);
  command = g_strdup_printf ("UID STORE %s %s", joined, flags);
  if (!(answer = flip_command (service, command, NULL)))
    return FALSE;
  if (!strcmp (list, FLIP_DELETE) && !(expunged = flip_command (service, "EXPUNGE", NULL)))
    return FALSE;
  flip_uids_set (service, list, NULL);
  return TRUE;
}

static void
flip_forget_message (struct vvm_service *service, struct voicemail *message)
{
  g_autofree char *uuid = g_strdup (message->file_uuid);
  g_autofree char *attachments = g_strdup (message->attachments);

  vvm_message_unregister (service, message);
  vvm_store_remove_attachments (service->identity, uuid, attachments);
  vvm_store_remove (service->identity, uuid);
}

static void
flip_set_heard (struct vvm_service *service, struct voicemail *message)
{
  GKeyFile *meta = vvm_store_meta_open (service->identity, message->file_uuid);

  message->lifetime_status = VVM_LIFETIME_STATUS_READ;
  g_key_file_set_integer (meta, "info", "LifetimeStatus", message->lifetime_status);
  vvm_store_meta_close (service->identity, message->file_uuid, meta, TRUE);
  emit_msg_status_changed (message->dbus_path, "read");
}

/* One voicemail from the mailbox into the store. FALSE: the mailbox did not answer (tried again later). One that cannot
 * be decoded or stored is noted as such, and never holds up the others. */
static gboolean
flip_download (struct vvm_service *service, const char *uid, gboolean heard)
{
  struct sms_control_message by_uid = { .uid = (char *) uid };
  struct voicemail *message = g_new0 (struct voicemail, 1);
  g_autofree char *name = NULL, *folder = NULL;

  /* the download marks it heard in the mailbox: known before it starts, so that it is taken back whatever happens */
  if (!heard)
    flip_uids_add (service, FLIP_UNHEARD, uid);
  if (!vvmd_service_retrieve_headers (service, uid, &by_uid, message) || !vvm_service_retrieve_vvm_email (service, message))
    {
      vvm_util_delete_vvm_message (message);
      return FALSE;
    }
  message->file_uuid = vvm_store_generate_uuid_objpath ();
  message->lifetime_status = heard ? VVM_LIFETIME_STATUS_READ : VVM_LIFETIME_STATUS_NOT_READ;
  /* a caller who hides the number may leave no From; a voicemail is never dropped for a missing field */
  if (!message->message_sender)
    message->message_sender = g_strdup ("");
  if (!message->to)
    message->to = g_strdup ("");
  if (!message->message_date || curl_getdate (message->message_date, NULL) < 0)
    {
      g_autoptr(GDateTime) now = g_date_time_new_now_utc ();

      g_free (message->message_date);
      message->message_date = g_date_time_format (now, "%Y%m%d %H:%M:%S");
    }
  folder = g_strstrip (vvm_store_get_path (service->identity, " "));
  name = g_strconcat (message->file_uuid, VVM_META_EMAIL_SUFFIX, NULL);
  message->email_filepath = g_strconcat (folder, name, NULL);
  if (!message->content_type || !vvm_store (service->identity, message->contents, NULL, strlen (message->contents), name, NULL) ||
      !vvm_util_decode_vvm_all_email_attachments (message, folder) || !message->attachments ||
      !vvm_service_store_headers (service, message))
    {
      g_warning ("a voicemail could not be decoded or stored");
      vvm_store_remove_attachments (service->identity, message->file_uuid, message->attachments);
      vvm_store_remove (service->identity, message->file_uuid);
      vvm_util_delete_vvm_message (message);
      flip_uids_add (service, FLIP_SKIP, uid);
      return TRUE;
    }
  g_clear_pointer (&message->contents, g_free);
  vvm_message_register (service, message);
  emit_message_added (service, message);
  return TRUE;
}

/* The mailbox numbers its messages anew: every UID known here names nothing, or another voicemail. */
static void
flip_renumbered (struct vvm_service *service, guint64 validity)
{
  static const char *const lists[] = { FLIP_DELETE, FLIP_HEARD, FLIP_UNHEARD, FLIP_SKIP };
  guint64 known = g_key_file_get_uint64 (service->settings, SETTINGS_GROUP_SERVICE, "UIDValidity", NULL);

  if (!validity || validity == known)
    return;
  if (known)
    {
      g_autoptr(GPtrArray) messages = g_hash_table_get_values_as_ptr_array (service->messages);

      for (guint i = 0; i < messages->len; i++)
        flip_forget_message (service, messages->pdata[i]);
      for (guint i = 0; i < G_N_ELEMENTS (lists); i++)
        flip_uids_set (service, lists[i], NULL);
    }
  g_key_file_set_uint64 (service->settings, SETTINGS_GROUP_SERVICE, "UIDValidity", validity);
  vvm_settings_sync (service->identity, SETTINGS_STORE, service->settings);
}

static gboolean
flip_exchange (struct vvm_service *service)
{
  g_auto(GStrv) there = NULL, heard = NULL, deleted = NULL, unheard = NULL, skipped = NULL;
  g_autoptr(GPtrArray) messages = NULL;
  g_autoptr(GHashTable) here = g_hash_table_new (g_str_hash, g_str_equal);
  guint64 validity = 0;

  if (!(there = flip_search (service, "NOT DELETED", &validity)))
    return FALSE;
  flip_renumbered (service, validity);
  /* first the flags our own downloads set, then the person's own, which win */
  if (!flip_tell (service, FLIP_UNHEARD, "-FLAGS (\\Seen)") || !flip_tell (service, FLIP_HEARD, "+FLAGS (\\Seen)") ||
      !(heard = flip_search (service, "SEEN", NULL)))
    return FALSE;
  deleted = flip_uids (service, FLIP_DELETE);
  if (!flip_tell (service, FLIP_DELETE, "+FLAGS (\\Deleted)"))
    return FALSE;

  messages = g_hash_table_get_values_as_ptr_array (service->messages);
  for (guint i = 0; i < messages->len; i++)
    {
      struct voicemail *message = messages->pdata[i];

      if (!message->uid || !g_strv_contains ((const char *const *) there, message->uid))
        {
          flip_forget_message (service, message);       /* deleted by calling voicemail, or expired */
          continue;
        }
      g_hash_table_add (here, message->uid);
      if (message->lifetime_status != VVM_LIFETIME_STATUS_READ && g_strv_contains ((const char *const *) heard, message->uid))
        flip_set_heard (service, message);
    }
  skipped = flip_uids (service, FLIP_SKIP);
  /* newest first: the one just left is the one waited for */
  for (guint i = g_strv_length (there); i-- > 0; )
    if (!g_hash_table_contains (here, there[i]) && !g_strv_contains ((const char *const *) deleted, there[i]) &&
        !g_strv_contains ((const char *const *) skipped, there[i]))
      {
        if (!flip_download (service, there[i], g_strv_contains ((const char *const *) heard, there[i])))
          return FALSE;
        flip_service_list (service);
      }
  return flip_tell (service, FLIP_UNHEARD, "-FLAGS (\\Seen)");
}

/* Bring this phone and the mailbox to the same. TRUE: done; FALSE: to be tried again, unless the login was refused. */
int
vvm_service_sync_vvm_imap_server (struct vvm_service *service)
{
  gboolean done = FALSE;

  flip_last = CURLE_OK;
  flip_show_state (service, TRUE);
  if (service->mailbox_active || vvm_service_activate_vvm_imap_server (service))
    {
      activate_curl_structure (service);
      done = flip_exchange (service);
      deactivate_curl_structure (service);
      service->curl = NULL;
    }
  if (!done && flip_last == CURLE_LOGIN_DENIED)
    vvm_service_deactivate_vvm_imap_server (service);
  if (done)
    flip_service_announced (service, FALSE);
  flip_service_list (service);
  flip_service_state (service, done ? FLIP_READY : flip_last == CURLE_LOGIN_DENIED ? FLIP_REFUSED : FLIP_OFFLINE);
  return done;
}
