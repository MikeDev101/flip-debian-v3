/* vortex-service.c with a modem that test-vortex-texts.py plays. Its lines on stdout: "run TIMEOUT COMMAND", "saved 0|1".
 * Lines it takes: "answer FINAL|LINE|LINE..." for the oldest command, "save PDU", "announce", call progress as
 * "progress CALL MESSAGE INBAND DIRECTION [NUMBER]", "reset", "ims REGISTERED EXT", "wifi 0|1", "wifi-failed",
 * "expected", "unexpected" and "refused"; the end stops it. */
#include "../modemmanager/vortex-service.h"

#include <gio/gunixinputstream.h>
#include <stdio.h>
#include <string.h>

static GQueue waiting = G_QUEUE_INIT;

static void
run (gpointer unused, const gchar *command, guint timeout_s, VortexRequest *request)
{
    (void) unused;
    g_queue_push_tail (&waiting, request);
    printf ("run %u %s\n", timeout_s, command);
}

static void
order (GDataInputStream *in, GAsyncResult *res, gpointer loop)
{
    g_autofree gchar *line = g_data_input_stream_read_line_finish (in, res, NULL, NULL);

    if (!line) {
        g_main_loop_quit (loop);
        return;
    }
    if (g_str_has_prefix (line, "answer ")) {
        gchar *rest = strchr (line, '|');

        if (rest) {
            *rest++ = '\0';
            g_strdelimit (rest, "|", '\n');
        }
        vortex_request_answer (g_queue_pop_head (&waiting), rest, line + 7);
    } else if (g_str_has_prefix (line, "save "))
        printf ("saved %d\n", vortex_spool_save (line + 5));
    else if (g_str_equal (line, "announce"))
        vortex_spool_announce ();
    else if (g_str_has_prefix (line, "progress ")) {
        guint call, message, inband, direction;
        gchar number[64] = "", name[64] = "";

        /* "progress <call> <message> <inband> <direction> [number [name, the rest of the line]]" */
        if (sscanf (line + 9, "%u %u %u %u %63s %63[^\n]", &call, &message, &inband, &direction, number, name) >= 4)
            vortex_calls_progress (call, message, inband, direction, number, name);
        puts ("progressed");
    } else if (g_str_has_prefix (line, "ims ")) {
        guint registered;
        gint  ext;

        if (sscanf (line + 4, "%u %d", &registered, &ext) == 2)
            vortex_ims_registration (registered, ext);
        puts ("progressed");
    } else if (g_str_equal (line, "wifi 0") || g_str_equal (line, "wifi 1")) {
        vortex_ims_over_wifi (line[5] == '1');
        puts ("progressed");
    } else if (g_str_equal (line, "wifi-failed")) {
        vortex_wifi_calling_failed ();
        puts ("progressed");
    } else if (g_str_equal (line, "expected") || g_str_equal (line, "unexpected")) {
        vortex_ims_expected (g_str_equal (line, "expected"));
        puts ("progressed");
    } else if (g_str_equal (line, "moving")) {
        vortex_ims_moving ();
        puts ("progressed");
    } else if (g_str_equal (line, "handover 0") || g_str_equal (line, "handover 1")) {
        vortex_ims_handover (line[9] == '1');
        puts ("progressed");
    } else if (g_str_equal (line, "refused")) {
        vortex_ims_refused ();
        puts ("progressed");
    } else if (g_str_equal (line, "reset")) {
        vortex_calls_reset ();
        puts ("progressed");
    }
    g_data_input_stream_read_line_async (in, G_PRIORITY_DEFAULT, NULL, (GAsyncReadyCallback) order, loop);
}

int
main (int argc, char **argv)
{
    g_autoptr(GMainLoop) loop = g_main_loop_new (NULL, FALSE);
    g_autoptr(GInputStream) stdin_stream = g_unix_input_stream_new (0, FALSE);
    g_autoptr(GDataInputStream) in = g_data_input_stream_new (stdin_stream);
    g_autoptr(GError) error = NULL;
    GSocketService *service;

    setvbuf (stdout, NULL, _IOLBF, 0);
    if (argc != 2 || !(service = vortex_service_start (argv[1], run, NULL, &error))) {
        fprintf (stderr, "%s\n", error ? error->message : "usage");
        return 1;
    }
    g_data_input_stream_read_line_async (in, G_PRIORITY_DEFAULT, NULL, (GAsyncReadyCallback) order, loop);
    puts ("ready");
    g_main_loop_run (loop);
    vortex_service_stop (service, argv[1]);
    return 0;
}
