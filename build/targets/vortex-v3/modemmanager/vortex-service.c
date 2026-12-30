/* SPDX-License-Identifier: GPL-2.0-or-later */
#define _GNU_SOURCE
#include "vortex-service.h"
#include "vortex-parse.h"

#include <gio/gunixsocketaddress.h>
#include <glib-unix.h>
#include <grp.h>
#include <stdio.h>
#include <string.h>
#include <syslog.h>
#include <sys/stat.h>
#include <time.h>

/* While a policy is there no call and no text leaves: it lists numbers, but the emergency numbers it must be checked
 * against are not known here */
#include "../../../../tools/telephony/dial-guard/dial_guard.h"

#define COMMAND_MAX 4096

/*****************************************************************************/
/* Commands */

typedef struct {
    VortexRun run;
    gpointer  user_data;
} Service;

/* What to do with the modem's answer to a step of a longer command */
typedef void (*Then) (VortexRequest *request, const gchar *answer, const gchar *final);

struct _VortexRequest {
    GSocketConnection *connection;
    Service           *service;
    gchar              command[COMMAND_MAX];
    Then               then;    /* NULL: the answer is the client's */
    gboolean           puk;     /* the code that was tried */
    VortexSs           ss;      /* a call setting: which one, and its reason */
    guint              ss_reason;
    VortexSimRead      sim_read; /* a SIM file read (AT+FLIPSIMREAD) */
    GString           *reply;
};

static void
answered (GOutputStream *output, GAsyncResult *res, VortexRequest *request)
{
    g_output_stream_write_all_finish (output, res, NULL, NULL); /* a client that has gone wants no answer */
    g_io_stream_close (G_IO_STREAM (request->connection), NULL, NULL);
    g_object_unref (request->connection);
    g_string_free (request->reply, TRUE);
    /* it may have held a PIN */
    explicit_bzero (request->command, sizeof request->command);
    g_free (request);
}

void
vortex_request_answer (VortexRequest *request, const gchar *answer, const gchar *final)
{
    g_auto(GStrv) lines = NULL;
    guint         i;

    if (request->then) {
        Then then = request->then;

        request->then = NULL;
        then (request, answer, final);
        return;
    }
    lines = g_strsplit_set (answer ? answer : "", "\r\n", -1);

    request->reply = g_string_new (NULL);
    for (i = 0; lines[i]; i++) {
        if (*lines[i])
            g_string_append_printf (request->reply, "%s\n", lines[i]);
    }
    g_string_append_printf (request->reply, "%s\n", final);
    g_output_stream_write_all_async (g_io_stream_get_output_stream (G_IO_STREAM (request->connection)),
                                     request->reply->str, request->reply->len, G_PRIORITY_DEFAULT, NULL,
                                     (GAsyncReadyCallback) answered, request);
}

/* Why this line is not for the modem, or NULL */
static const gchar *
refused (const gchar *command)
{
    struct dial_guard policy;
    const gchar      *at;

    if (g_ascii_strncasecmp (command, "AT", 2) != 0)
        return "ERROR not a command";
    for (at = command; *at; at++) {
        if (!g_ascii_isprint (*at))
            return "ERROR not a command";
    }
    /* the search for networks stops this modem until the phone restarts */
    for (at = command; (at = strchr (at, '+')); at++) {
        if (g_ascii_strncasecmp (at, "+COPS=?", 7) == 0)
            return "ERROR not supported by this modem";
    }
    if (dial_guard_load (FLIP_DIAL_GUARD_PATH, &policy, 0) != DIAL_GUARD_ABSENT) {
        policy.no_emergency_list = 1;
        if (dial_guard_at (&policy, command, NULL, NULL) != DIAL_GUARD_PASS)
            return "ERROR not allowed";
    }
    return NULL;
}

static guint
timeout_of (const gchar *command)
{
    static const struct { const gchar *command; guint seconds; } slow[] = {
        { "AT+COPS=", 180 }, { "AT+CGATT=", 120 }, { "AT+CMGS=", 60 },
        { "AT+ECUSD=1,", 60 },  /* a call setting asks the network, over IMS through the carrier's settings server */
    };
    guint i;

    for (i = 0; i < G_N_ELEMENTS (slow); i++) {
        if (g_ascii_strncasecmp (command, slow[i].command, strlen (slow[i].command)) == 0)
            return slow[i].seconds;
    }
    return 30;
}

static void
run_then (VortexRequest *request, const gchar *command, Then then)
{
    request->then = then;
    request->service->run (request->service->user_data, command, timeout_of (command), request);
}

/*****************************************************************************/
/* The SIM's codes: each is sent once, never kept or logged */

static void
sim_counted (VortexRequest *request, const gchar *answer, const gchar *final)
{
    const gchar       *at = answer ? strstr (answer, "+EPINC:") : NULL;
    guint              pin, puk;
    gint               left = -1;
    g_autofree gchar  *line = NULL;

    if (at && sscanf (at, "+EPINC: %u , %*u , %u", &pin, &puk) == 2 && pin < 100 && puk < 100) {
        left = request->puk ? puk : pin;
        if (pin == 0 && !g_file_set_contents (VORTEX_SIM_LOCKED, "", 0, NULL)) /* it wants its PUK from now on */
            syslog (LOG_WARNING, "%s not written", VORTEX_SIM_LOCKED);
    }
    line = g_strdup_printf ("+FLIPPIN: %d", left);
    vortex_request_answer (request, line, "ERROR sim code 3");
}

