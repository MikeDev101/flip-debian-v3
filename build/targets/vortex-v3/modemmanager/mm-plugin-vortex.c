/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * ModemManager plugin for the modem of the Vortex V3 (MT6739, driver vortex-ccci). Built against Debian's
 * ModemManager 1.24.0 and loaded by it unchanged. The generic plugin does everything but:
 *
 *  - packet data: a context is started and ended with the stock vendor commands (AT+EAPNACT), and travels over the
 *    link that AT+EPDN names (wwan0, wwan0-1, ...; vortex-modem makes them, with the stock names ccmni0 to ccmni3
 *    as alternative names), not over PPP on the AT port;
 *  - every interface the modem reports up or down is acknowledged (AT+EIF), as stock does. Without that the modem
 *    never reuses an interface: after 18 connections it refuses every other one until the phone restarts;
 *  - an interface with IPv6 that no context of ours uses is the IMS one: vortex-ims-link sets up its link and tells the
 *    modem its address (AT+EIF ipupdate), as the stock RIL's NetAgent does; the modem holds IMS until then;
 *  - radio off and on (AT+EFUN); with VoLTE on, IMS is switched on again before the radio;
 *  - texts: the modem hands each one over and is told that it arrived once it is on flash, as stock does. (The generic
 *    way leaves them on the SIM, which has room for two.) The phone's message store takes them from there, not
 *    ModemManager: its Messaging interface lists none;
 *  - the commands of the phone's own programs, on /run/flip-modem.sock (vortex-service.h).
 *
 * Data is IPv4 only. docs/platform/vortex-v3/MODEM-KERNEL-INTEGRATION.md
 */
#include <config.h>
#include <fcntl.h>
#include <string.h>
#include <unistd.h>

#include "ModemManager.h"
#define _LIBMM_INSIDE_MM
#include <libmm-glib.h>

#include "mm-base-bearer.h"
#include "mm-base-modem-at.h"
#include "mm-bearer-list.h"
#include "mm-broadband-modem.h"
#include "mm-errors-types.h"
#include "mm-base-sim.h"
#include "mm-iface-modem.h"
#include "mm-iface-modem-3gpp.h"
#include "mm-iface-modem-3gpp-ussd.h"
#include "mm-iface-modem-messaging.h"
#include "mm-iface-modem-voice.h"
#include "mm-log-object.h"
#include "mm-modem-helpers.h"
#include "mm-plugin-common.h"
#include "vortex-parse.h"
#include "vortex-service.h"
#include "../../../../tools/platform/calling/flip_calling.h"

#include <stdio.h>

#define RADIO_TIMEOUT_S 30
#define LINK_TIMEOUT_MS 5000
#define NO_INTERFACE    G_MAXUINT
#define COMMAND_SOCKET  "/run/flip-modem.sock"
#define IMS_LINK        "/usr/local/lib/vortex-modem/vortex-ims-link"
/* a context of ours that the interface belongs to is connected by then. Looked at every second; decided at once when
 * the interface cannot be one of ours: none of ours connecting, and ours already connected elsewhere, or mobile data
 * off, or airplane mode (the IMS link over Wi-Fi waited the whole 10 s before: seen on the phone, 2026-12-24) */
#define IMS_LINK_WAIT_S 10

/*****************************************************************************/
/* One packet data context */

#define MM_TYPE_BEARER_VORTEX (mm_bearer_vortex_get_type ())
G_DECLARE_FINAL_TYPE (MMBearerVortex, mm_bearer_vortex, MM, BEARER_VORTEX, MMBaseBearer)

struct _MMBearerVortex {
    MMBaseBearer parent;
    guint        cid;       /* these two while connected */
    guint        interface; /* or NO_INTERFACE */
};

G_DEFINE_TYPE (MMBearerVortex, mm_bearer_vortex, MM_TYPE_BASE_BEARER)

typedef enum {
    STEP_LOOK,     /* does the context run already? It does when ModemManager was restarted under it. */
    STEP_ALLOW,
    STEP_CONFIG,
    STEP_ACTIVATE,
    STEP_CONTEXT,
    STEP_INTERFACE,
} ConnectStep;

typedef struct {
    MMBaseModem   *modem;
    ConnectStep    step;
    gboolean       activated; /* by this attempt, so it ends with it if it fails */
    gboolean       found;
    VortexContext  context;
    guint          interface;
    gchar         *address;
    GError        *error;
} ConnectContext;

static void connect_step (GTask *task);

static void
connect_context_free (ConnectContext *ctx)
{
    vortex_context_clear (&ctx->context);
    g_free (ctx->address);
    g_clear_error (&ctx->error);
    g_object_unref (ctx->modem);
    g_free (ctx);
}

static MMBaseModem *
bearer_get_modem (MMBearerVortex *self)
{
    MMBaseModem *modem = NULL;

    g_object_get (self, MM_BASE_BEARER_MODEM, &modem, NULL);
    return modem;
}

static void
end_context (MMBaseModem *modem, guint cid, GAsyncReadyCallback callback, gpointer user_data)
{
    g_autofree gchar *command = g_strdup_printf ("+EAPNACT=0,%u,0", cid);

    mm_base_modem_at_command (modem, command, MM_BASE_BEARER_DEFAULT_DISCONNECTION_TIMEOUT, FALSE, callback, user_data);
}

static void
connect_undo_ready (MMBaseModem *modem, GAsyncResult *res, GTask *task)
{
    ConnectContext *ctx = g_task_get_task_data (task);

    mm_base_modem_at_command_finish (modem, res, NULL);
    g_task_return_error (task, g_steal_pointer (&ctx->error));
    g_object_unref (task);
}

/* Takes the error. */
static void
connect_failed (GTask *task, GError *error)
{
    ConnectContext *ctx = g_task_get_task_data (task);

    if (ctx->activated && ctx->found) {
        ctx->error = error;
        end_context (ctx->modem, ctx->context.cid, (GAsyncReadyCallback) connect_undo_ready, task);
        return;
    }
    g_task_return_error (task, error);
    g_object_unref (task);
}

static gboolean
announce (const gchar *uevent)
{
    int      fd = open (uevent, O_WRONLY | O_CLOEXEC); /* not g_file_set_contents(): that replaces the file */
    gboolean done = fd >= 0 && write (fd, "add", 3) == 3;

    if (fd >= 0)
        close (fd);
    return done;
}

static void
connect_done (GTask *task, MMPort *port)
{
    MMBearerVortex             *self = g_task_get_source_object (task);
    ConnectContext             *ctx = g_task_get_task_data (task);
    g_autoptr(MMBearerIpConfig) config = mm_bearer_ip_config_new ();

    mm_bearer_ip_config_set_method (config, MM_BEARER_IP_METHOD_STATIC);
    mm_bearer_ip_config_set_address (config, ctx->address);
    mm_bearer_ip_config_set_prefix (config, 32);
    mm_bearer_ip_config_set_dns (config, (const gchar **) ctx->context.dns);
    mm_bearer_ip_config_set_mtu (config, ctx->context.mtu);

    self->cid = ctx->context.cid;
    self->interface = ctx->interface;
    g_task_return_pointer (task, mm_bearer_connect_result_new (port, config, NULL),
                           (GDestroyNotify) mm_bearer_connect_result_unref);
    g_object_unref (task);
}

static void
link_ready (MMBaseModem *modem, GAsyncResult *res, GTask *task)
{
    GError           *error = NULL;
    g_autoptr(MMPort) port = mm_base_modem_wait_link_port_finish (modem, res, &error);

    if (port)
        connect_done (task, port);
    else
        connect_failed (task, error);
}

/* The link the modem uses. ModemManager takes the first one by itself; it takes another one only while the modem is
 * there already, so that one is announced when it is needed. */
static void
connect_link (GTask *task, const gchar *reply)
{
    ConnectContext    *ctx = g_task_get_task_data (task);
    g_autoptr(MMPort)  port = NULL;
    g_autofree gchar  *name = NULL;
    g_autofree gchar  *uevent = NULL;

    if (!vortex_parse_ifst (reply, ctx->context.cid, &ctx->interface, &ctx->address)) {
        connect_failed (task, g_error_new (MM_CORE_ERROR, MM_CORE_ERROR_FAILED,
                                           "no interface or IPv4 address for the context"));
        return;
    }
    name = ctx->interface % 100 ? g_strdup_printf ("wwan0-%u", ctx->interface % 100) : g_strdup ("wwan0");
    port = mm_base_modem_get_port (ctx->modem, name);
    if (port) {
        connect_done (task, port);
        return;
    }
    uevent = g_strdup_printf ("/sys/class/net/%s/uevent", name);
    if (!announce (uevent)) {
        connect_failed (task, g_error_new (MM_CORE_ERROR, MM_CORE_ERROR_FAILED,
                                           "the modem uses a link that does not exist: %s", name));
        return;
    }
    mm_base_modem_wait_link_port (ctx->modem, "net", name, LINK_TIMEOUT_MS, (GAsyncReadyCallback) link_ready, task);
}

