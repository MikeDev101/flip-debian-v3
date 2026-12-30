/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The answers of the Vortex V3's modem to its packet data commands. No ModemManager in here: tested on the host. */
#ifndef VORTEX_PARSE_H
#define VORTEX_PARSE_H

#include <glib.h>

#define VORTEX_MTU 1500 /* the most the links carry (VCCCI_NET_MTU) */

/* +EIF: <interface>, ifup, <address type>, ... and +EIF: <interface>, ifdown, 0 */
/* +EIF: <id>, ifup|ifdown, <address type: 0 none, 1 IPv4, 2 IPv6, 3 both>[, <IPv4>][, <IPv6 link-local bytes>][, ...] */
#define VORTEX_EIF_REGEX "\\r\\n\\+EIF:\\s*(\\d+),\\s*if(up|down),\\s*(\\d+)([^\\r\\n]*)\\r\\n"
/* Reports nobody asked for. They arrive between a command and its answer, so they are taken out by name. Never an
 * interface that goes up or down: ModemManager looks at the regex added last first, and it would be gone. */
#define VORTEX_NOISE_REGEX "\\r\\n\\+(?:EIF:\\s*\\d+,\\s*+(?!if(?:up|down)\\b)|EWIFIPDNACT:|EIWLPL:|CEN1:|CEN2:|CIREPI:|CNEMS1:|CNEMIU:|EDRETRY:|EPDN:\\s*,)[^\\r\\n]*\\r\\n"

/* The modem wants the phone's word for an IMS bearer: +EIMSPDN: "notify",<id>,... (answered "confirm",<id>,0, as the
 * stock RIL does when no framework client takes bearer notifications) */
#define VORTEX_EIMSPDN_REGEX "\\r\\n\\+EIMSPDN:\\s*\"notify\",\\s*(\\d+)[^\\r\\n]*\\r\\n"
/* IMS reports, logged by name and first number only: some carry the subscriber's identities. They also come between a
 * command and its answer (seen inside +CIND's), so they are taken by family (EIMS*, ESIP*: new ones keep appearing, such as EIMSXUI) rather than one by one; a
 * query of one of them would be taken too, and nothing here sends one. +EIREG comes with "=". */
#define VORTEX_IMS_REGEX "\\r\\n\\+(CIREGU|CIREPH|EIMCFLAG|EIREG|EIMS[A-Z]*|ESIP[A-Z]*)[:=]\\s*\"?([A-Za-z]*)\"?,?\\s*(\\d*)[^\\r\\n]*\\r\\n"

/* Call progress (AT+ECPI=4294967295): +ECPI: <call>,<message>,<in-band tones>,<traffic channel>,<direction: 0 out, 1 in>,
 * <mode: 0 voice, 20 IMS voice, ...>[,"<number>",<type>,"<name>"[,<cause>]]. The messages seen on the phone for an
 * outgoing VoLTE call: 130 call numbered, 2 ringing, 132 answered, 6 connected, 133 ended (cause 16: normal).
 * Groups: 1 call, 2 message, 3 in-band tones, 4 direction, 5 number, 6 the caller's identity as the network
 * asserts it (VoLTE: its P-Asserted-Identity, such as "Name" <sip:+1555...@host>; stock: updateDisplayNameFromPau),
 * to the line's last quote: a name in it may be quoted. */
#define VORTEX_ECPI_REGEX "\\r\\n\\+ECPI:\\s*(\\d+),\\s*(\\d+),\\s*(\\d+),\\s*\\d+,\\s*(\\d+),\\s*\\d+(?:,\\s*\"([^\"\\r\\n]*)\"(?:,\\s*\\d*,\\s*\"([^\\r\\n]*)\")?)?[^\\r\\n]*\\r\\n"
/* An incoming call waits for the phone's approval before it rings (MTK, as stock's RIL: RmcCallControlUrcHandler
 * handleIncomingCallIndicationMessage): +EAIC: <call>,"<number>",<type>,<call mode>,<sequence>[,...]. Answered with
 * AT+EAIC=<0 allow, 1 refuse>,<call>,<sequence> (requestSetCallIndication); without it the modem lets the network time
 * out and the caller gets voicemail (seen on the phone, 2026-12-23). Groups: 1 call, 2 number, 3 sequence. */