static void
sim_tried (VortexRequest *request, const gchar *answer, const gchar *final)
{
    if (g_str_equal (final, "OK"))
        vortex_request_answer (request, NULL, final);
    /* 27.007: 16 incorrect password; 11 and 12: it wants its PIN or PUK, which the last wrong try brings about */
    else if (g_str_equal (final, "+CME ERROR: 16") || g_str_equal (final, "+CME ERROR: 12") || g_str_equal (final, "+CME ERROR: 11"))
        run_then (request, "AT+EPINC", sim_counted);
    else
        vortex_request_answer (request, "+FLIPPIN: -1", "ERROR sim code 2");
}

static void
sim_opened (VortexRequest *request, const gchar *answer, const gchar *final)
{
    if (g_str_equal (final, "OK"))
        unlink (VORTEX_SIM_LOCKED);
    sim_tried (request, answer, final);
}

static void
sim_lock_told (VortexRequest *request, const gchar *answer, const gchar *final)
{
    const gchar *at = answer ? strstr (answer, "+CLCK:") : NULL;
    guint        on;

    if (!g_str_equal (final, "OK") || !at || sscanf (at, "+CLCK: %u", &on) != 1 || on > 1)
        vortex_request_answer (request, "+FLIPPIN: -1", "ERROR sim code 2");
    else
        vortex_request_answer (request, on ? "+FLIPPINLOCK: 1" : "+FLIPPINLOCK: 0", "OK");
}

/* FALSE: not one of these commands. What cannot be a PIN or a PUK never reaches the SIM, so it costs no try. */
static gboolean
sim_command (VortexRequest *request)
{
    static const struct { const gchar *form, *command; Then then; gboolean puk; } codes[] = {
        { "^AT\\+FLIPPIN=([0-9]{4,8})$",                     "AT+CPIN=\"\\1\"",                   sim_opened, FALSE },
        { "^AT\\+FLIPPUK=([0-9]{8}),([0-9]{4,8})$",          "AT+EPIN1=\"\\1\",\"\\2\"",         sim_opened, TRUE },
        { "^AT\\+FLIPPINCHANGE=([0-9]{4,8}),([0-9]{4,8})$",  "AT+CPWD=\"SC\",\"\\1\",\"\\2\"", sim_tried,  FALSE },
        { "^AT\\+FLIPPINLOCK=([01]),([0-9]{4,8})$",          "AT+CLCK=\"SC\",\\1,\"\\2\"",     sim_tried,  FALSE },
        { "^AT\\+FLIPPINLOCK\\?$",                           "AT+CLCK=\"SC\",2",               sim_lock_told, FALSE },
    };
    guint i;

    if (!g_str_has_prefix (request->command, "AT+FLIPP"))
        return FALSE;
    for (i = 0; i < G_N_ELEMENTS (codes); i++) {
        g_autoptr(GRegex)  form = g_regex_new (codes[i].form, G_REGEX_DOLLAR_ENDONLY, 0, NULL);
        gchar             *command;

        if (!g_regex_match (form, request->command, 0, NULL))
            continue;
        command = g_regex_replace (form, request->command, -1, 0, codes[i].command, 0, NULL);
        request->puk = codes[i].puk;
        run_then (request, command, codes[i].then);
        explicit_bzero (command, strlen (command));
        g_free (command);
        return TRUE;
    }
    vortex_request_answer (request, NULL, "ERROR invalid sim code");
    return TRUE;
}

static gboolean calls_command (VortexRequest *request);
static gboolean ussd_command (VortexRequest *request);
static gboolean ss_command (VortexRequest *request);
static gboolean simread_command (VortexRequest *request);
static guint    sim_application; /* 1 SIM, 2 USIM, 0 not asked yet in this run of the socket */
static guint    socket_runs;     /* the modem this socket serves: a new one (a SIM change, a modem reset) is a new run */

/*****************************************************************************/

static void
asked (GInputStream *input, GAsyncResult *res, VortexRequest *request)
{
    gssize       n = g_input_stream_read_finish (input, res, NULL);
    const gchar *why;

    if (n > 0 && n < COMMAND_MAX && memchr (request->command, '\0', n))
        n = COMMAND_MAX; /* no part of such a line is a command */
    if (n <= 0 || n >= COMMAND_MAX) {
        vortex_request_answer (request, NULL, "ERROR not a command");
        return;
    }
    request->command[n] = '\0';
    g_strchomp (request->command); /* the line's end; a second line stays and is refused */
    why = refused (request->command);
    if (why)
        vortex_request_answer (request, NULL, why);
    else if (!sim_command (request) && !ussd_command (request) && !ss_command (request) && !simread_command (request) &&
             !calls_command (request))
        run_then (request, request->command, NULL);
}