static void
connect_ready (MMBaseModem *modem, GAsyncResult *res, GTask *task)
{
    MMBearerVortex *self = g_task_get_source_object (task);
    ConnectContext *ctx = g_task_get_task_data (task);
    const gchar    *apn = mm_bearer_properties_get_apn (mm_base_bearer_peek_config (MM_BASE_BEARER (self)));
    const gchar    *reply;
    GError         *error = NULL;

    reply = mm_base_modem_at_command_finish (modem, res, &error);
    if (!reply) {
        connect_failed (task, error);
        return;
    }
    if (ctx->step == STEP_ACTIVATE)
        ctx->activated = TRUE;
    if (ctx->step == STEP_LOOK || ctx->step == STEP_CONTEXT)
        ctx->found = vortex_parse_context (reply, apn, &ctx->context);
    if (ctx->step == STEP_CONTEXT && !ctx->found) {
        connect_failed (task, g_error_new (MM_CORE_ERROR, MM_CORE_ERROR_FAILED, "the modem has no context for the APN"));
        return;
    }
    if (g_cancellable_set_error_if_cancelled (g_task_get_cancellable (task), &error)) {
        connect_failed (task, error);
        return;
    }
    if (ctx->step == STEP_INTERFACE) {
        connect_link (task, reply);
        return;
    }
    ctx->step = ctx->found ? STEP_INTERFACE : ctx->step + 1;
    connect_step (task);
}

static void
connect_step (GTask *task)
{
    MMBearerVortex     *self = g_task_get_source_object (task);
    ConnectContext     *ctx = g_task_get_task_data (task);
    MMBearerProperties *config = mm_base_bearer_peek_config (MM_BASE_BEARER (self));
    g_autofree gchar   *command = NULL;
    guint               timeout = 10;

    switch (ctx->step) {
    case STEP_LOOK:
    case STEP_CONTEXT:
        command = g_strdup ("+CGCONTRDP");
        break;
    case STEP_ALLOW:
        command = g_strdup ("+EDALLOW=1");
        break;
    case STEP_CONFIG:
        /* mobile data on, data while roaming */
        command = g_strdup_printf ("+ECNCFG=1,%d,,0", mm_bearer_properties_get_allow_roaming (config));
        break;
    case STEP_ACTIVATE:
        command = g_strdup_printf ("+EAPNACT=1,\"%s\",\"default\",0", mm_bearer_properties_get_apn (config));
        timeout = MM_BASE_BEARER_DEFAULT_CONNECTION_TIMEOUT;
        break;
    case STEP_INTERFACE:
        command = g_strdup_printf ("+EPDN=%u,\"ifst\",0", ctx->context.cid);
        break;
    default:
        g_assert_not_reached ();
    }
    /* Not cancellable: whatever the modem has started must be known. connect_ready() looks at the cancellable. */
    mm_base_modem_at_command (ctx->modem, command, timeout, FALSE, (GAsyncReadyCallback) connect_ready, task);
}

static void
bearer_connect (MMBaseBearer *bearer, GCancellable *cancellable, GAsyncReadyCallback callback, gpointer user_data)
{
    MMBearerProperties *config = mm_base_bearer_peek_config (bearer);
    MMBearerIpFamily    family = mm_bearer_properties_get_ip_type (config);
    ConnectContext     *ctx;
    GTask              *task = g_task_new (bearer, cancellable, callback, user_data);

    /* connect_ready() reads the cancellable itself, to end what was started */
    g_task_set_check_cancellable (task, FALSE);
    if (!vortex_apn_valid (mm_bearer_properties_get_apn (config))) {
        g_task_return_new_error (task, MM_CORE_ERROR, MM_CORE_ERROR_INVALID_ARGS, "a valid APN is needed");
        g_object_unref (task);
        return;
    }
    if (family == MM_BEARER_IP_FAMILY_IPV6) {
        g_task_return_new_error (task, MM_CORE_ERROR, MM_CORE_ERROR_UNSUPPORTED, "only IPv4 is supported");
        g_object_unref (task);
        return;
    }
    ctx = g_new0 (ConnectContext, 1);
    ctx->modem = bearer_get_modem (MM_BEARER_VORTEX (bearer));
    ctx->step = STEP_LOOK;
    g_task_set_task_data (task, ctx, (GDestroyNotify) connect_context_free);
    connect_step (task);
}

static MMBearerConnectResult *
bearer_connect_finish (MMBaseBearer *bearer, GAsyncResult *res, GError **error)
{
    return g_task_propagate_pointer (G_TASK (res), error);
}

/* Is the context of this bearer still active? A value of MMBearerConnectionStatus. */
static void
status_ready (MMBaseModem *modem, GAsyncResult *res, GTask *task)
{
    MMBearerVortex *self = g_task_get_source_object (task);
    const gchar    *reply;
    GError         *error = NULL;
    GList          *contexts = NULL, *l;
    gboolean        active = FALSE;

    reply = mm_base_modem_at_command_finish (modem, res, &error);
    if (reply)
        contexts = mm_3gpp_parse_cgact_read_response (reply, &error);
    if (error) {
        g_task_return_error (task, error);
        g_object_unref (task);
        return;
    }
    for (l = contexts; l; l = g_list_next (l)) {
        MM3gppPdpContextActive *context = l->data;

        active |= context->cid == self->cid && context->active;
    }
    mm_3gpp_pdp_context_active_list_free (contexts);
    g_task_return_int (task, active ? MM_BEARER_CONNECTION_STATUS_CONNECTED : MM_BEARER_CONNECTION_STATUS_DISCONNECTED);
    g_object_unref (task);
}

static void
bearer_status (MMBaseBearer *bearer, GAsyncReadyCallback callback, gpointer user_data)
{
    g_autoptr(MMBaseModem) modem = bearer_get_modem (MM_BEARER_VORTEX (bearer));

    mm_base_modem_at_command (modem, "+CGACT?", 10, FALSE, (GAsyncReadyCallback) status_ready,
                              g_task_new (bearer, NULL, callback, user_data));
}

static MMBearerConnectionStatus
bearer_status_finish (MMBaseBearer *bearer, GAsyncResult *res, GError **error)
{
    GError *inner_error = NULL;
    gssize  value = g_task_propagate_int (G_TASK (res), &inner_error);

    if (inner_error) {
        g_propagate_error (error, inner_error);
        return MM_BEARER_CONNECTION_STATUS_UNKNOWN;
    }
    return (MMBearerConnectionStatus) value;
}

static void
disconnect_checked (MMBaseBearer *bearer, GAsyncResult *res, GTask *task)
{
    GError *refused = g_task_get_task_data (task);

    /* the modem refuses to end a context that is gone (radio off, network): that is what was asked for */
    if (bearer_status_finish (bearer, res, NULL) == MM_BEARER_CONNECTION_STATUS_DISCONNECTED)
        g_task_return_boolean (task, TRUE);
    else
        g_task_return_error (task, g_error_copy (refused));
    g_object_unref (task);
}

static void
disconnect_ready (MMBaseModem *modem, GAsyncResult *res, GTask *task)
{
    GError *error = NULL;

    if (mm_base_modem_at_command_finish (modem, res, &error)) {
        g_task_return_boolean (task, TRUE);
        g_object_unref (task);
        return;
    }
    g_task_set_task_data (task, error, (GDestroyNotify) g_error_free);
    bearer_status (g_task_get_source_object (task), (GAsyncReadyCallback) disconnect_checked, task);
}

static void
bearer_disconnect (MMBaseBearer *bearer, GAsyncReadyCallback callback, gpointer user_data)
{
    MMBearerVortex        *self = MM_BEARER_VORTEX (bearer);
    g_autoptr(MMBaseModem) modem = bearer_get_modem (self);

    end_context (modem, self->cid, (GAsyncReadyCallback) disconnect_ready, g_task_new (bearer, NULL, callback, user_data));
}

static gboolean
bearer_disconnect_finish (MMBaseBearer *bearer, GAsyncResult *res, GError **error)
{
    return g_task_propagate_boolean (G_TASK (res), error);
}

static void
mm_bearer_vortex_init (MMBearerVortex *self)
{
    self->interface = NO_INTERFACE;
}

static void
mm_bearer_vortex_class_init (MMBearerVortexClass *klass)
{
    MMBaseBearerClass *bearer_class = MM_BASE_BEARER_CLASS (klass);

    bearer_class->connect = bearer_connect;
    bearer_class->connect_finish = bearer_connect_finish;
    bearer_class->disconnect = bearer_disconnect;
    bearer_class->disconnect_finish = bearer_disconnect_finish;
    /* No load_connection_status: the modem says when an interface goes down, so nothing asks every 30 s */
    bearer_class->reload_connection_status = bearer_status;
    bearer_class->reload_connection_status_finish = bearer_status_finish;
}

/*****************************************************************************/
/* The modem */

#define MM_TYPE_BROADBAND_MODEM_VORTEX (mm_broadband_modem_vortex_get_type ())
G_DECLARE_FINAL_TYPE (MMBroadbandModemVortex, mm_broadband_modem_vortex, MM, BROADBAND_MODEM_VORTEX, MMBroadbandModem)

#define RSSI_THRESHOLDS 8
#define RSSI_LOOK_S     2