/* A PDN's handover between the mobile network and Wi-Fi (stock WfcHandler.onPdnHandover): +EPDNHANDOVER: <PDN: 0 IMS>,
 * <stage: 0 begun, 1 done, -1 failed>,<...>,<RAN: 1 mobile, 2 Wi-Fi (above 3 taken as Wi-Fi, stock ImsService)>,<SIM>.
 * Groups: PDN, stage, RAN. */
/* a PDN's move between Wi-Fi and the mobile network, from the modem's network agent: <id>, ho, <cid>, <state 0 begin, 1 end>,
 * <success>, <from>, <to> (1 mobile, 2 Wi-Fi), <address type>[, <address>...] (stock libmtk-ril dumpPdnHoInfo) */
#define VORTEX_EIFHO_REGEX "\\r\\n\\+EIF:\\s*(\\d+),\\s*ho,\\s*(\\d+),\\s*(\\d+),\\s*(\\d+),\\s*(\\d+),\\s*(\\d+)[^\\r\\n]*\\r\\n"
/* the IMS manager's Wi-Fi calling state: 1 when IMS's connection came up over Wi-Fi, 0 when it went (volte_imsm_93) */
#define VORTEX_EWFC_REGEX "\\r\\n\\+EWFC:\\s*(\\d+)[^\\r\\n]*\\r\\n"
/* Wi-Fi's signal thresholds the modem wants to hear about (stock WifiPdnHandler.onWifiMonitoringThreshouldChanged):
 * +EWIFIRSSITHRCFG: <on>,<count>,<threshold dBm>...[,<SIM>]. Group: what follows the colon. */
#define VORTEX_EWIFIRSSITHRCFG_REGEX "\\r\\n\\+EWIFIRSSITHRCFG:\\s*([^\\r\\n]*)\\r\\n"
#define VORTEX_EPDNHANDOVER_REGEX "\\r\\n\\+EPDNHANDOVER:\\s*(\\d+),\\s*(-?\\d+),\\s*-?\\d+,\\s*(-?\\d+)[^\\r\\n]*\\r\\n"
/* Wi-Fi calling could not be set up (stock WfcHandler.onWfcPdnError): +EWOPDNERR: <count>,<cause>,<sub-cause>,<SIM>.
 * Groups: cause, sub-cause. */
#define VORTEX_EWOPDNERR_REGEX "\\r\\n\\+EWOPDNERR:\\s*\\d+,\\s*(\\d+),\\s*(\\d+)[^\\r\\n]*\\r\\n"
#define VORTEX_EAIC_REGEX "\\r\\n\\+EAIC:\\s*(\\d+),\\s*\"([^\"\\r\\n]*)\",\\s*\\d*,\\s*\\d*,\\s*(\\d+)[^\\r\\n]*\\r\\n"
/* The modem asks the phone to switch the speech path on or off: +ESPEECH: <on>,<network: 4 IMS, ...>,<...> */
#define VORTEX_ESPEECH_REGEX "\\r\\n\\+ESPEECH:\\s*(\\d+),\\s*(\\d+)[^\\r\\n]*\\r\\n"

/* Network service codes (USSD). Over IMS (stock RmcSuppServUssdDomainSelector, after AT+EIUSD=2,4,1,"","",0 at the
 * modem's start, without which the modem keeps them to itself): +EIUSD: <m>,<n>,"<text>","<language>",<error>,<SIP
 * cause>,<...>, the text as hexadecimal UTF-8 (seen on the phone). Groups: m, n, text, error. Over the circuit-switched
 * network (27.007): +CUSD: <type>[,"<text>"[,<DCS>]], the text in the character set of AT+CSCS (UCS2: hexadecimal
 * UTF-16). Groups: type, text. */
#define VORTEX_EIUSD_REGEX "\\r\\n\\+EIUSD:\\s*(\\d+),\\s*(\\d+),\\s*\"([^\"\\r\\n]*)\",\\s*\"[^\"\\r\\n]*\",\\s*(\\d+)[^\\r\\n]*\\r\\n"
#define VORTEX_CUSD_REGEX "\\r\\n\\+CUSD:\\s*(\\d+)(?:,\\s*\"([^\"\\r\\n]*)\")?[^\\r\\n]*\\r\\n"
#define VORTEX_USSD_TEXT_MAX 729 /* bytes of UTF-8 the interface shows (build/gui/service.c SERVICE_TEXT_MAX) */