static gboolean
incoming (GSocketService *listener, GSocketConnection *connection, GObject *source, Service *service)
{
    VortexRequest *request = g_new0 (VortexRequest, 1);

    request->connection = g_object_ref (connection);
    request->service = service;
    g_socket_set_timeout (g_socket_connection_get_socket (connection), 5); /* for a client that sends or takes nothing */
    g_input_stream_read_async (g_io_stream_get_input_stream (G_IO_STREAM (connection)), request->command, COMMAND_MAX,
                               G_PRIORITY_DEFAULT, NULL, (GAsyncReadyCallback) asked, request);
    return TRUE;
}

GSocketService *
vortex_service_start (const gchar *path, VortexRun run, gpointer user_data, GError **error)
{
    g_autoptr(GSocketAddress)  address = g_unix_socket_address_new (path);
    g_autoptr(GSocketService)  listener = g_socket_service_new ();
    Service                   *service = g_new (Service, 1);
    mode_t                     mask;
    gboolean                   listening;

    *service = (Service) { run, user_data };
    sim_application = 0;
    socket_runs++;
    unlink (path);
    mask = umask (0177); /* root's: the interface reaches it through flip-hookd's programs */
    listening = g_socket_listener_add_address (G_SOCKET_LISTENER (listener), address, G_SOCKET_TYPE_STREAM,
                                               G_SOCKET_PROTOCOL_DEFAULT, NULL, NULL, error);
    umask (mask);
    g_signal_connect_data (listener, "incoming", G_CALLBACK (incoming), service, (GClosureNotify) (void (*) (void)) g_free, 0);
    if (!listening)
        return NULL;
    g_socket_service_start (listener);
    return g_steal_pointer (&listener);
}

void
vortex_service_stop (GSocketService *service, const gchar *path)
{
    unlink (path);
    g_socket_service_stop (service);
    g_socket_listener_close (G_SOCKET_LISTENER (service));
    g_object_unref (service);
}

/*****************************************************************************/
/* Texts */

static void
event (const char *line)
{
    syslog (LOG_WARNING, "%s", line);
}

static const char *
memory_directory (void)
{
    const char *p = g_getenv ("FLIP_SMS_INBOX");

    return p ? p : "/var/lib/flip/messages";
}

#include "../../../tools/flip-hook.h"
#include "../../../tools/flip-sms-spool.h"

/* Once: what a crash left unfinished, and this run's token, without which the store knows no file as a text */
static void
spool_open (void)
{
    if (*backend_instance)
        return;
    backend_instance_init ();
    incoming_temporaries_settle ();
}

gboolean
vortex_spool_save (const gchar *pdu)
{
    spool_open ();
    return save_incoming (pdu, strlen (pdu) + 1);
}

static guint announce_source; /* waiting for the answer, or to ask again */
static guint announce_left;
static gboolean announce_again;
static gboolean announce (gpointer unused);

static gboolean
taken (gint fd, GIOCondition condition, gpointer unused)
{
    gint    status = -1;
    gssize  n = recv (fd, &status, sizeof status, MSG_DONTWAIT);

    if (n < 0 && (errno == EINTR || errno == EAGAIN))
        return G_SOURCE_CONTINUE;
    close (fd);
    if (n != (gssize) sizeof status || status != 0)
        event ("ERROR the message store did not take every text; the next one asks again");
    announce_source = 0;
    if (announce_again)
        vortex_spool_announce ();
    return G_SOURCE_REMOVE;
}

static gboolean
announce (gpointer unused)
{
    gchar *arguments[] = { (gchar *) "/usr/local/sbin/flip-sms-event", NULL };
    gint   fd = flip_hook_send (arguments);

    if (fd >= 0)
        announce_source = g_unix_fd_add (fd, G_IO_IN | G_IO_HUP | G_IO_ERR, taken, NULL);
    else if (announce_left-- > 0)
        announce_source = g_timeout_add_seconds (5, announce, NULL);
    else {
        event ("ERROR hook runner unavailable for flip-sms-event");
        announce_source = 0;
    }
    return G_SOURCE_REMOVE;
}

void
vortex_spool_announce (void)
{
    spool_open ();
    announce_again = announce_source != 0; /* the run that goes on may have passed the text */
    if (announce_again)
        return;
    announce_left = 24; /* two minutes */
    announce (NULL);
}

/*****************************************************************************/
/* Calls (vortex-service.h): the list flip-rild would publish, from the modem's call progress */

#include "../../../tools/flip-device-state.h"
#include "../../../tools/flip-journal.h"
#include "../../../../tools/telephony/emergency/ecc.h"

#ifndef VORTEX_CALLS
#define VORTEX_CALLS "/run/flip-modem.sock.calls"
#endif
#ifndef VORTEX_EVENTS
#define VORTEX_EVENTS "/run/flip-modem.events"
#endif

typedef struct {
    guint index;
    gint  state;        /* 27.007 +CLCC: 0 active, 1 held, 2 dialling, 3 the other end rings, 4 incoming, 5 waiting */
    guint direction;    /* 0 out, 1 in */
    gchar number[64];
    gchar name[64];     /* the network's name for the caller (CNAP), "" when none */
    gchar identity[32]; /* this run's token and a sequence number (flip-rild's rild-callctl.h form) */
} Call;

static Call   calls[8];
static guint  calls_count, call_sequence;
static gchar *calls_published;

