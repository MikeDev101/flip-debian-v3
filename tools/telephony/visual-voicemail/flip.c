/* vvmd's plugin for this phone, in the place of its ModemManager one. vvmd's own needs the texts and the mobile data
 * connection of ModemManager; here the texts are in the phone's own store, and a mailbox is reached over Wi-Fi as well.
 * So the plugin does nothing by itself: flip-vvm (root) tells it which SIM is in and hands it the carrier's texts, and
 * sends the ones it composes. Interface org.flip.VisualVoicemail, object /org/kop316/vvm/flip:
 *
 *   Open(sim, type, prefix, mcc) → on      this SIM's mailbox, if visual voicemail is on for it; else nothing is open
 *   TurnOn(sim, type, prefix, mcc)         waits for the carrier's answer
 *   TurnOff()                              forgets the mailbox, its password and the copies here
 *   Compose(what) → text                   "activate", "deactivate" or "status", in the open SIM's protocol
 *   Text(text)                             a text of the carrier's
 *   Sync()                                 now
 *
 * vvmd's own interface (org.kop316.vvm: messages, MarkRead, Delete) is as vvmd's documentation says.
 * It is started by D-Bus when called and ends when nothing is left to do. GPL-2.0-or-later, as vvmd. */
#include <errno.h>
#include <glib/gstdio.h>
#include <signal.h>
#include <string.h>

#include "vvm.h"
#include "dbus.h"
#include "vvmutil.h"
#include "flip-service.h"

#define IDLE_SECONDS 30

static const char interface_xml[] =
  "<node><interface name='org.flip.VisualVoicemail'>"
  "<method name='Open'><arg type='s' direction='in'/><arg type='s' direction='in'/><arg type='s' direction='in'/>"
  "<arg type='s' direction='in'/><arg type='b' direction='out'/></method>"
  "<method name='TurnOn'><arg type='s' direction='in'/><arg type='s' direction='in'/><arg type='s' direction='in'/>"
  "<arg type='s' direction='in'/></method>"
  "<method name='TurnOff'/>"
  "<method name='Compose'><arg type='s' direction='in'/><arg type='s' direction='out'/></method>"
  "<method name='Text'><arg type='s' direction='in'/></method>"
  "<method name='Sync'/>"
  "</interface></node>";

static GDBusNodeInfo *interface;
static guint registration, idle_timer, sync_timer, failures;
static struct vvm_service *service;     /* the open SIM's */
static char *sim, *protocol, *prefix;

static gboolean
idle (gpointer unused)
{
  raise (SIGTERM);      /* D-Bus starts it again for the next call */
  return G_SOURCE_REMOVE;
}

static void
busy (void)
{
  g_clear_handle_id (&idle_timer, g_source_remove);
  if (!sync_timer)
    idle_timer = g_timeout_add_seconds (IDLE_SECONDS, idle, NULL);
}

static void sync_in (guint seconds);

/* The carrier gave a mailbox and has not refused its login: a refused one is not tried again by itself, only after the
 * carrier's next status text, since the carrier may lock it. */
static gboolean
has_mailbox (void)
{
  enum flip_state state = flip_service_known (service);

  return state == FLIP_READY || state == FLIP_OFFLINE;
}

static gboolean
sync_now (gpointer unused)
{
  static const guint again[] = { 60, 300, 1800, 3600 };

  sync_timer = 0;
  if (service && has_mailbox ())
    {
      if (vvm_service_sync_vvm_imap_server (service))
        failures = 0;
      else if (has_mailbox ())
        {
          sync_in (again[MIN (failures, G_N_ELEMENTS (again) - 1)]);
          failures++;
        }
    }
  busy ();
  return G_SOURCE_REMOVE;
}

static void
sync_in (guint seconds)
{
  g_clear_handle_id (&sync_timer, g_source_remove);
  sync_timer = seconds ? g_timeout_add_seconds (seconds, sync_now, NULL) : g_idle_add (sync_now, NULL);
}

void
flip_changed (void)
{
  flip_service_list (service);
  sync_in (1);          /* several deleted one after the other are told at once */
}