struct _MMBroadbandModemVortex {
    MMBroadbandModem parent;
    GSocketService  *commands;
    guint            storage;    /* the one that is read for texts, from 1; 0: none */
    gboolean         read_again;
    guint            tone;       /* the keypad tone playing, by its handle; 0: none */
    guint            tone_last;  /* the last handle given */
    guint            tone_limit; /* its stop when the phone sends none */
    MMPortSerial    *held;       /* the AT port, kept open while the modem is disabled; NULL: not held */
    guint            rssi_watch; /* Wi-Fi's signal, looked at while the modem wants its thresholds; 0: not */
    gint             rssi_thr[RSSI_THRESHOLDS];
    guint            rssi_count;
    gint             rssi_band;  /* how many thresholds the signal last told was at or above; -1: none told */
};

static void iface_modem_init (MMIfaceModemInterface *iface);
static void iface_modem_messaging_init (MMIfaceModemMessagingInterface *iface);
static void iface_modem_voice_init (MMIfaceModemVoiceInterface *iface);
static void iface_modem_3gpp_ussd_init (MMIfaceModem3gppUssdInterface *iface);
static MMIfaceModemVoiceInterface *iface_modem_voice_parent;

G_DEFINE_TYPE_WITH_CODE (MMBroadbandModemVortex, mm_broadband_modem_vortex, MM_TYPE_BROADBAND_MODEM,
                         G_IMPLEMENT_INTERFACE (MM_TYPE_IFACE_MODEM, iface_modem_init)
                         G_IMPLEMENT_INTERFACE (MM_TYPE_IFACE_MODEM_MESSAGING, iface_modem_messaging_init)
                         G_IMPLEMENT_INTERFACE (MM_TYPE_IFACE_MODEM_VOICE, iface_modem_voice_init)
                         G_IMPLEMENT_INTERFACE (MM_TYPE_IFACE_MODEM_3GPP_USSD, iface_modem_3gpp_ussd_init))

static void
interface_down (MMBaseBearer *bearer, gpointer interface)
{
    MMBearerVortex *self = MM_BEARER_VORTEX (bearer);

    if (self->interface != GPOINTER_TO_UINT (interface))
        return;
    self->interface = NO_INTERFACE;
    /* ended by the network; when it was asked to end, the disconnection reports it */
    if (mm_base_bearer_get_status (bearer) == MM_BEARER_STATUS_CONNECTED)
        mm_base_bearer_report_connection_status (bearer, MM_BEARER_CONNECTION_STATUS_DISCONNECTED);
}

static void
acknowledged (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;

    if (!mm_base_modem_at_command_finish (self, res, &error))
        mm_obj_warn (self, "interface state not acknowledged: %s", error->message);
}

/* vortex-ims-link up|down <interface> [<address type> <rest of the report>]; it logs to ModemManager's journal */
static void
ims_link (MMBroadbandModemVortex *self, const gchar *verb, guint interface, guint type, const gchar *rest)
{
    g_autofree gchar  *id = g_strdup_printf ("%u", interface);
    g_autofree gchar  *kind = g_strdup_printf ("%u", type);
    const gchar       *argv[] = { IMS_LINK, verb, id, kind, rest, NULL };
    g_autoptr(GError)  error = NULL;

    if (!g_spawn_async (NULL, (gchar **) argv, NULL, G_SPAWN_DEFAULT, NULL, NULL, NULL, &error))
        mm_obj_warn (self, "IMS link %s %u: %s", verb, interface, error->message);
}

/* one of the phone's switches, as Settings writes it (/etc/flip/NAME holding 1 or 0) */
static gboolean
flip_setting (const gchar *name, gboolean fallback)
{
    g_autofree gchar *path = g_build_filename ("/etc/flip", name, NULL), *text = NULL;

    if (!g_file_get_contents (path, &text, NULL, NULL))
        return fallback;
    g_strstrip (text);
    return g_str_equal (text, "1") ? TRUE : g_str_equal (text, "0") ? FALSE : fallback;
}

typedef struct {
    MMBroadbandModemVortex *self;
    guint                   interface, type;
    gchar                  *rest;
    guint                   left;       /* looks left, one a second */
    gboolean                connecting; /* one of ours is still connecting (it may be this interface's) */
    gboolean                elsewhere;  /* one of ours is connected on another interface */
} ImsCandidate;

static void
ims_candidate_free (ImsCandidate *candidate)
{
    g_object_unref (candidate->self);
    g_free (candidate->rest);
    g_free (candidate);
}

static void
ours (MMBaseBearer *bearer, gpointer data)
{
    ImsCandidate *candidate = data;

    if (MM_BEARER_VORTEX (bearer)->interface == candidate->interface)
        candidate->type = 0;
    else if (mm_base_bearer_get_status (bearer) == MM_BEARER_STATUS_CONNECTING)
        candidate->connecting = TRUE;
    else if (mm_base_bearer_get_status (bearer) == MM_BEARER_STATUS_CONNECTED)
        candidate->elsewhere = TRUE;
}

/* TRUE: decided (one of ours, or the IMS link, now set up) */
static gboolean
ims_candidate_decided (ImsCandidate *candidate)
{
    g_autoptr(MMBearerList) bearers = NULL;

    candidate->connecting = candidate->elsewhere = FALSE;
    g_object_get (candidate->self, MM_IFACE_MODEM_BEARER_LIST, &bearers, NULL);
    if (bearers)
        mm_bearer_list_foreach (bearers, ours, candidate);
    if (!candidate->type) {
        mm_obj_msg (candidate->self, "interface %u: one of ours", candidate->interface);
        return TRUE;
    }
    if ((candidate->connecting ||
         !(candidate->elsewhere || !flip_setting ("mobile_data", TRUE) || flip_setting ("flight_mode", FALSE))) &&
        candidate->left-- > 0)
        return FALSE;
    mm_obj_msg (candidate->self, "interface %u: the IMS link (%u s left)", candidate->interface, candidate->left);
    ims_link (candidate->self, "up", candidate->interface, candidate->type, candidate->rest);
    return TRUE;
}

static gboolean
ims_candidate_check (ImsCandidate *candidate)
{
    return ims_candidate_decided (candidate) ? G_SOURCE_REMOVE : G_SOURCE_CONTINUE;
}

/* An interface is decided only once the modem has its "up" answer, which the old fixed wait always let it have first */
static void
ims_candidate_acked (MMBaseModem *self, GAsyncResult *res, ImsCandidate *candidate)
{
    acknowledged (self, res, NULL);
    if (ims_candidate_decided (candidate))
        ims_candidate_free (candidate);
    else
        g_timeout_add_seconds_full (G_PRIORITY_DEFAULT, 1, (GSourceFunc) ims_candidate_check, candidate,
                                    (GDestroyNotify) ims_candidate_free);
}

static void
interface_changed (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    g_autofree gchar *state = g_match_info_fetch (match, 2);
    g_autofree gchar *rest = g_match_info_fetch (match, 4);
    g_autofree gchar *command = NULL;
    guint             interface, type;

    if (!mm_get_uint_from_match_info (match, 1, &interface) || !mm_get_uint_from_match_info (match, 3, &type))
        return;
    if (g_str_equal (state, "down"))
        ims_link (self, "down", interface, type, "");
    /* "down" is taken with address type 0 only, which is what its report carries */
    command = g_strdup_printf ("+EIF=%u, \"ifst\", \"%s\", %u", interface, state, type);
    if (g_str_equal (state, "up") && (type == 2 || type == 3)) {
        ImsCandidate *candidate = g_new0 (ImsCandidate, 1);

        candidate->self = g_object_ref (self);
        candidate->interface = interface;
        candidate->type = type;
        candidate->rest = g_steal_pointer (&rest);
        candidate->left = IMS_LINK_WAIT_S;
        mm_base_modem_at_command (MM_BASE_MODEM (self), command, 10, FALSE, (GAsyncReadyCallback) ims_candidate_acked,
                                  candidate);
    } else
        mm_base_modem_at_command (MM_BASE_MODEM (self), command, 10, FALSE, (GAsyncReadyCallback) acknowledged, NULL);

    if (g_str_equal (state, "down")) {
        g_autoptr(MMBearerList) bearers = NULL;

        g_object_get (self, MM_IFACE_MODEM_BEARER_LIST, &bearers, NULL);
        if (bearers)
            mm_bearer_list_foreach (bearers, interface_down, GUINT_TO_POINTER (interface));
    }
}

/* The end of a PDN's move between Wi-Fi and the mobile network is answered, whatever its outcome, as stock's network agent
 * does (NetAgentService::handlePdnHandoverControl, confirmPdnHandoverControl); its begin is not. Unanswered, the modem's
 * later moves failed at once and IMS stopped asking for its connection (seen on the phone, 2026-12-23). */
static void
pdn_moved (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    g_autofree gchar *command = NULL;
    guint             id, cid, state, success, from, to;

    if (!mm_get_uint_from_match_info (match, 1, &id) || !mm_get_uint_from_match_info (match, 2, &cid) ||
        !mm_get_uint_from_match_info (match, 3, &state) || !mm_get_uint_from_match_info (match, 4, &success) ||
        !mm_get_uint_from_match_info (match, 5, &from) || !mm_get_uint_from_match_info (match, 6, &to))
        return;
    mm_obj_msg (self, "PDN %u move %s, %s to %s: %s", cid, state ? "ended" : "begun", from == 2 ? "Wi-Fi" : "mobile",
                to == 2 ? "Wi-Fi" : "mobile", success ? "succeeded" : "failed");
    if (state != 1)
        return;
    command = g_strdup_printf ("+EIF=%u, \"ho\", 1", id);
    mm_base_modem_at_command (MM_BASE_MODEM (self), command, 10, FALSE, (GAsyncReadyCallback) acknowledged, NULL);
}