static Call *
call_at (guint index)
{
    for (guint i = 0; i < calls_count; i++) {
        if (calls[i].index == index)
            return &calls[i];
    }
    return NULL;
}

static Call *
call_named (const gchar *identity)
{
    for (guint i = 0; i < calls_count; i++) {
        if (g_str_equal (calls[i].identity, identity))
            return &calls[i];
    }
    return NULL;
}

static gboolean
call_in_state (gint low, gint high)
{
    for (guint i = 0; i < calls_count; i++) {
        if (calls[i].state >= low && calls[i].state <= high)
            return TRUE;
    }
    return FALSE;
}

static void
journal (const gchar *line)
{
    if (flip_journal_append (VORTEX_EVENTS, line))
        syslog (LOG_WARNING, "call record not written to %s: %s", VORTEX_EVENTS, g_strerror (errno));
}

static gboolean
owner_done (gint fd, GIOCondition condition, gpointer unused)
{
    close (fd); /* its status is in its own log: the next change runs it again */
    return G_SOURCE_REMOVE;
}

/* Root's and the group radio's (the interface, the dialer), whole or not at all: the call list as flip-rild's (it names
 * the callers), the network's USSD text */
static gboolean
radio_file (const gchar *path, const gchar *content)
{
    g_autofree gchar *temporary = g_strdup_printf ("%s.tmp", path);
    struct group     *radio = getgrnam ("radio");
    gssize            length = (gssize) strlen (content);
    gint              fd = open (temporary, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0640);
    gboolean          written;

    if (fd < 0)
        return FALSE;
    if (radio && fchown (fd, (uid_t) -1, radio->gr_gid))
        syslog (LOG_WARNING, "%s not given to the group radio", path);
    written = !fchmod (fd, 0640) && write (fd, content, (size_t) length) == length;
    if (close (fd) || !written || rename (temporary, path)) {
        unlink (temporary);
        return FALSE;
    }
    return TRUE;
}

static gboolean
calls_snapshot (const gchar *text)
{
    g_autofree gchar *content = g_strdup_printf ("%ld\n%s", (long) getpid (), text);

    return radio_file (VORTEX_CALLS, content);
}

/* A call's +FLIPCALL line (flip-rild's form), then the network's name for the caller when it gave one */
static const gchar *
call_line (const Call *call)
{
    static gchar line[192];

    g_snprintf (line, sizeof line, call->name[0] ? "+FLIPCALL: %d,%u,%u,\"%s\",\"%s\"" : "+FLIPCALL: %d,%u,%u,\"%s\"",
                call->state, call->direction, call->index, call->number, call->name);
    return line;
}

/* The list as it is now, if it changed (FORCE: anyway): the snapshot, the journal's records, the call-audio owner */
static void
calls_publish (gboolean force)
{
    g_autoptr(GString)  snapshot = g_string_new (NULL);
    gchar              *arguments[] = { (gchar *) "/usr/local/sbin/flip-call-event", NULL };
    gint                fd;

    for (guint i = 0; i < calls_count; i++)
        g_string_append_printf (snapshot, "%s\n", call_line (&calls[i]));
    if (!calls_count)
        g_string_append (snapshot, "+FLIPCALL: idle\n");
    if (!force && calls_published && g_str_equal (calls_published, snapshot->str))
        return;
    g_free (calls_published);
    calls_published = g_strdup (snapshot->str);
    if (!calls_snapshot (snapshot->str))
        syslog (LOG_WARNING, "%s not written: %s", VORTEX_CALLS, g_strerror (errno));
    for (guint i = 0; i < calls_count; i++) {
        g_autofree gchar *named = g_strdup_printf ("+FLIPCALLID: %u,%s", calls[i].index, calls[i].identity);
        const gchar      *line = call_line (&calls[i]);

        journal (named);
        journal (line);
    }
    if (!calls_count)
        journal ("+FLIPCALL: idle");
    fd = flip_hook_send (arguments);
    if (fd >= 0)
        g_unix_fd_add (fd, G_IO_IN | G_IO_HUP | G_IO_ERR, owner_done, NULL);
    else
        event ("ERROR hook runner unavailable for flip-call-event");
}

void
vortex_calls_progress (guint index, guint message, guint inband, guint direction, const gchar *number,
                       const gchar *name)
{
    Call *call = call_at (index);
    gint  state;

    switch (message) {
    case 0:   state = 4; break;
    case 130: state = 2; break;
    case 2:   state = 3; break;
    case 132:
    case 6:   state = 0; break;
    case 131: state = 1; break;
    case 133: state = -1; break;
    default:  return;
    }
    if (state < 0) {
        if (call)
            *call = calls[--calls_count];
    } else {
        if (!call) {
            if (index < 1 || index > 32 || calls_count == G_N_ELEMENTS (calls))
                return;
            spool_open (); /* this run's token */
            call = &calls[calls_count++];
            *call = (Call) { .index = index };
            g_snprintf (call->identity, sizeof call->identity, "%s.%u", backend_instance, ++call_sequence);
        }
        call->direction = direction ? 1 : 0;
        /* a call that comes while another is up waits (27.007 state 5) */
        call->state = state == 4 && calls_count > 1 ? 5 : state;
        if (number && *number && strlen (number) < sizeof call->number && strspn (number, "+0123456789*#") == strlen (number))
            g_strlcpy (call->number, number, sizeof call->number);
        if (name && *name && strlen (name) < sizeof call->name && !strpbrk (name, "\"\r\n"))
            g_strlcpy (call->name, name, sizeof call->name);
    }
    /* Stock: the phone's own ringback only while the other end rings and the network sends no tone of its own */
    if (message == 2 || !call_in_state (2, 3))
        flip_device_publish ("ringback", message == 2 && !inband);
    calls_publish (FALSE);
}