/* The network came back: what waits for it is done now. */
static void
network_changed (GNetworkMonitor *monitor, gboolean available, gpointer unused)
{
  if (available && failures && sync_timer)
    {
      failures = 0;
      sync_in (5);
    }
}

static void
shut (void)
{
  if (service)
    {
      vvm_service_unregister (service);
      vvm_service_unref (service);
    }
  service = NULL;
  failures = 0;
  g_clear_handle_id (&sync_timer, g_source_remove);
  g_clear_pointer (&sim, g_free);
  g_clear_pointer (&protocol, g_free);
  g_clear_pointer (&prefix, g_free);
}

static void
remove_shown (void)
{
  static const char *const names[] = { "state", "list" };

  for (guint i = 0; i < G_N_ELEMENTS (names); i++)
    {
      g_autofree char *path = g_build_filename (g_get_home_dir (), names[i], NULL);

      g_unlink (path);
    }
}

static gboolean
is_on (const char *identity)
{
  g_autofree char *path = vvm_store_get_path (identity, SETTINGS_STORE);

  return g_file_test (path, G_FILE_TEST_IS_REGULAR);
}

static void
open_sim (const char *identity, const char *type, const char *client_prefix, const char *mcc)
{
  if (!service || g_strcmp0 (sim, identity))
    {
      shut ();
      service = vvm_service_create ();
      vvm_service_set_identity (service, identity);
      vvm_service_set_country_code (service, mcc);
      vvm_service_register (service);
      sim = g_strdup (identity);
      flip_service_list (service);
      flip_service_state (service, flip_service_known (service));
    }
  g_free (protocol);
  protocol = g_strdup (type);
  g_free (prefix);
  prefix = g_strdup (client_prefix);
}

/* The folder of a SIM's mailbox, whole: vvmd's settings and messages. */
static void
forget (const char *identity)
{
  g_autofree char *folder = g_strstrip (vvm_store_get_path (identity, " "));
  g_autoptr(GDir) dir = g_dir_open (folder, 0, NULL);
  const char *name;

  while (dir && (name = g_dir_read_name (dir)))
    {
      g_autofree char *path = g_build_filename (folder, name, NULL);

      g_unlink (path);
    }
  g_rmdir (folder);
}

static void
status_text (const char *text)
{
  static void (*const set[]) (struct vvm_service *, const char *) = {
    vvm_service_set_hostname, vvm_service_set_port, vvm_service_set_username, vvm_service_set_password,
    vvm_service_set_language, vvm_service_set_greeting_length, vvm_service_set_voice_signature_length,
    vvm_service_set_tui_password_length };
  struct sms_control_message *told = g_new0 (struct sms_control_message, 1);
  const char *values[G_N_ELEMENTS (set)];

  vvm_util_parse_status_sms_message (text, told, protocol);
  values[0] = told->mailbox_hostname; values[1] = told->mailbox_port; values[2] = told->mailbox_username;
  values[3] = told->mailbox_password; values[4] = told->language; values[5] = told->greeting_length;
  values[6] = told->voice_signature_length; values[7] = told->TUI_password_length;
  if (told->provision_status != VVM_PROVISION_STATUS_NEW && told->provision_status != VVM_PROVISION_STATUS_READY)
    {
      g_message ("the carrier's status is %d: no mailbox", told->provision_status);
      flip_service_state (service, FLIP_UNAVAILABLE);
    }
  else
    {
      for (guint i = 0; i < G_N_ELEMENTS (set); i++)
        if (values[i])
          set[i] (service, values[i]);
      vvm_service_set_subscription_configuration (service, protocol);
      flip_service_state (service, FLIP_READY);
      vvm_service_deactivate_vvm_imap_server (service);   /* the server or the password may be new */
      failures = 0;
      sync_in (0);
    }
  vvm_util_delete_status_message (told);
}