/*****************************************************************************/
/* IMS: the stock programs (volte_*) do the registration; the modem asks the phone to agree to each IMS bearer */

static void
ims_confirmed (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;

    if (!mm_base_modem_at_command_finish (self, res, &error))
        mm_obj_warn (self, "IMS bearer not confirmed: %s", error->message);
}

static void
ims_bearer_wanted (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    g_autofree gchar *command = NULL;
    guint             id;

    if (!mm_get_uint_from_match_info (match, 1, &id))
        return;
    mm_obj_msg (self, "IMS bearer %u wanted: confirmed", id);
    command = g_strdup_printf ("+EIMSPDN=\"confirm\",%u,0", id);
    mm_base_modem_at_command (MM_BASE_MODEM (self), command, 10, FALSE, (GAsyncReadyCallback) ims_confirmed, NULL);
}

/* The country for Wi-Fi calling's location: the serving network's MCC, else the SIM's (stock: the located PLMN's
 * country, else the SIM's) */
static guint
location_mcc (MMBroadbandModemVortex *self)
{
    g_autoptr(GObject)          gpp = NULL;
    g_autoptr(MMBaseSim)        sim = NULL;
    const gchar                *code = NULL;

    g_object_get (self, MM_IFACE_MODEM_3GPP_DBUS_SKELETON, &gpp, MM_IFACE_MODEM_SIM, &sim, NULL);
    if (gpp)
        code = mm_gdbus_modem3gpp_get_operator_code (MM_GDBUS_MODEM3GPP (gpp));
    if ((!code || strlen (code) < 3) && sim)
        code = mm_gdbus_sim_get_operator_identifier (MM_GDBUS_SIM (sim));
    return code && strlen (code) >= 3 ? (guint) g_ascii_strtoull (code, NULL, 10) / (strlen (code) == 6 ? 1000 : 100) : 0;
}

static void
location_given (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;

    if (!mm_base_modem_at_command_finish (self, res, &error))
        mm_obj_warn (self, "the location for Wi-Fi calling was refused: %s", error->message);
}

/* +EIMSGEO: the modem asks where the phone is before it uses Wi-Fi for IMS (stock WfcLocationHandler) */
static void
location_requested (MMBroadbandModemVortex *self, const gchar *line)
{
    g_autofree gchar *mac = NULL, *command = NULL;
    const gchar      *colon = strchr (line, ':');

    g_file_get_contents ("/sys/class/net/wlan0/address", &mac, NULL, NULL);
    command = colon ? vortex_geo_answer (colon + 1, location_mcc (self), mac ? g_strstrip (mac) : NULL) : NULL;
    if (!command) {
        mm_obj_warn (self, "a location request that cannot be read");
        return;
    }
    mm_obj_msg (self, "location for Wi-Fi calling given (country only)");
    mm_base_modem_at_command (MM_BASE_MODEM (self), command, 10, FALSE, (GAsyncReadyCallback) location_given, NULL);
}

static void
ims_report (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    g_autofree gchar *name = g_match_info_fetch (match, 1);
    g_autofree gchar *word = g_match_info_fetch (match, 2);
    g_autofree gchar *number = g_match_info_fetch (match, 3);

    g_autofree gchar *line = g_match_info_fetch (match, 0);
    guint             registered, ext;

    mm_obj_msg (self, "IMS report %s %s %s", name, word, number);
    if (g_str_equal (name, "EIMSGEO") && line && strchr (line, ':'))   /* a request; "=" would be a command's echo */
        location_requested (self, line);
    /* MTK's registration report: +CIREGU: <registered>,<extended information> */
    if (g_str_equal (name, "CIREGU") && line) {
        gint fields = sscanf (strpbrk (line, ":=") + 1, "%u ,%u", &registered, &ext);   /* the regex has one */

        if (fields >= 1)
            vortex_ims_registration (registered, fields == 2 ? (gint) ext : -1);
    }
}

/*****************************************************************************/
/* Texts */

/* Acknowledged by the phone (phase 2+), texts and reports handed over as they come: stock's settings */
#define TEXTS_ON "+CSMS=1;+CNMI=1,2,2,1,1"

static void read_storage (MMBroadbandModemVortex *self);

static void
texts_on_again (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;

    if (!mm_base_modem_at_command_finish (self, res, &error))
        mm_obj_warn (self, "texts not switched on again: %s", error->message);
}

static void
text_acknowledged (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;

    if (mm_base_modem_at_command_finish (self, res, &error))
        return;
    /* the network sends it again, and the message store knows it; but 27.005 has the modem stop handing texts over */
    mm_obj_warn (self, "text not acknowledged: %s", error->message);
    mm_base_modem_at_command (self, TEXTS_ON, 10, FALSE, (GAsyncReadyCallback) texts_on_again, NULL);
}

static void
text_received (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    g_autofree gchar *pdu = g_match_info_fetch (match, 1);
    gboolean          saved = vortex_spool_save (pdu);

    if (!saved)
        mm_obj_warn (self, "text not saved; the network is told to send it again");
    /* stock's: taken, or "memory capacity exceeded" */
    mm_base_modem_at_command (MM_BASE_MODEM (self), saved ? "+CNMA=1, 2, \"0000\"" : "+CNMA=2, 3, \"00D300\"", 10, FALSE,
                              (GAsyncReadyCallback) text_acknowledged, NULL);
    if (saved)
        vortex_spool_announce ();
}

/* Texts that came before the phone could take them, and those meant for the SIM: the unread ones of both storages */
static const gchar *const storages[] = { "SM", "ME" };

static void
text_deleted (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;

    if (!mm_base_modem_at_command_finish (self, res, &error))
        mm_obj_warn (self, "text not deleted from the modem: %s", error->message);
}

static void
storage_read (MMBaseModem *modem, GAsyncResult *res, gpointer unused)
{
    MMBroadbandModemVortex *self = MM_BROADBAND_MODEM_VORTEX (modem);
    g_autoptr(GError)       error = NULL;
    const gchar            *reply = mm_base_modem_at_command_finish (modem, res, &error);
    guint                   i, saved = 0;

    if (!reply)
        mm_obj_warn (self, "texts in %s not read: %s", storages[self->storage - 1], error->message);
    else {
        g_autoptr(GPtrArray) texts = vortex_parse_stored (reply);

        for (i = 0; i < texts->len; i++) {
            VortexStored     *stored = g_ptr_array_index (texts, i);
            g_autofree gchar *command = NULL;

            if (!vortex_spool_save (stored->pdu)) {
                mm_obj_warn (self, "a text in %s was not saved; it stays there", storages[self->storage - 1]);
                continue;
            }
            saved++;
            if (vortex_pdu_for_sim (stored->pdu))
                continue;
            command = g_strdup_printf ("+CMGD=%u", stored->index);
            mm_base_modem_at_command (modem, command, 10, FALSE, (GAsyncReadyCallback) text_deleted, NULL);
        }
    }
    if (saved)
        vortex_spool_announce ();
    if (++self->storage > G_N_ELEMENTS (storages)) {
        self->storage = self->read_again ? 1 : 0;
        self->read_again = FALSE;
    }
    if (self->storage)
        read_storage (self);
}

static void
read_storage (MMBroadbandModemVortex *self)
{
    g_autofree gchar *command = g_strdup_printf ("+CPMS=\"%s\";+CMGL=0", storages[self->storage - 1]);

    mm_base_modem_at_command (MM_BASE_MODEM (self), command, 30, FALSE, (GAsyncReadyCallback) storage_read, NULL);
}

static void
read_texts (MMBroadbandModemVortex *self)
{
    if (self->storage) {
        self->read_again = TRUE;
        return;
    }
    self->storage = 1;
    read_storage (self);
}

static void
text_stored (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    read_texts (self);
}

static void
texts_on_ready (MMBaseModem *self, GAsyncResult *res, GTask *task)
{
    GError *error = NULL;

    if (!mm_base_modem_at_command_finish (self, res, &error))
        g_task_return_error (task, error);
    else {
        read_texts (MM_BROADBAND_MODEM_VORTEX (self));
        vortex_spool_announce (); /* what an earlier run left; the store also resumes picture messages */
        g_task_return_boolean (task, TRUE);
    }
    g_object_unref (task);
}

static void
texts_on (MMIfaceModemMessaging *self, GAsyncReadyCallback callback, gpointer user_data)
{
    mm_base_modem_at_command (MM_BASE_MODEM (self), TEXTS_ON, 10, FALSE, (GAsyncReadyCallback) texts_on_ready,
                              g_task_new (self, NULL, callback, user_data));
}

static gboolean
texts_on_finish (MMIfaceModemMessaging *self, GAsyncResult *res, GError **error)
{
    return g_task_propagate_boolean (G_TASK (res), error);
}