/* Wi-Fi calling is shown while calls are registered and IMS's connection is over Wi-Fi; the two come separately (+CIREGU,
 * and +EWFC or a handover), and in either order */
static gboolean ims_voice, ims_wifi;

static void
wifi_calling_publish (void)
{
    gboolean on = ims_voice && ims_wifi;

    if (flip_device_publish ("vowifi", on))
        syslog (LOG_WARNING, "the Wi-Fi calling state was not published: %s", g_strerror (errno));
    if (on)
        flip_device_publish ("wifi-calling-problem", 0);
}

void
vortex_ims_registration (guint registered, gint ext)
{
    gboolean voice = registered == 1 && (ext < 0 || (ext & 1));

    if (flip_device_publish ("volte", voice))
        syslog (LOG_WARNING, "the VoLTE state was not published: %s", g_strerror (errno));
    ims_voice = voice;
    wifi_calling_publish ();
    if (voice) {    /* what was being waited for came; an earlier refusal is over */
        flip_device_publish_number ("volte-activating", 0);
        flip_device_publish ("volte-problem", 0);
    }
}

/* For Settings' HD Calling row (flip_calling_status), each until when in CLOCK_BOOTTIME seconds, 0 none:
 * volte-activating, the registration is waited for after a radio start with HD Calling on ("Connecting"; the phone
 * registers 15 to 50 s after it); calling-switching, a move between LTE and Wi-Fi is, as the radio goes on or off while
 * IMS is registered; calling-handover, the modem's own handover is under way (both "Switching"). */
#define VOLTE_ACTIVATING_S 120
static void
wait_publish (const gchar *key, gboolean waiting)
{
    struct timespec now;

    clock_gettime (CLOCK_BOOTTIME, &now);
    flip_device_publish_number (key, waiting ? (long long) now.tv_sec + VOLTE_ACTIVATING_S : 0);
}

void
vortex_ims_expected (gboolean expected)
{
    wait_publish ("volte-activating", expected);
}

void
vortex_ims_moving (void)
{
    if (ims_voice)
        wait_publish ("calling-switching", TRUE);
}

void
vortex_ims_handover (gboolean under_way)
{
    wait_publish ("calling-handover", under_way);
}

#ifndef VORTEX_IMS_WIFI
#define VORTEX_IMS_WIFI "/run/vortex-modem/ims-over-wifi"
#endif
void
vortex_ims_over_wifi (gboolean wifi)
{
    ims_wifi = wifi;
    if (!g_file_set_contents (VORTEX_IMS_WIFI, wifi ? "1\n" : "0\n", -1, NULL))
        syslog (LOG_WARNING, "%s not written", VORTEX_IMS_WIFI);
    wifi_calling_publish ();
}

/* The modem starts once per boot and /run/vortex-modem is that run's: when ModemManager starts again, the modem does
 * not tell again where IMS's connection is (after a restart in airplane mode Wi-Fi calling was then taken as gone, and
 * the dialer refused calls and service codes; seen on the phone, 2026-12-24) */
void
vortex_ims_over_wifi_known (void)
{
    g_autofree gchar *told = NULL;

    vortex_ims_over_wifi (g_file_get_contents (VORTEX_IMS_WIFI, &told, NULL, NULL) && told[0] == '1');
}

/* The registration as "not registered" while nothing has said otherwise in this boot: the modem may stay disabled (a
 * boot in airplane mode, Wi-Fi calling) and the registration is asked only when it is enabled; Settings shows the HD
 * Calling row only once the radio side has published it. Later reports (+CIREGU) change it. */
void
vortex_ims_known (void)
{
    if (flip_device_read_number ("volte", -1) < 0)
        vortex_ims_registration (0, -1);
}

/* Roaming, for HD Calling's Roaming Preference (flip_calling.h; vortex-wifi-calling.path
 * tells the modem again when it changes) */
void
vortex_roaming (gboolean roaming)
{
    if (flip_device_publish ("roaming", roaming))
        syslog (LOG_WARNING, "the roaming state was not published: %s", g_strerror (errno));
}

void
vortex_wifi_calling_failed (void)
{
    flip_device_publish ("wifi-calling-problem", 1);
}

/* The modem refused to turn IMS on (shown as "Problem" until IMS registers or the switch is moved again) */
void
vortex_ims_refused (void)
{
    flip_device_publish ("volte-problem", 1);
}

void
vortex_calls_reset (void)
{
    calls_count = 0;
    flip_device_publish ("ringback", 0);
    journal ("+FLIPRADIO: stock backend ready"); /* the interface forgets the identities it had */
    calls_publish (TRUE);
}

