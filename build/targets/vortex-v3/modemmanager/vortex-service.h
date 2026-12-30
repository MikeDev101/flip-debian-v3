/* SPDX-License-Identifier: GPL-2.0-or-later */
/* What the phone's own programs need of the modem: the socket their commands arrive on (the protocol of flip-modemd),
 * the spool that texts are saved in, and the request to take them from it. No ModemManager in here: tested on the host. */
#ifndef VORTEX_SERVICE_H
#define VORTEX_SERVICE_H

#include <gio/gio.h>

/* There while the SIM waits for its PIN or PUK: flip-mm-status tells the interface */
#ifndef VORTEX_SIM_LOCKED
#define VORTEX_SIM_LOCKED "/run/vortex-modem/sim-locked"
#endif

typedef struct _VortexRequest VortexRequest;
/* One command for the modem. It is answered once with vortex_request_answer, now or later. */
typedef void (*VortexRun) (gpointer user_data, const gchar *command, guint timeout_s, VortexRequest *request);

/* Clients send one line and get the answer's lines, the last of which is final. NULL and error: not listening.
 * The SIM's codes come as flip-rild takes them (build/tools/rild-simpin.h) and are sent as the modem wants them:
 *   AT+FLIPPIN=<pin>   AT+FLIPPUK=<puk>,<new pin>   AT+FLIPPINCHANGE=<old>,<new>   AT+FLIPPINLOCK=<0|1>,<pin>   AT+FLIPPINLOCK?
 * Everything else goes to the modem as it is. */
GSocketService *vortex_service_start (const gchar *path, VortexRun run, gpointer user_data, GError **error);
void            vortex_service_stop  (GSocketService *service, const gchar *path);
/* ANSWER: the lines before the final one, or NULL. */
void            vortex_request_answer (VortexRequest *request, const gchar *answer, const gchar *final);

/* TRUE: the text is on flash and the network may hear so. */
gboolean vortex_spool_save     (const gchar *pdu);
/* The message store takes what is in the spool (flip-sms-event). It is asked again while flip-hookd does not answer. */
void     vortex_spool_announce (void);

/* The interface's call list, as flip-rild publishes it: the snapshot (VORTEX_CALLS: this process's pid, then one
 * "+FLIPCALL: <state>,<direction>,<index>,\"<number>\"" line per call with 27.007's +CLCC states, or "+FLIPCALL: idle"),
 * the journal's "+FLIPCALLID: <index>,<identity>" and "+FLIPCALL" records, and the call-audio owner (flip-call-event)
 * run on every change. Kept from the modem's call progress (+ECPI): MESSAGE 0 incoming, 130 dialling, 2 the other end
 * rings (INBAND 0: the phone plays the ringback itself), 132 and 6 active, 131 held, 133 ended; others change nothing.
 * The commands that name a call by its identity (AT+FLIPEND=, AT+FLIPANSWER=, AT+FLIPHOLD=, AT+FLIPRESUME=) are
 * answered "ERROR call ended" once it has left the list. */
void vortex_calls_progress (guint index, guint message, guint inband, guint direction, const gchar *number,
                            const gchar *name);
/* IMS registration from +CIREG/+CIREGU: REGISTERED 1 and EXT the 27.007 extended information (bit 0: voice over RTP;
 * -1 when the modem gave none). Published as /run/flip-device/volte (1: calls go over IMS on LTE) for the status bar. */
void vortex_ims_registration (guint registered, gint ext);
void vortex_ims_expected (gboolean expected);
/* The radio goes off or on: calls registered now move to Wi-Fi or back; a handover of the IMS connection begins or ends */
void vortex_ims_moving (void);
void vortex_ims_handover (gboolean under_way);
void vortex_ims_refused (void);
/* IMS's connection over Wi-Fi (1) or not (+EWFC, a handover). With calls registered it is /run/flip-device/vowifi, for the
 * status bar and Settings' HD Calling row; vortex_wifi_calling_failed: the modem could not set Wi-Fi calling up
 * (wifi-calling-problem, "Problem" until Wi-Fi calling is on or the switch moves) */
void vortex_ims_over_wifi (gboolean wifi);
/* As last told in this run of the modem (none: not over Wi-Fi), when ModemManager starts */
void vortex_ims_over_wifi_known (void);
void vortex_roaming (gboolean roaming);
void vortex_ims_known (void);
void vortex_wifi_calling_failed (void);
/* Network service codes (USSD), as flip-rild gives them to the interface: AT+FLIPUSSD=<code or answer>, AT+FLIPUSSD=
 * (cancel) and AT+FLIPUSSD? on the command socket; vortex_ussd_received for each answer of the network (TYPE as
 * build/tools/rild-ussd.h, TEXT as the interface shows it, IMS: it came over IMS), published as the journal's
 * "+FLIPUSSD: <type>,<bytes>" with the text in /run/flip/ussd (root and the group radio). VORTEX_USSI_ON: the modem's
 * USSD reports over IMS, which it keeps to itself until told (stock's RmcSSHandler at its start). */
#define VORTEX_USSI_ON "AT+EIUSD=2,4,1,\"\",\"\",0"
void vortex_ussd_received (gint type, const gchar *text, gboolean ims);
/* A new modem, or none: every call it had is over, and a new run of identities begins */
void vortex_calls_reset    (void);

#endif