static void
iface_modem_messaging_init (MMIfaceModemMessagingInterface *iface)
{
    /* the reports have their handlers from setup_ports on */
    iface->set_default_storage = NULL;
    iface->set_default_storage_finish = NULL;
    iface->load_initial_sms_parts = NULL;
    iface->load_initial_sms_parts_finish = NULL;
    iface->setup_unsolicited_events = NULL;
    iface->setup_unsolicited_events_finish = NULL;
    iface->cleanup_unsolicited_events = NULL;
    iface->cleanup_unsolicited_events_finish = NULL;
    iface->enable_unsolicited_events = texts_on;
    iface->enable_unsolicited_events_finish = texts_on_finish;
}

/*****************************************************************************/
/* Calls: the modem's call progress (+ECPI). Its call list (+CLCC) fails during a VoLTE call, so it is not polled. */

#define CALLS_ON "+ECPI=4294967295"

static void
call_progress (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    g_autofree gchar *number = g_match_info_fetch (match, 5);
    g_autofree gchar *identity = g_match_info_fetch (match, 6);
    g_autofree gchar *name = vortex_pau_name (identity);
    MMCallInfo        info = { 0 };
    guint             message, inband, direction;

    if (!mm_get_uint_from_match_info (match, 1, &info.index) || !mm_get_uint_from_match_info (match, 2, &message) ||
        !mm_get_uint_from_match_info (match, 3, &inband) || !mm_get_uint_from_match_info (match, 4, &direction))
        return;
    /* the interface's call list first: it is what the phone shows and what routes the call's audio */
    vortex_calls_progress (info.index, message, inband, direction, number, name);
    info.direction = direction ? MM_CALL_DIRECTION_INCOMING : MM_CALL_DIRECTION_OUTGOING;
    switch (message) {
    case 0:   info.state = MM_CALL_STATE_RINGING_IN; break;   /* an incoming call */
    case 130: info.state = MM_CALL_STATE_DIALING; break;      /* the outgoing call has its number */
    case 2:   info.state = MM_CALL_STATE_RINGING_OUT; break;  /* the other end rings */
    case 132:                                                 /* answered, or taken back from hold */
    case 6:   info.state = MM_CALL_STATE_ACTIVE; break;       /* connected */
    case 131: info.state = MM_CALL_STATE_HELD; break;
    case 133: info.state = MM_CALL_STATE_TERMINATED; break;   /* ended */
    default:
        mm_obj_dbg (self, "call %u: progress %u", info.index, message);
        return;
    }
    if (message == 0)       /* whether the network names the caller (CNAP); never the name itself */
        mm_obj_msg (self, "call %u: the network %s the caller", info.index, name && *name ? "names" : "does not name");
    mm_obj_msg (self, "call %u: progress %u", info.index, message);
    info.number = number && *number ? number : NULL;
    mm_iface_modem_voice_report_call (MM_IFACE_MODEM_VOICE (self), &info);
}

static void
incoming_approved (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;

    if (!mm_base_modem_at_command_finish (self, res, &error))
        mm_obj_warn (self, "the incoming call was not approved: %s", error->message);
}

/* An incoming call, before it rings: allowed, as stock's framework does for every call it does not block (the
 * interface's own blocking, Route to voicemail, ends it once it rings). The number is not logged. */
static void
incoming_call (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    guint             call, sequence;
    g_autofree gchar *command = NULL;

    if (!mm_get_uint_from_match_info (match, 1, &call) || !mm_get_uint_from_match_info (match, 3, &sequence))
        return;
    mm_obj_msg (self, "call %u: incoming, allowed", call);
    command = g_strdup_printf ("+EAIC=0,%u,%u", call, sequence);
    mm_base_modem_at_command (MM_BASE_MODEM (self), command, 10, FALSE, (GAsyncReadyCallback) incoming_approved, NULL);
}

/* IMS moved between the mobile network and Wi-Fi (stock: the IMS PDN's handover ends the move) */
static void
handover (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    guint pdn;
    gint  stage, ran, wifi;

    if (!mm_get_uint_from_match_info (match, 1, &pdn) || !mm_get_int_from_match_info (match, 2, &stage) ||
        !mm_get_int_from_match_info (match, 3, &ran))
        return;
    wifi = vortex_handover_wifi (pdn, stage, ran);
    mm_obj_msg (self, "handover of PDN %u: stage %d, RAN %d", pdn, stage, ran);
    if (pdn == 0)
        vortex_ims_handover (stage == 0);
    if (wifi >= 0)
        vortex_ims_over_wifi (wifi);
}

/* +EWFC: IMS's connection over Wi-Fi or not, also where no handover is reported (IMS's start on Wi-Fi in airplane mode) */
static void
wifi_calling_state (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    guint wifi;

    if (!mm_get_uint_from_match_info (match, 1, &wifi))
        return;
    mm_obj_msg (self, "IMS connection %s Wi-Fi", wifi ? "over" : "not over");
    vortex_ims_over_wifi (wifi != 0);
}

static void
wifi_calling_error (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    guint cause = 0, sub = 0;

    mm_get_uint_from_match_info (match, 1, &cause);
    mm_get_uint_from_match_info (match, 2, &sub);
    mm_obj_msg (self, "Wi-Fi calling error %u (%u)", cause, sub);
    if (cause)
        vortex_wifi_calling_failed ();
}

static void
rssi_told (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;

    if (!mm_base_modem_at_command_finish (self, res, &error)) {
        mm_obj_warn (self, "Wi-Fi's signal not taken: %s", error->message);
        MM_BROADBAND_MODEM_VORTEX (self)->rssi_band = -1;     /* told again at the next look */
    }
}

/* Wi-Fi's signal (wlan0's level in /proc/net/wireless), told to the modem when it crosses one of the thresholds it
 * asked for, as stock's offload service does (AT+EWIFISIGLVL=<interface>,<dBm>,<SNR>, stock's SNR 60). Not
 * associated: nothing to tell; the Wi-Fi script tells the next association's signal. */
static gboolean
rssi_look (MMBroadbandModemVortex *self)
{
    g_autofree gchar *text = NULL, *command = NULL;
    const gchar      *line;
    gfloat            level;
    guint             band;

    if (!g_file_get_contents ("/proc/net/wireless", &text, NULL, NULL) || !(line = strstr (text, "wlan0:")) ||
        sscanf (line, "wlan0: %*x %*f %f", &level) != 1 || level >= 0 || level < -127) {
        self->rssi_band = -1;
        return G_SOURCE_CONTINUE;
    }
    band = vortex_rssi_band ((gint) level, self->rssi_thr, self->rssi_count);
    if ((gint) band == self->rssi_band)
        return G_SOURCE_CONTINUE;
    self->rssi_band = (gint) band;
    mm_obj_msg (self, "Wi-Fi's signal told: above %u of %u thresholds", band, self->rssi_count);
    command = g_strdup_printf ("+EWIFISIGLVL=\"wlan0\",%d,\"60\"", (gint) level);
    mm_base_modem_at_command (MM_BASE_MODEM (self), command, 10, FALSE, (GAsyncReadyCallback) rssi_told, NULL);
    return G_SOURCE_CONTINUE;
}

/*****************************************************************************/
/* Network service codes (USSD): the interface's (vortex-service.c, AT+FLIPUSSD), so not ModemManager's own, whose +CUSD
 * handler would take the circuit-switched answers first */

static void
ussd_answer (MMBroadbandModemVortex *self, gint type, const gchar *text, gboolean ims)
{
    g_autofree gchar *shown = vortex_ussd_text (text ? text : "", !ims);

    /* never the text: a balance, an account */
    mm_obj_msg (self, "USSD answer over %s: type %d, %zu bytes%s", ims ? "IMS" : "the mobile network", type,
                shown ? strlen (shown) : 0, shown || !text || !*text ? "" : " that cannot be shown");
    vortex_ussd_received (type, shown, ims);
}

static void
ussi_report (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    g_autofree gchar *text = g_match_info_fetch (match, 3);
    guint             m, n, error;

    if (!mm_get_uint_from_match_info (match, 1, &m) || !mm_get_uint_from_match_info (match, 2, &n) ||
        !mm_get_uint_from_match_info (match, 4, &error))
        return;
    ussd_answer (self, vortex_ussi_type (m, n, error), text, TRUE);
}

static void
cusd_report (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    g_autofree gchar *text = g_match_info_fetch (match, 2);
    guint             type;

    if (!mm_get_uint_from_match_info (match, 1, &type) || type > 5)
        return;
    ussd_answer (self, (gint) type, text, FALSE);
}

static void
ussi_on (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;

    if (!mm_base_modem_at_command_full_finish (self, res, &error))  /* each code asks again before it goes */
        mm_obj_warn (self, "USSD reports over IMS not switched on: %s", error->message);
}

static void
ussd_not_here (MMIfaceModem3gppUssd *self, GAsyncReadyCallback callback, gpointer user_data)
{
    g_task_report_new_error (self, callback, user_data, ussd_not_here, MM_CORE_ERROR, MM_CORE_ERROR_UNSUPPORTED,
                             "USSD is the phone interface's (AT+FLIPUSSD)");
}

static gboolean
ussd_not_here_finish (MMIfaceModem3gppUssd *self, GAsyncResult *res, GError **error)
{
    return g_task_propagate_boolean (G_TASK (res), error);
}

static void
iface_modem_3gpp_ussd_init (MMIfaceModem3gppUssdInterface *iface)
{
    iface->check_support = ussd_not_here;
    iface->check_support_finish = ussd_not_here_finish;
}