/* The calls the interface names by identity (flip-call), and no other AT+FLIP command but the keypad tones: the rest
 * are flip-rild's own */
static gboolean
calls_command (VortexRequest *request)
{
    static const gchar *const verbs[] = { "AT+FLIPEND=", "AT+FLIPANSWER=", "AT+FLIPHOLD=", "AT+FLIPRESUME=" };
    g_autofree gchar *command = NULL;
    Call             *call = NULL;
    guint             verb;

    if (!g_str_has_prefix (request->command, "AT+FLIP"))
        return FALSE;
    /* keypad tones are the plugin's (tone_command): passed on like a modem command */
    if (g_str_has_prefix (request->command, "AT+FLIPDTMF"))
        return FALSE;
    if (g_str_has_prefix (request->command, "AT+FLIPECC=")) {
        /* The dial pad's question: is this an emergency number? The 3GPP defaults (ecc.c: 112 and 911 with a SIM);
         * the lists the network and the SIM add are not read yet. No early admission (flip-rild's emergency dial
         * request): such a call is dialled as any other, and the modem routes it by its own emergency list. */
        static ecc_list   none = { .count = -1 };
        gchar             normalized[ECC_NUMBER_MAX + 1], *line;
        uint32_t          category = 0;
        const gchar      *number = request->command + strlen ("AT+FLIPECC=");
        gboolean          candidate;

        if (ecc_normalize (number, normalized)) {
            vortex_request_answer (request, NULL, "ERROR invalid emergency candidate");
            return TRUE;
        }
        candidate = ecc_match (&none, number, 1, &category) != 0;
        line = g_strdup_printf ("{\"candidate\":%s,\"category\":%u,\"routing\":0,\"radio_count\":-1,"
                                "\"property_count\":0,\"connected\":0,\"admission\":0}", candidate ? "true" : "false", category);
        vortex_request_answer (request, line, "OK");
        g_free (line);
        return TRUE;
    }
    for (verb = 0; verb < G_N_ELEMENTS (verbs) && !g_str_has_prefix (request->command, verbs[verb]); verb++) {}
    if (verb == G_N_ELEMENTS (verbs)) {
        vortex_request_answer (request, NULL, "ERROR not supported");
        return TRUE;
    }
    call = call_named (request->command + strlen (verbs[verb]));
    if (!call || (verb == 1 && call->state != 4 && call->state != 5)) {
        vortex_request_answer (request, NULL, "ERROR call ended");
        return TRUE;
    }
    switch (verb) {
    case 0: /* only this call: the others stay */
        command = calls_count == 1 ? g_strdup ("ATH") : g_strdup_printf ("AT+CHLD=1%u", call->index);
        break;
    case 1:
        command = g_strdup ("ATA");
        break;
    default: /* 27.007 CHLD=2: the active call held, or the held one taken back when none is active */
        if (verb == 2 ? call->state != 0 : (call->state != 1 || call_in_state (0, 0))) {
            vortex_request_answer (request, NULL, "ERROR");
            return TRUE;
        }
        command = g_strdup ("AT+CHLD=2");
    }
    run_then (request, command, NULL);
    return TRUE;
}

/*****************************************************************************/
/* Network service codes (USSD: balance, plan, carrier menus), as flip-rild gives them to the interface
 * (build/tools/rild-ussd.h, build/gui/service.c):
 *   AT+FLIPUSSD=<code or answer>   AT+FLIPUSSD=   (cancel)   AT+FLIPUSSD?   -> +FLIPUSSD: <0 idle|1 sent|2 answer wanted>
 * and each answer of the network as the journal's "+FLIPUSSD: <type>,<bytes>" with the text in VORTEX_USSD_FILE (first
 * line the type), never in the journal or the log. Over IMS while calls are registered there, as stock's domain
 * selection (requestSendUssdDomainSelect), else over the circuit-switched network. Replies carry no session identity:
 * after an accepted cancel they are dropped ("+FLIPUSSD: discarded") while the cancelled send is with the modem and for
 * USSD_STRAY_S after. */

#ifndef VORTEX_USSD_FILE
#define VORTEX_USSD_FILE "/run/flip/ussd"   /* the folder: tmpfiles.d/vortex-radio.conf */
#endif
#define USSD_CODE_MAX 182   /* characters of a USSD string (22.090) */
#define USSD_STRAY_S  30
#define USSD_WAIT_S   90    /* an answer the network still owes after this never comes: timed out (type 5) */

static gint     ussd_state, ussd_before;
static gboolean ussd_ims;                       /* the session's way: IMS, or the circuit-switched network */
static gboolean ussd_sending, ussd_cancelling;  /* with the modem */
static gboolean ussd_cancelled;                 /* a cancel was accepted while the send was with the modem */
static gint64   ussd_discard_until;             /* g_get_monotonic_time */
static guint    ussd_timer;
static gchar    ussd_next[24 + 4 * USSD_CODE_MAX];

static gboolean
ussd_timed_out (gpointer unused)
{
    ussd_timer = 0;
    ussd_state = 0;
    journal ("+FLIPUSSD: 5,0");
    return G_SOURCE_REMOVE;
}