/* A text or a delivery report for the phone itself: a header line and the PDU */
#define VORTEX_SMS_REGEX "\\r\\n\\+C(?:MT|DS):[^\\r\\n]*\\r\\n([0-9A-Fa-f]+)\\r\\n"

typedef struct {
    guint  cid;
    guint  mtu;
    gchar *dns[3]; /* NULL at the end */
} VortexContext;

/* The network appends .mncNNN.mccNNN.gprs to an APN and no more, and case does not count. */
gboolean vortex_apn_valid     (const gchar *apn);
/* The display name in an asserted identity ("Name" <sip:...>), NULL when it has none (only the address) */
gchar   *vortex_pau_name      (const gchar *pau);
/* The answer to the modem's location request for Wi-Fi calling (+EIMSGEO: <account>,<broadcast>,<latitude>,
 * <longitude>,<accuracy>,<SIM>; REQUEST is what follows the colon), as stock's WfcLocationHandler gives it with no
 * location of its own: the coordinates the modem sent (method "GPS" when it sent some, else "Network" with none), no
 * city or ZIP, state "Unknown", the country of MCC (the serving network's, else the SIM's; ISO, upper case), the Wi-Fi
 * MAC, then altitude and its three accuracies at 0 and stock's confidence 68. NULL for a request it cannot read. */
gchar   *vortex_geo_answer    (const gchar *request, guint mcc, const gchar *mac);
/* From a handover report: 1 IMS is now over Wi-Fi, 0 over the mobile network, -1 nothing settled (another PDN, a
 * handover begun or failed) */
gint     vortex_handover_wifi (guint pdn, gint stage, gint ran);
/* From +EWIFIRSSITHRCFG's fields: how many thresholds (at most MAX, into THRESHOLDS), 0 when monitoring is off, -1 for
 * fields it cannot read */
gint     vortex_rssi_thresholds (const gchar *fields, gint *thresholds, guint max);
/* How many of the thresholds RSSI is at or above: what changes when it crosses one (stock's per-threshold signal
 * strength requests, each answered when the Wi-Fi network crosses it) */
guint    vortex_rssi_band       (gint rssi, const gint *thresholds, guint count);
/* AT+CGCONTRDP: the active context of this APN. FALSE when there is none. */
gboolean vortex_parse_context (const gchar *reply, const gchar *apn, VortexContext *out);
void     vortex_context_clear (VortexContext *context);
/* AT+EPDN=<cid>,"ifst",0: the interface (its link is the number modulo 100) and IPv4 address of the context. */
gboolean vortex_parse_ifst    (const gchar *reply, guint cid, guint *interface, gchar **address);

typedef struct {
    guint  index;
    gchar *pdu;
} VortexStored;

/* The phone's keypad tones in a call (build/gui/call_tones.c, the protocol of flip-rild): AT+FLIPDTMF?,
 * AT+FLIPDTMFSTART=<call 1-32>,<digit> answered +FLIPDTMF: <handle>, AT+FLIPDTMFSTOP=<handle>. Not the modem's: the
 * plugin plays them with stock's AT+EVTS (RmcCallControlCommonRequestHandler requestDtmfStart/Stop). */
typedef enum {
    VORTEX_DTMF_NONE,       /* not one of these: for the modem */
    VORTEX_DTMF_QUERY,
    VORTEX_DTMF_START,      /* number: the call; digit */
    VORTEX_DTMF_STOP,       /* number: the handle */
    VORTEX_DTMF_INVALID,    /* one of these, malformed */
} VortexDtmf;
VortexDtmf vortex_dtmf_command (const gchar *command, guint *number, gchar *digit);

/* An +EIUSD report as the interface's USSD type (rild-ussd.h: 0 final, 1 the network wants an answer, 2 ended by the
 * network, 3 another client, 4 not supported, 5 timed out), as stock's convertUssiToUssdUrc: m 1 with n 0 or 2 final,
 * 1 an answer wanted, 4 refused (not supported; ended by the network when an error code came), 5 timed out; m 3 with
 * n 0 final; anything else not supported. */