/* +EWIFIRSSITHRCFG: the thresholds the modem wants to hear about, or none (stock RssiMonitoringProcessor: a signal
 * strength request each, answered as Wi-Fi crosses it). The signal is looked at every RSSI_LOOK_S while they last. */
static void
rssi_thresholds (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    g_autofree gchar *fields = g_match_info_fetch (match, 1);
    gint              count = vortex_rssi_thresholds (fields, self->rssi_thr, RSSI_THRESHOLDS);

    g_clear_handle_id (&self->rssi_watch, g_source_remove);
    self->rssi_count = count > 0 ? (guint) count : 0;
    self->rssi_band = -1;
    if (count < 0)
        mm_obj_warn (self, "Wi-Fi signal thresholds that cannot be read");
    if (count <= 0)
        return;
    mm_obj_msg (self, "Wi-Fi's signal watched: %d thresholds", count);
    rssi_look (self);                                    /* stock tells the signal at once */
    self->rssi_watch = g_timeout_add_seconds (RSSI_LOOK_S, (GSourceFunc) rssi_look, self);
}

/* Logged only for now: nothing switches the speech path on yet */
static void
speech_request (MMPortSerialAt *port, GMatchInfo *match, MMBroadbandModemVortex *self)
{
    guint on = 0, network = 0;

    mm_get_uint_from_match_info (match, 1, &on);
    mm_get_uint_from_match_info (match, 2, &network);
    mm_obj_msg (self, "the modem asks for the speech path %s (network %u)", on ? "on" : "off", network);
}

static gboolean volte_on (void);

/* IMS registration as it is now (+CIREG: <n>,<registered>[,<extended information>]); later changes come as +CIREGU */
static void
ims_registration_told (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;
    const gchar      *answer = mm_base_modem_at_command_finish (self, res, &error);
    const gchar      *at = answer ? strstr (answer, "+CIREG:") : NULL;
    guint             n, registered, ext;
    gint              fields = at ? sscanf (at, "+CIREG: %u ,%u ,%u", &n, &registered, &ext) : 0;

    if (fields < 2) {
        mm_obj_warn (self, "IMS registration not known: %s", error ? error->message : "no answer");
        vortex_ims_registration (0, -1);
        return;
    }
    vortex_ims_registration (registered, fields == 3 ? (gint) ext : -1);
}

static void
calls_on_ready (MMBaseModem *self, GAsyncResult *res, GTask *task)
{
    GError *error = NULL;

    if (!mm_base_modem_at_command_finish (self, res, &error))
        g_task_return_error (task, error);
    else {
        vortex_calls_reset (); /* a list from an earlier run of the modem is over; its progress comes from here on */
        vortex_ims_expected (volte_on ());  /* the modem's start turned the radio on, IMS first (vortex-ccci-at.py) */
        mm_base_modem_at_command (self, "+CIREG?", 5, FALSE, (GAsyncReadyCallback) ims_registration_told, NULL);
        g_task_return_boolean (task, TRUE);
    }
    g_object_unref (task);
}

static void
calls_parent_ready (MMIfaceModemVoice *self, GAsyncResult *res, GTask *task)
{
    GError *error = NULL;

    if (!iface_modem_voice_parent->enable_unsolicited_events_finish (self, res, &error)) {
        g_task_return_error (task, error);
        g_object_unref (task);
        return;
    }
    mm_base_modem_at_command (MM_BASE_MODEM (self), CALLS_ON, 10, FALSE, (GAsyncReadyCallback) calls_on_ready, task);
}

static void
calls_on (MMIfaceModemVoice *self, GAsyncReadyCallback callback, gpointer user_data)
{
    iface_modem_voice_parent->enable_unsolicited_events (self, (GAsyncReadyCallback) calls_parent_ready,
                                                         g_task_new (self, NULL, callback, user_data));
}

static gboolean
calls_on_finish (MMIfaceModemVoice *self, GAsyncResult *res, GError **error)
{
    return g_task_propagate_boolean (G_TASK (res), error);
}

static void
iface_modem_voice_init (MMIfaceModemVoiceInterface *iface)
{
    iface_modem_voice_parent = g_type_interface_peek_parent (iface);
    iface->enable_unsolicited_events = calls_on;
    iface->enable_unsolicited_events_finish = calls_on_finish;
}

/*****************************************************************************/
/* Commands of the phone's programs */

static void
command_done (MMBaseModem *self, GAsyncResult *res, VortexRequest *request)
{
    g_autoptr(GError)  error = NULL;
    g_autofree gchar  *final = NULL;
    const gchar       *reply = mm_base_modem_at_command_full_finish (self, res, &error);

    if (!error)
        final = g_strdup ("OK");
    else if (error->domain == MM_MESSAGE_ERROR)
        final = g_strdup_printf ("+CMS ERROR: %d", error->code);
    else if (error->domain == MM_MOBILE_EQUIPMENT_ERROR)
        /* a bare ERROR has this code too, and is less certain */
        final = error->code == MM_MOBILE_EQUIPMENT_ERROR_UNKNOWN ? g_strdup ("ERROR") : g_strdup_printf ("+CME ERROR: %d", error->code);
    else if (g_error_matches (error, MM_SERIAL_ERROR, MM_SERIAL_ERROR_RESPONSE_TIMEOUT))
        final = g_strdup ("TIMEOUT");
    else if (error->domain == MM_CONNECTION_ERROR)
        final = g_strdup ("NO CARRIER");
    else
        final = g_strdup_printf ("ERROR %s", error->message);
    vortex_request_answer (request, reply, final);
}

/* Keypad tones in a call: the phone's protocol (vortex_dtmf_command) played with stock's AT+EVTS=0,"<digit>" (start)
 * and AT+EVTS=1 (stop). One tone at a time; a tone the phone never stops is stopped after 5 s, as flip-rild does. */
#define TONE_LIMIT_S 5

typedef struct {
    MMBroadbandModemVortex *self;
    VortexRequest          *request;
    guint                   handle;   /* given on success of a start; 0 for a stop */
} ToneJob;

static void
tone_stopped_alone (MMBaseModem *self, GAsyncResult *res, gpointer unused)
{
    g_autoptr(GError) error = NULL;

    if (!mm_base_modem_at_command_finish (self, res, &error))
        mm_obj_warn (self, "keypad tone not stopped: %s", error->message);
}

static gboolean
tone_limit (MMBroadbandModemVortex *self)
{
    self->tone_limit = 0;
    if (self->tone) {
        mm_obj_warn (self, "keypad tone %u never stopped by the phone: stopped", self->tone);
        self->tone = 0;
        mm_base_modem_at_command (MM_BASE_MODEM (self), "+EVTS=1", 5, FALSE, (GAsyncReadyCallback) tone_stopped_alone, NULL);
    }
    return G_SOURCE_REMOVE;
}

static void
tone_done (MMBaseModem *modem, GAsyncResult *res, ToneJob *job)
{
    MMBroadbandModemVortex *self = job->self;
    g_autoptr(GError)       error = NULL;
    g_autofree gchar       *answer = NULL;

    mm_base_modem_at_command_finish (modem, res, &error);
    if (job->handle) {                       /* a start */
        if (!error) {
            self->tone = job->handle;
            self->tone_limit = g_timeout_add_seconds (TONE_LIMIT_S, (GSourceFunc) tone_limit, self);
            answer = g_strdup_printf ("+FLIPDTMF: %u", job->handle);
        }
    }
    if (error)
        mm_obj_warn (self, "keypad tone %s refused: %s", job->handle ? "start" : "stop", error->message);
    vortex_request_answer (job->request, answer, error ? "ERROR" : "OK");
    g_object_unref (self);
    g_free (job);
}

/* TRUE when the command was one of the keypad tone requests, answered here */
static gboolean
tone_command (MMBroadbandModemVortex *self, const gchar *command, VortexRequest *request)
{
    guint             number = 0;
    gchar             digit = 0;
    g_autofree gchar *at = NULL;
    ToneJob          *job;

    switch (vortex_dtmf_command (command, &number, &digit)) {
    case VORTEX_DTMF_NONE:
        return FALSE;
    case VORTEX_DTMF_QUERY:
        vortex_request_answer (request, "+FLIPDTMF: 1", "OK");
        return TRUE;
    case VORTEX_DTMF_INVALID:
        vortex_request_answer (request, NULL, "ERROR");
        return TRUE;
    case VORTEX_DTMF_START:
        if (self->tone) {                    /* the phone sends one at a time: a second is a fault, not queued */
            vortex_request_answer (request, NULL, "ERROR");
            return TRUE;
        }
        at = g_strdup_printf ("+EVTS=0,\"%c\"", digit);
        job = g_new0 (ToneJob, 1);
        if (++self->tone_last == 0 || self->tone_last > G_MAXINT)
            self->tone_last = 1;
        job->handle = self->tone_last;
        break;
    case VORTEX_DTMF_STOP:
        if (!self->tone || number != self->tone) {
            vortex_request_answer (request, NULL, "ERROR");
            return TRUE;
        }
        self->tone = 0;
        g_clear_handle_id (&self->tone_limit, g_source_remove);
        at = g_strdup ("+EVTS=1");
        job = g_new0 (ToneJob, 1);
        break;
    default:
        g_assert_not_reached ();
    }
    job->self = g_object_ref (self);
    job->request = request;
    mm_base_modem_at_command (MM_BASE_MODEM (self), at, 5, FALSE, (GAsyncReadyCallback) tone_done, job);
    return TRUE;
}