static void
ussd_wait (gboolean waiting)
{
    g_clear_handle_id (&ussd_timer, g_source_remove);
    if (waiting)
        ussd_timer = g_timeout_add_seconds (USSD_WAIT_S, ussd_timed_out, NULL);
}

void
vortex_ussd_received (gint type, const gchar *text, gboolean ims)
{
    g_autofree gchar *content = NULL, *line = NULL;

    if (ussd_cancelled || g_get_monotonic_time () < ussd_discard_until) {
        journal ("+FLIPUSSD: discarded");
        return;
    }
    text = text ? text : "";
    ussd_state = type == 1 ? 2 : 0;
    ussd_ims = ims;                 /* an answer goes back the way the question came */
    ussd_wait (ussd_state == 2);
    content = g_strdup_printf ("%d\n%s", type, text);
    line = g_strdup_printf ("+FLIPUSSD: %d,%zu", type, strlen (text));
    if (!radio_file (VORTEX_USSD_FILE, content)) {
        journal (line);
        journal ("ERROR network service reply could not be stored for display");
        return;
    }
    journal (line);
}

static void
ussd_sent (VortexRequest *request, const gchar *answer, const gchar *final)
{
    ussd_sending = FALSE;
    if (ussd_cancelled) {
        ussd_cancelled = FALSE;
        ussd_discard_until = g_get_monotonic_time () + USSD_STRAY_S * G_USEC_PER_SEC;   /* its reply may follow */
        vortex_request_answer (request, NULL, "ERROR service code cancelled");
    } else if (g_str_equal (final, "OK")) {
        if (ussd_state == 1)        /* not yet answered */
            ussd_wait (TRUE);
        vortex_request_answer (request, NULL, "OK");
    } else {
        if (ussd_state == 1)        /* refused: back to where it was */
            ussd_state = ussd_before;
        syslog (LOG_WARNING, "USSD not sent: %s", final);
        vortex_request_answer (request, NULL, "ERROR service code refused");
    }
}

static void
ussd_reported (VortexRequest *request, const gchar *answer, const gchar *final)
{
    if (!g_str_equal (final, "OK"))     /* the code still goes: its answer may come by another report */
        syslog (LOG_WARNING, "the modem's USSD reports over IMS not switched on: %s", final);
    run_then (request, ussd_next, ussd_sent);
}

static void
ussd_send (VortexRequest *request, const gchar *code)
{
    gboolean          answer = ussd_state == 2;
    g_autofree gchar *ucs2 = NULL;

    if (strlen (code) > USSD_CODE_MAX || strchr (code, '"')) {
        vortex_request_answer (request, NULL, "ERROR invalid service code");
        return;
    }
    if (ussd_sending || ussd_cancelling) {
        vortex_request_answer (request, NULL, "ERROR service code busy");
        return;
    }
    if (!answer) {
        ussd_ims = ims_voice;
        unlink (VORTEX_USSD_FILE);  /* a new session: an old answer is never shown as this one's */
    }
    if (ussd_ims)   /* stock requestSendUSSI: action 1 a new session, 2 an answer */
        g_snprintf (ussd_next, sizeof ussd_next, "AT+EIUSD=2,1,%d,\"%s\",\"en\",0", answer ? 2 : 1, code);
    else {
        ucs2 = vortex_ussd_ucs2 (code);     /* the character set ModemManager sets (AT+CSCS="UCS2") */
        if (!ucs2) {
            vortex_request_answer (request, NULL, "ERROR invalid service code");
            return;
        }
        g_snprintf (ussd_next, sizeof ussd_next, "AT+CUSD=1,\"%s\",15", ucs2);
    }
    ussd_before = ussd_state;
    ussd_state = 1;
    ussd_sending = TRUE;
    ussd_cancelled = FALSE;
    ussd_discard_until = 0;
    ussd_wait (FALSE);
    if (ussd_ims)
        run_then (request, VORTEX_USSI_ON, ussd_reported);
    else
        run_then (request, ussd_next, ussd_sent);
}

static void
ussd_cancel_done (VortexRequest *request, const gchar *answer, const gchar *final)
{
    ussd_cancelling = FALSE;
    /* A refused cancel leaves a menu as it was. A code not answered yet is cancelled here all the same: the modem
     * refuses to cancel a session the network has not taken up yet (seen on the phone), and its answer would be shown
     * after the person left. */
    if (!g_str_equal (final, "OK")) {
        syslog (LOG_WARNING, "USSD not cancelled by the modem: %s", final);
        if (ussd_state != 1) {
            vortex_request_answer (request, NULL, "ERROR service code refused");
            return;
        }
    }
    ussd_state = 0;
    ussd_wait (FALSE);
    ussd_discard_until = g_get_monotonic_time () + USSD_STRAY_S * G_USEC_PER_SEC;
    ussd_cancelled = ussd_sending;
    vortex_request_answer (request, NULL, "OK");
}

