/* SPDX-License-Identifier: GPL-2.0-or-later */
/* A SIM that wants its PIN at the start: ModemManager may not have the modem before the SIM is ready (its questions
 * crash the firmware, 78-vortex-modemmanager.rules), so this program takes the interface's commands until then.
 *
 *   vortex-sim-lock PORT LOCK     until the SIM is ready: exit 0 (vortex-modem unlock)
 *
 * LOCK is vortex-modem's: the port is this program's for one command at a time, so airplane mode works meanwhile. When
 * that hands the modem to ModemManager itself, it stops this program first. */
#include "vortex-service.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <string.h>
#include <sys/file.h>
#include <unistd.h>

#define COMMAND_SOCKET "/run/flip-modem.sock"

static const gchar *port, *lock;
static GMainLoop   *loop;

/* The answer to one command, up to its last line; NULL: none in time */
static gchar *
exchange (const gchar *command, guint timeout_s)
{
    g_autoptr(GString)  text = g_string_new (NULL);
    g_autoptr(GRegex)   end = g_regex_new ("(?:^|\\r\\n)(?:OK|ERROR|\\+CM[ES] ERROR:[^\\r\\n]*)\\r\\n", G_REGEX_RAW, 0, NULL);
    gint64              until;
    gboolean            whole = FALSE;
    gint                guard = open (lock, O_RDWR | O_CREAT | O_CLOEXEC, 0600), fd = -1;
    gchar               data[512];

    if (guard >= 0 && !flock (guard, LOCK_EX))
        fd = open (port, O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
    if (fd >= 0) {
        while (read (fd, data, sizeof data) > 0); /* what was said before */
        g_string_printf (text, "%s\r", command);
        if (write (fd, text->str, text->len) == (gssize) text->len) {
            explicit_bzero (text->str, text->len);
            g_string_truncate (text, 0);
            until = g_get_monotonic_time () + timeout_s * G_USEC_PER_SEC;
            while (!whole && g_get_monotonic_time () < until) {
                struct pollfd ready = { fd, POLLIN, 0 };
                gssize        n;

                if (poll (&ready, 1, 200) <= 0)
                    continue;
                n = read (fd, data, sizeof data);
                if (n == 0 || (n < 0 && errno != EAGAIN && errno != EINTR))
                    break;
                if (n > 0)
                    g_string_append_len (text, data, n);
                whole = g_regex_match_full (end, text->str, text->len, 0, 0, NULL, NULL);
            }
        }
        close (fd);
    }
    if (guard >= 0)
        close (guard);
    return whole ? g_string_free (g_steal_pointer (&text), FALSE) : NULL;
}

/* The SIM starts for a few seconds after its code; it may also have been opened without us */
static gboolean
opened (gpointer unused)
{
    g_autofree gchar *answer = exchange ("AT+CPIN?", 5);

    if (!answer || !strstr (answer, "+CPIN: READY"))
        return G_SOURCE_CONTINUE;
    unlink (VORTEX_SIM_LOCKED);
    g_main_loop_quit (loop);
    return G_SOURCE_REMOVE;
}

static void
run (gpointer unused, const gchar *command, guint timeout_s, VortexRequest *request)
{
    g_autofree gchar *answer = NULL;
    gchar            *final;

    /* nothing else is any use without the SIM */
    if (!g_regex_match_simple ("^AT\\+(?:CPIN\\?|CPIN=\"|EPIN1=\"|EPINC$)", command, 0, 0)) {
        vortex_request_answer (request, NULL, "ERROR the SIM is locked");
        return;
    }
    answer = exchange (command, timeout_s);
    if (!answer) {
        vortex_request_answer (request, NULL, "TIMEOUT");
        return;
    }
    g_strchomp (answer);
    final = strrchr (answer, '\n');
    if (final)
        *final++ = '\0';
    else
        final = answer;
    vortex_request_answer (request, final == answer ? NULL : answer, final);
}

int
main (int argc, char **argv)
{
    g_autoptr(GError)  error = NULL;
    GSocketService    *service;
    const gchar       *path = g_getenv ("FLIP_MODEM_SOCK") ? g_getenv ("FLIP_MODEM_SOCK") : COMMAND_SOCKET;

    if (argc != 3) {
        g_printerr ("vortex-sim-lock PORT LOCK\n");
        return 2;
    }
    port = argv[1];
    lock = argv[2];
    loop = g_main_loop_new (NULL, FALSE);
    service = vortex_service_start (path, run, NULL, &error);
    if (!service) {
        g_printerr ("vortex-sim-lock: %s\n", error->message);
        return 1;
    }
    g_timeout_add_seconds (2, opened, NULL);
    g_main_loop_run (loop);
    g_main_loop_unref (loop);
    vortex_service_stop (service, path);
    return 0;
}