gint       vortex_ussi_type    (guint m, guint n, guint error);
/* The text of a USSD report as the interface shows it: valid UTF-8, at most VORTEX_USSD_TEXT_MAX bytes (cut at a
 * character), control characters other than line breaks and tabs made spaces. Hexadecimal is decoded, as UTF-16 first
 * when UCS2 (the circuit-switched report in AT+CSCS="UCS2"), else as UTF-8 first; text that is not hexadecimal is taken
 * as it is. NULL when it is none of these. */
gchar     *vortex_ussd_text    (const gchar *text, gboolean ucs2);
/* The code for AT+CUSD in AT+CSCS="UCS2": hexadecimal UTF-16, NULL for a code that is not ASCII */
gchar     *vortex_ussd_ucs2    (const gchar *code);
/* Call settings, as flip-rild's AT+FLIPSS (build/tools/rild-ss.h) gives them to the interface, sent as stock's RIL sends
 * them (requestCallWaitingOperation, requestCallForwardOperation): the 22.030 service code through the modem's SS engine,
 * AT+ECUSD=1,1,"<code>", which takes it over IMS (Ut) or the circuit-switched network itself. Class 1 (voice) is the
 * basic service group 11.
 *   cw?                                   *#43#              -> +FLIPSS: cw,<0|1>
 *   cw,<0|1>                              *43*11# / #43*11#
 *   cf?<reason 0-3>                       *#<code>**11#      -> +FLIPSS: cf,<reason>,<status>,<class>,<time>,<number>
 *   cf,<action>,<reason>[,<number>[,<time>]]   action 0 off #, 1 on * (** with a number: stock's ACTIVATE to REGISTER),
 *                                         3 register **, 4 erase ##; reason 0 always 21, 1 busy 67, 2 no answer 61,
 *                                         3 unreachable 62, 4 all 002, 5 all conditional 004 (4 and 5 not in a query)
 * VORTEX_SS_NONE: not AT+FLIPSS; VORTEX_SS_INVALID: one, malformed. */
typedef enum { VORTEX_SS_NONE, VORTEX_SS_INVALID, VORTEX_SS_CW_QUERY, VORTEX_SS_CW_SET, VORTEX_SS_CF_QUERY, VORTEX_SS_CF_SET } VortexSs;
VortexSs   vortex_ss_command   (const gchar *command, gchar **at, guint *reason);
/* The modem's answer to a query (its +CCWA: or +CCFC: lines, numbers plain or in hexadecimal UCS2) as the interface's
 * +FLIPSS lines; NULL for an answer that cannot be read. Call waiting is on when a line is on for voice (class 1, or
 * all). A forwarding answer without lines is an empty list: off. */
gchar     *vortex_ss_answer    (VortexSs kind, guint reason, const gchar *reply);

/* The SIM files the voicemail number and the phone's own number are read from, as flip-rild's AT+FLIPSIMREAD
 * (build/tools/rild-sim-read.h) gives them: <file>,meta | <file>,data,<length> | <file>,record,<index>,<length>, for
 * EF 6F16 6F38 (binary) and 6F17 6F40 6FC7 6FC9 (records), on the paths stock's file handlers use. The modem's
 * AT+CRSM does the read. FALSE: not one of those. */
typedef struct { guint file, command, p1, p2, p3; } VortexSimRead;
gboolean   vortex_simread_parse   (const gchar *argument, VortexSimRead *read);
gchar     *vortex_simread_command (const VortexSimRead *read, guint application);
/* +CRSM: <sw1>,<sw2>[,"<hex>"]: FALSE when it is not one. A USIM's answer to GET RESPONSE (an FCP template, 62...) is
 * given as the 2G SIM's 15 bytes (51.011 9.2.1), which is what stock's RIL hands its file handlers and sim_reader reads:
 * size, file identifier, type 04 (EF), structure (0 transparent, 1 linear fixed, 3 cyclic), record length. */
gboolean   vortex_crsm_reply      (const gchar *reply, gboolean meta, guint *sw1, guint *sw2, gchar **hex);
/* A GET RESPONSE that is an FCP template: the card is a USIM */
gboolean   vortex_crsm_is_fcp     (const gchar *hex);

/* AT+CMGL: the texts it lists (VortexStored) */
GPtrArray *vortex_parse_stored (const gchar *reply);
/* A text of class 2 belongs on the SIM, where it stays. */
gboolean   vortex_pdu_for_sim  (const gchar *pdu);

#endif