static gboolean
ussd_command (VortexRequest *request)
{
    const gchar *argument = request->command + strlen ("AT+FLIPUSSD");

    if (!g_str_has_prefix (request->command, "AT+FLIPUSSD"))
        return FALSE;
    if (g_str_equal (argument, "?")) {
        g_autofree gchar *line = g_strdup_printf ("+FLIPUSSD: %d", ussd_state);

        vortex_request_answer (request, line, "OK");
    } else if (*argument != '=')
        vortex_request_answer (request, NULL, "ERROR invalid service code");
    else if (argument[1])
        ussd_send (request, argument + 1);
    else if (ussd_cancelling)
        vortex_request_answer (request, NULL, "ERROR service code busy");
    else if (!ussd_state && !ussd_sending)  /* nothing to cancel */
        vortex_request_answer (request, NULL, "OK");
    else {
        ussd_cancelling = TRUE;     /* stock requestCancelUssi; 27.007 for the circuit-switched network */
        run_then (request, ussd_ims ? "AT+EIUSD=2,2,2,\"\",\"en\",0" : "AT+CUSD=2", ussd_cancel_done);
    }
    return TRUE;
}

/*****************************************************************************/
/* Call settings (Settings > Call settings: forwarding, call waiting), as flip-rild's AT+FLIPSS (vortex-parse.h) */

static void
ss_answered (VortexRequest *request, const gchar *answer, const gchar *final)
{
    g_autofree gchar *lines = NULL, *refusal = NULL;
    guint             code;

    if (!g_str_equal (final, "OK")) {
        /* 27.007's CME code, as flip-rild gives the RIL's error; the number asked about is never logged */
        refusal = sscanf (final, "+CME ERROR: %u", &code) == 1 ? g_strdup_printf ("ERROR ss %u", code) : g_strdup ("ERROR ss 38");
        syslog (LOG_WARNING, "call setting refused: %s", final);
        vortex_request_answer (request, NULL, refusal);
        return;
    }
    lines = vortex_ss_answer (request->ss, request->ss_reason, answer);
    if (!lines) {
        syslog (LOG_WARNING, "call setting answer not understood");
        vortex_request_answer (request, NULL, "ERROR ss 38");
    } else
        vortex_request_answer (request, *lines ? lines : NULL, "OK");
}

static gboolean
ss_command (VortexRequest *request)
{
    g_autofree gchar *at = NULL;

    request->ss = vortex_ss_command (request->command, &at, &request->ss_reason);
    if (request->ss == VORTEX_SS_NONE)
        return FALSE;
    if (request->ss == VORTEX_SS_INVALID)
        vortex_request_answer (request, NULL, "ERROR invalid call setting request");
    else
        run_then (request, at, ss_answered);
    return TRUE;
}

/*****************************************************************************/
/* SIM files, as flip-rild's AT+FLIPSIMREAD (vortex-parse.h): for root's tools only, which is who reaches this socket.
 * The answer: {"sw1":..,"sw2":..,"data":"<hex>","application":<1|2>,"session":"<status pid>-<run>"}, the session
 * naming the radio status file's publisher (which the tool checks it against) and this socket's run, so a read
 * across a SIM change or a modem reset is refused by the tool, never mixed. */

static void
simread_answered (VortexRequest *request, const gchar *answer, const gchar *final)
{
    g_autofree gchar *hex = NULL, *status = NULL, *line = NULL;
    guint             sw1, sw2;
    long              pid = 0;

    if (!g_str_equal (final, "OK") ||
        !vortex_crsm_reply (answer, request->sim_read.command == 192, &sw1, &sw2, &hex)) {
        vortex_request_answer (request, NULL, "ERROR SIM read unavailable");
        return;
    }
    if (!g_file_get_contents ("/run/flip-modem.sock.status", &status, NULL, NULL) || sscanf (status, "%ld", &pid) != 1 ||
        pid <= 1) {
        vortex_request_answer (request, NULL, "ERROR SIM read unavailable");
        return;
    }
    line = g_strdup_printf ("{\"sw1\":%u,\"sw2\":%u,\"data\":\"%s\",\"application\":%u,\"session\":\"%ld-%u\"}",
                            sw1, sw2, hex, sim_application, pid, socket_runs);
    vortex_request_answer (request, line, "OK");
}

static void
simread_run (VortexRequest *request)
{
    g_autofree gchar *at = vortex_simread_command (&request->sim_read, sim_application);

    run_then (request, at, simread_answered);
}

/* Which card it is: a USIM answers GET RESPONSE on its application's EF UST with an FCP template */
static void
simread_application (VortexRequest *request, const gchar *answer, const gchar *final)
{
    g_autofree gchar *hex = NULL;
    guint             sw1, sw2;

    if (!g_str_equal (final, "OK") || !vortex_crsm_reply (answer, FALSE, &sw1, &sw2, &hex)) {
        vortex_request_answer (request, NULL, "ERROR SIM read unavailable");
        return;
    }
    sim_application = sw1 == 0x90 && vortex_crsm_is_fcp (hex) ? 2 : 1;
    simread_run (request);
}

static gboolean
simread_command (VortexRequest *request)
{
    if (!g_str_has_prefix (request->command, "AT+FLIPSIMREAD="))
        return FALSE;
    if (!vortex_simread_parse (request->command + strlen ("AT+FLIPSIMREAD="), &request->sim_read))
        vortex_request_answer (request, NULL, "ERROR invalid SIM read");
    else if (!sim_application)
        run_then (request, "AT+CRSM=192,28472,0,0,0,,\"3F007FFF\"", simread_application);
    else
        simread_run (request);
    return TRUE;
}