static void
command_run (gpointer user_data, const gchar *command, guint timeout_s, VortexRequest *request)
{
    MMBaseModem    *self = MM_BASE_MODEM (user_data);
    MMPortSerialAt *port = mm_base_modem_peek_port_primary (self);

    if (tone_command (MM_BROADBAND_MODEM_VORTEX (self), command, request))
        return;

    /* not mm_base_modem_at_command: it wants the port open, which it is not while the modem is disabled or has no SIM */
    if (!port)
        vortex_request_answer (request, NULL, "ERROR modem not available");
    else
        mm_base_modem_at_command_full (self, MM_IFACE_PORT_AT (port), command, timeout_s, FALSE, FALSE, NULL,
                                       (GAsyncReadyCallback) command_done, request);
}

/*****************************************************************************/

/* Roaming as MM's registration says it (CS or PS, the more recent), published for HD Calling's Roaming Preference */
static void
registration_changed (MMBroadbandModem *self, GParamSpec *spec, gpointer unused)
{
    MMModem3gppRegistrationState state = MM_MODEM_3GPP_REGISTRATION_STATE_UNKNOWN;

    g_object_get (self, MM_IFACE_MODEM_3GPP_REGISTRATION_STATE, &state, NULL);
    vortex_roaming (state == MM_MODEM_3GPP_REGISTRATION_STATE_ROAMING ||
                    state == MM_MODEM_3GPP_REGISTRATION_STATE_ROAMING_SMS_ONLY ||
                    state == MM_MODEM_3GPP_REGISTRATION_STATE_ROAMING_CSFB_NOT_PREFERRED);
}