static void
call (GDBusConnection *connection, const char *sender, const char *path, const char *name, const char *method,
      GVariant *parameters, GDBusMethodInvocation *invocation, gpointer unused)
{
  const char *identity, *type, *client_prefix, *mcc, *text = NULL;

  if (!strcmp (method, "Open") || !strcmp (method, "TurnOn"))
    {
      gboolean turn_on = !strcmp (method, "TurnOn");

      g_variant_get (parameters, "(&s&s&s&s)", &identity, &type, &client_prefix, &mcc);
      if (!*identity || strspn (identity, "0123456789abcdef") != strlen (identity))
        {
          g_dbus_method_invocation_return_error (invocation, G_DBUS_ERROR, G_DBUS_ERROR_INVALID_ARGS, "Not a SIM");
          return;
        }
      if (turn_on || is_on (identity))
        {
          open_sim (identity, type, client_prefix, mcc);
          if (turn_on)          /* asked again: the carrier's next answer decides */
            flip_service_state (service, FLIP_WAITING);
        }
      else
        {
          shut ();
          remove_shown ();
        }
      g_dbus_method_invocation_return_value (invocation, turn_on ? NULL : g_variant_new ("(b)", service != NULL));
      busy ();
      return;
    }
  if (!service)
    {
      g_dbus_method_invocation_return_error (invocation, G_DBUS_ERROR, G_DBUS_ERROR_FAILED, "Visual voicemail is off");
      busy ();
      return;
    }
  if (!strcmp (method, "TurnOff"))
    {
      g_autofree char *was = g_strdup (sim);

      shut ();
      forget (was);
      remove_shown ();
    }
  else if (!strcmp (method, "Compose"))
    {
      g_autofree char *composed = NULL;

      g_variant_get (parameters, "(&s)", &text);
      composed = !strcmp (text, "activate") ? vvm_util_create_activate_sms (prefix, protocol) :
                 !strcmp (text, "deactivate") ? vvm_util_create_deactivate_sms (prefix, protocol) :
                 !strcmp (text, "status") ? vvm_util_create_status_sms (prefix, protocol) : NULL;
      if (composed)
        g_dbus_method_invocation_return_value (invocation, g_variant_new ("(s)", composed));
      else
        g_dbus_method_invocation_return_error (invocation, G_DBUS_ERROR, G_DBUS_ERROR_NOT_SUPPORTED, "No such text");
      busy ();
      return;
    }
  else if (!strcmp (method, "Text"))
    {
      g_variant_get (parameters, "(&s)", &text);
      switch (vvm_util_parse_sms_message_type (text, prefix, protocol))
        {
        case SMS_MESSAGE_STATUS:
          status_text (text);
          break;
        case SMS_MESSAGE_SYNC:
          /* "ev=NM": a new message; AT&T's text names no event */
          if (strstr (text, "ev=NM") || g_str_has_prefix (text, "MBOXUPDATE"))
            {
              flip_service_announced (service, TRUE);
              flip_service_state (service, flip_service_known (service));
            }
          failures = 0;
          sync_in (0);
          break;
        default:
          break;
        }
    }
  else if (!strcmp (method, "Sync"))
    {
      failures = 0;
      sync_in (0);
    }
  g_dbus_method_invocation_return_value (invocation, NULL);
  busy ();
}

static const GDBusInterfaceVTable vtable = { .method_call = call };

static int
flip_init (void)
{
  g_autoptr(GError) error = NULL;

  interface = g_dbus_node_info_new_for_xml (interface_xml, NULL);
  registration = g_dbus_connection_register_object (vvm_dbus_get_connection (), VVM_PATH "/flip",
                                                    interface->interfaces[0], &vtable, NULL, NULL, &error);
  if (!registration)
    {
      g_critical ("no interface: %s", error->message);
      return -EIO;
    }
  g_signal_connect (g_network_monitor_get_default (), "network-changed", G_CALLBACK (network_changed), NULL);
  busy ();
  return 0;
}

static void
flip_exit (void)
{
  shut ();
  g_dbus_connection_unregister_object (vvm_dbus_get_connection (), registration);
  g_dbus_node_info_unref (interface);
}

VVM_PLUGIN_DEFINE (flip, flip_init, flip_exit)