static void
setup_ports (MMBroadbandModem *self)
{
    MMBroadbandModemVortex *vortex = MM_BROADBAND_MODEM_VORTEX (self);
    MMPortSerialAt         *port;
    g_autoptr(GRegex)       eif = NULL;
    g_autoptr(GRegex)       noise = NULL;
    g_autoptr(GRegex)       text = NULL;
    g_autoptr(GRegex)       stored = NULL;
    g_autoptr(GRegex)       ims = NULL;
    g_autoptr(GRegex)       bearer = NULL;
    g_autoptr(GRegex)       progress = NULL;
    g_autoptr(GRegex)       speech = NULL;
    g_autoptr(GRegex)       incoming = NULL;
    g_autoptr(GRegex)       moved = NULL;
    g_autoptr(GRegex)       wifi_error = NULL;
    g_autoptr(GRegex)       wifi_state = NULL;
    g_autoptr(GRegex)       pdn_move = NULL;
    g_autoptr(GRegex)       rssi = NULL;
    g_autoptr(GRegex)       ussi = NULL;
    g_autoptr(GRegex)       cusd = NULL;
    g_autoptr(GError)       error = NULL;

    MM_BROADBAND_MODEM_CLASS (mm_broadband_modem_vortex_parent_class)->setup_ports (self);
    registration_changed (self, NULL, NULL);
    /* where IMS's connection is, as this run of the modem last told it; not reset at each enable: IMS can stay on
     * Wi-Fi when airplane mode ends (seen on the phone, 2026-12-23) */
    vortex_ims_over_wifi_known ();
    vortex_ims_known ();
    g_signal_connect (self, "notify::" MM_IFACE_MODEM_3GPP_REGISTRATION_STATE, G_CALLBACK (registration_changed), NULL);

    port = mm_base_modem_peek_port_primary (MM_BASE_MODEM (self));
    if (!port)
        return;
    eif = g_regex_new (VORTEX_EIF_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    noise = g_regex_new (VORTEX_NOISE_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    text = g_regex_new (VORTEX_SMS_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    stored = mm_3gpp_cmti_regex_get ();
    ims = g_regex_new (VORTEX_IMS_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    bearer = g_regex_new (VORTEX_EIMSPDN_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    progress = g_regex_new (VORTEX_ECPI_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    speech = g_regex_new (VORTEX_ESPEECH_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    incoming = g_regex_new (VORTEX_EAIC_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    moved = g_regex_new (VORTEX_EPDNHANDOVER_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    wifi_error = g_regex_new (VORTEX_EWOPDNERR_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    wifi_state = g_regex_new (VORTEX_EWFC_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    pdn_move = g_regex_new (VORTEX_EIFHO_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    rssi = g_regex_new (VORTEX_EWIFIRSSITHRCFG_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    ussi = g_regex_new (VORTEX_EIUSD_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    cusd = g_regex_new (VORTEX_CUSD_REGEX, G_REGEX_RAW | G_REGEX_OPTIMIZE, 0, NULL);
    g_assert (eif && noise && text && stored && ims && bearer && progress && speech && incoming && moved && wifi_error &&
              wifi_state && pdn_move && rssi && ussi && cusd);
    mm_port_serial_at_add_unsolicited_msg_handler (port, eif, (MMPortSerialAtUnsolicitedMsgFn) interface_changed, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, noise, NULL, NULL, NULL);
    /* before the noise, which takes every other +EIF report: the last added is looked at first */
    mm_port_serial_at_add_unsolicited_msg_handler (port, pdn_move, (MMPortSerialAtUnsolicitedMsgFn) pdn_moved, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, text, (MMPortSerialAtUnsolicitedMsgFn) text_received, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, stored, (MMPortSerialAtUnsolicitedMsgFn) text_stored, self, NULL);
    /* the notification before the general IMS reports: the last added is looked at first */
    mm_port_serial_at_add_unsolicited_msg_handler (port, ims, (MMPortSerialAtUnsolicitedMsgFn) ims_report, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, bearer, (MMPortSerialAtUnsolicitedMsgFn) ims_bearer_wanted, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, progress, (MMPortSerialAtUnsolicitedMsgFn) call_progress, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, speech, (MMPortSerialAtUnsolicitedMsgFn) speech_request, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, incoming, (MMPortSerialAtUnsolicitedMsgFn) incoming_call, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, moved, (MMPortSerialAtUnsolicitedMsgFn) handover, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, wifi_error, (MMPortSerialAtUnsolicitedMsgFn) wifi_calling_error, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, wifi_state, (MMPortSerialAtUnsolicitedMsgFn) wifi_calling_state, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, rssi, (MMPortSerialAtUnsolicitedMsgFn) rssi_thresholds, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, ussi, (MMPortSerialAtUnsolicitedMsgFn) ussi_report, self, NULL);
    mm_port_serial_at_add_unsolicited_msg_handler (port, cusd, (MMPortSerialAtUnsolicitedMsgFn) cusd_report, self, NULL);

    /* MM closes the AT port while the modem is disabled, as in airplane mode, and opens it only to write: the modem's
     * IMS and Wi-Fi calling reports, and the tunnel's own requests, then waited in the kernel until MM next wrote
     * (minutes, seen on the phone 2026-12-23). One more opening keeps it read. */
    if (!vortex->held) {
        g_autoptr(GError) open_error = NULL;

        if (mm_port_serial_open (MM_PORT_SERIAL (port), &open_error))
            vortex->held = MM_PORT_SERIAL (g_object_ref (port));
        else
            mm_obj_warn (self, "AT port not held open: %s", open_error->message);
    }

    if (vortex->held) {
        /* a USSD message the network starts by itself comes too, not only answers to the phone's codes */
        mm_base_modem_at_command_full (MM_BASE_MODEM (self), MM_IFACE_PORT_AT (port), VORTEX_USSI_ON, 5, FALSE, FALSE,
                                       NULL, (GAsyncReadyCallback) ussi_on, NULL);
        /* IMS's registration now, not only at the next enable: after ModemManager starts again in airplane mode, Wi-Fi
         * calling's registration was not known here (USSD then took the wrong way) */
        mm_base_modem_at_command_full (MM_BASE_MODEM (self), MM_IFACE_PORT_AT (port), "+CIREG?", 5, FALSE, FALSE,
                                       NULL, (GAsyncReadyCallback) ims_registration_told, NULL);
    }

    if (!vortex->commands)
        vortex->commands = vortex_service_start (COMMAND_SOCKET, command_run, self, &error);
    if (!vortex->commands)
        mm_obj_warn (self, "no commands from the phone's programs: %s", error->message);
}

static void
dispose (GObject *object)
{
    MMBroadbandModemVortex *self = MM_BROADBAND_MODEM_VORTEX (object);

    if (self->commands)
        vortex_service_stop (g_steal_pointer (&self->commands), COMMAND_SOCKET);
    g_clear_handle_id (&self->tone_limit, g_source_remove);
    g_clear_handle_id (&self->rssi_watch, g_source_remove);
    if (self->held) {
        mm_port_serial_close (self->held);    /* nothing when MM has already forced it closed */
        g_clear_object (&self->held);
    }
    G_OBJECT_CLASS (mm_broadband_modem_vortex_parent_class)->dispose (object);
}

static void
create_bearer (MMIfaceModem *self, MMBearerProperties *properties, GAsyncReadyCallback callback, gpointer user_data)
{
    GTask        *task = g_task_new (self, NULL, callback, user_data);
    MMBaseBearer *bearer;

    bearer = g_object_new (MM_TYPE_BEARER_VORTEX,
                           MM_BASE_BEARER_MODEM,  self,
                           MM_BASE_BEARER_CONFIG, properties,
                           NULL);
    mm_base_bearer_export (bearer);
    g_task_return_pointer (task, bearer, g_object_unref);
    g_object_unref (task);
}

static MMBaseBearer *
create_bearer_finish (MMIfaceModem *self, GAsyncResult *res, GError **error)
{
    return g_task_propagate_pointer (G_TASK (res), error);
}

static void
load_ip_families (MMIfaceModem *self, GAsyncReadyCallback callback, gpointer user_data)
{
    GTask *task = g_task_new (self, NULL, callback, user_data);

    g_task_return_int (task, MM_BEARER_IP_FAMILY_IPV4);
    g_object_unref (task);
}

static MMBearerIpFamily
load_ip_families_finish (MMIfaceModem *self, GAsyncResult *res, GError **error)
{
    return (MMBearerIpFamily) g_task_propagate_int (G_TASK (res), error);
}

/* With VoLTE on, IMS on again before the radio, as at the modem's start (vortex-ccci-at.py): after airplane mode the
 * modem's IMS controller asks for no IMS connection until it is told IMS is on (seen on the phone, 2026-12-22). A refusal
 * leaves IMS off; the radio still comes on. */
#define VOLTE_SWITCH "/etc/flip/volte"

static MMBaseModemAtResponseProcessorResult
next_anyway (MMBaseModem *self, gpointer none, const gchar *command, const gchar *response, gboolean last_command,
             const GError *error, GVariant **result, GError **result_error)
{
    *result = NULL;
    *result_error = NULL;
    if (error) {
        mm_obj_warn (self, "%s refused: %s", command, error->message);
        vortex_ims_refused ();
    }
    return MM_BASE_MODEM_AT_RESPONSE_PROCESSOR_RESULT_CONTINUE;
}

/* AT+EEPDG=1 then AT+EIWLPLEN=1, as stock at every start (RmcDcMiscImpl::init: syncEpdgConfigToMd with stock's
 * persist.vendor.mtk_wfc_support=1, then syncIwlanOperationModeToMd). The first tells the modem's Wi-Fi offload module
 * the phone supports ePDG. The second is the IWLAN operation mode: the modem keeps it across restarts; at 0 it has no
 * RAT priority list for IMS and refuses the IMS PDN on LTE too (seen on the phone, 2026-12-23). Its reports (+EIWLPL)
 * are taken out as noise. */
static const MMBaseModemAtCommand radio_on_ims[] = {
    { "+EEPDG=1", 10, FALSE, next_anyway, 0 },
    { "+EIWLPLEN=1", 10, FALSE, next_anyway, 0 },
    { "+EIMSCFG=1,0,0,0,1,1", 10, FALSE, next_anyway, 0 },
    { "+EIMSPDN=\"onoff\",1", 10, FALSE, next_anyway, 0 },
    { "+EFUN=1", RADIO_TIMEOUT_S, FALSE, mm_base_modem_response_processor_no_result, 0 },
    { NULL, 0, FALSE, NULL, 0 }
};
/* when the HD Calling options use Wi-Fi now (flip_calling.h): its bearer in the IMS settings, as stock's
 * triggerImsCfg (third value). Not stock's AT+EIMSWFC: this modem never answers it by itself, and retried it ended in a
 * modem assert in its AT parser (seen on the phone, 2026-12-23; VOWIFI-PLAN.md). */
static const MMBaseModemAtCommand radio_on_ims_wifi[] = {
    { "+EEPDG=1", 10, FALSE, next_anyway, 0 },
    { "+EIWLPLEN=1", 10, FALSE, next_anyway, 0 },
    { "+EIMSCFG=1,0,1,0,1,1", 10, FALSE, next_anyway, 0 },
    { "+EIMSPDN=\"onoff\",1", 10, FALSE, next_anyway, 0 },
    { "+EFUN=1", RADIO_TIMEOUT_S, FALSE, mm_base_modem_response_processor_no_result, 0 },
    { NULL, 0, FALSE, NULL, 0 }
};

static gboolean
volte_on (void)
{
    g_autofree gchar *text = NULL;

    /* on unless switched off: the default (owner, 2026-12-23); a file that cannot be read is not a switch moved */
    return !g_file_get_contents (VOLTE_SWITCH, &text, NULL, NULL) || g_strcmp0 (g_strstrip (text), "0") != 0;
}

static void
radio_on (MMIfaceModem *self, GAsyncReadyCallback callback, gpointer user_data)
{
    gboolean ims = volte_on ();
    gboolean calling = ims && flip_calling_mode_now ("/etc/flip", "/run/flip-device") != FLIP_MODE_CELLULAR_ONLY;

    if (ims)
        vortex_ims_moving ();
    vortex_ims_expected (ims);
    mm_base_modem_at_sequence (MM_BASE_MODEM (self), calling ? radio_on_ims_wifi : ims ? radio_on_ims : radio_on_ims + 2,
                               NULL, NULL, callback, user_data);
}

static gboolean
radio_on_finish (MMIfaceModem *self, GAsyncResult *res, GError **error)
{
    GError *failure = NULL;

    mm_base_modem_at_sequence_finish (MM_BASE_MODEM (self), res, NULL, &failure);
    if (failure) {
        g_propagate_error (error, failure);
        return FALSE;
    }
    return TRUE;
}

static void
radio_off (MMIfaceModem *self, GAsyncReadyCallback callback, gpointer user_data)
{
    /* the wait after a radio start is not ended here: vortex-volte's off and on is one wait (Settings shows airplane
     * mode before it) */
    vortex_ims_moving ();
    mm_base_modem_at_command (MM_BASE_MODEM (self), "+EFUN=0", RADIO_TIMEOUT_S, FALSE, callback, user_data);
}

static gboolean
radio_finish (MMIfaceModem *self, GAsyncResult *res, GError **error)
{
    return !!mm_base_modem_at_command_finish (MM_BASE_MODEM (self), res, error);
}

static void
iface_modem_init (MMIfaceModemInterface *iface)
{
    iface->create_bearer = create_bearer;
    iface->create_bearer_finish = create_bearer_finish;
    iface->load_supported_ip_families = load_ip_families;
    iface->load_supported_ip_families_finish = load_ip_families_finish;
    iface->modem_power_up = radio_on;
    iface->modem_power_up_finish = radio_on_finish;
    iface->modem_power_down = radio_off;
    iface->modem_power_down_finish = radio_finish;
}

static void
mm_broadband_modem_vortex_init (MMBroadbandModemVortex *self)
{
    g_object_set (self, MM_IFACE_MODEM_VOICE_PERIODIC_CALL_LIST_CHECK_DISABLED, TRUE, NULL);
    self->rssi_band = -1;
}

static void
mm_broadband_modem_vortex_class_init (MMBroadbandModemVortexClass *klass)
{
    G_OBJECT_CLASS (klass)->dispose = dispose;
    MM_BROADBAND_MODEM_CLASS (klass)->setup_ports = setup_ports;
}

/*****************************************************************************/
/* The plugin */

#define MM_TYPE_PLUGIN_VORTEX mm_plugin_vortex_get_type ()
MM_DEFINE_PLUGIN (VORTEX, vortex, Vortex)

static MMBaseModem *
create_modem (MMPlugin     *self,
              const gchar  *uid,
              const gchar  *physdev,
              const gchar **drivers,
              guint16       vendor,
              guint16       product,
              guint16       subsystem_vendor,
              guint16       subsystem_device,
              GList        *probes,
              GError      **error)
{
    return g_object_new (MM_TYPE_BROADBAND_MODEM_VORTEX,
                         MM_BASE_MODEM_DEVICE,             uid,
                         MM_BASE_MODEM_PHYSDEV,            physdev,
                         MM_BASE_MODEM_DRIVERS,            drivers,
                         MM_BASE_MODEM_PLUGIN,             mm_plugin_get_name (self),
                         MM_BASE_MODEM_VENDOR_ID,          vendor,
                         MM_BASE_MODEM_PRODUCT_ID,         product,
                         MM_BASE_MODEM_DATA_NET_SUPPORTED, TRUE,
                         MM_BASE_MODEM_DATA_TTY_SUPPORTED, FALSE,
                         NULL);
}

MM_PLUGIN_NAMED_CREATOR_SCOPE MMPlugin *
mm_plugin_create_vortex (void)
{
    static const gchar *subsystems[] = { "wwan", "net", NULL };
    static const gchar *drivers[] = { "vortex-ccci", NULL };

    return MM_PLUGIN (g_object_new (MM_TYPE_PLUGIN_VORTEX,
                                    MM_PLUGIN_NAME,               MM_MODULE_NAME,
                                    MM_PLUGIN_ALLOWED_SUBSYSTEMS, subsystems,
                                    MM_PLUGIN_ALLOWED_DRIVERS,    drivers,
                                    MM_PLUGIN_ALLOWED_AT,         TRUE,
                                    NULL));
}

static void
mm_plugin_vortex_init (MMPluginVortex *self)
{
}

static void
mm_plugin_vortex_class_init (MMPluginVortexClass *klass)
{
    MM_PLUGIN_CLASS (klass)->create_modem = create_modem;
}
