/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "vortex-parse.h"

#include <gio/gio.h>
#include <stdio.h>
#include <string.h>

#include "../../../../tools/telephony/nitz/mcc_iso.h"   /* the stock MccTable */

static gboolean
is_ipv4 (const gchar *s)
{
    g_autoptr(GInetAddress) a = s ? g_inet_address_new_from_string (s) : NULL;

    return a && g_inet_address_get_family (a) == G_SOCKET_FAMILY_IPV4 && !g_inet_address_get_is_any (a);
}

gboolean
vortex_apn_valid (const gchar *apn)
{
    /* it goes into a quoted AT string */
    return apn && g_regex_match_simple ("^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,98}[A-Za-z0-9])?$", apn, G_REGEX_DOLLAR_ENDONLY, 0);
}

/* The answer lines that start with this tag, each split into its unquoted fields. */
static GPtrArray *
answer_lines (const gchar *reply, const gchar *tag)
{
    GPtrArray     *lines = g_ptr_array_new_with_free_func ((GDestroyNotify) g_strfreev);
    g_auto(GStrv)  all = g_strsplit_set (reply ? reply : "", "\r\n", -1);
    guint          i, j;

    for (i = 0; all[i]; i++) {
        gchar **fields;

        if (!g_str_has_prefix (all[i], tag))
            continue;
        fields = g_strsplit (all[i] + strlen (tag), ",", -1);
        for (j = 0; fields[j]; j++) {
            gsize len;

            g_strstrip (fields[j]);
            len = strlen (fields[j]);
            if (len >= 2 && fields[j][0] == '"' && fields[j][len - 1] == '"') {
                fields[j][len - 1] = '\0';
                memmove (fields[j], fields[j] + 1, len - 1);
            }
        }
        g_ptr_array_add (lines, fields);
    }
    return lines;
}

static gboolean
to_uint (const gchar *s, guint max, guint *out)
{
    guint64 v;

    if (!g_ascii_string_to_unsigned (s, 10, 0, max, &v, NULL))
        return FALSE;
    *out = (guint) v;
    return TRUE;
}

gboolean
vortex_parse_context (const gchar *reply, const gchar *apn, VortexContext *out)
{
    g_autoptr(GPtrArray) lines = answer_lines (reply, "+CGCONTRDP:");
    g_autofree gchar    *wanted = g_ascii_strdown (apn, -1);
    guint                i, j, n;

    for (i = 0; i < lines->len; i++) {
        /* cid, bearer, APN, address and mask, gateway, DNS 1, DNS 2, P-CSCF 1, P-CSCF 2, IM CN, LIPA, IPv4 MTU */
        gchar            **f = g_ptr_array_index (lines, i);
        g_autofree gchar  *has = NULL;
        gsize              len = strlen (wanted);

        if (g_strv_length (f) < 7 || !to_uint (f[0], 255, &out->cid))
            continue;
        has = g_ascii_strdown (f[2], -1);
        if (!g_str_has_prefix (has, wanted) || (has[len] != '\0' && !g_str_has_prefix (has + len, ".mnc")))
            continue;
        out->mtu = VORTEX_MTU;
        if (g_strv_length (f) > 11 && to_uint (f[11], G_MAXUINT16, &n) && n >= 576 && n < VORTEX_MTU)
            out->mtu = n;
        for (j = 5, n = 0; j < 7; j++) {
            if (is_ipv4 (f[j]))
                out->dns[n++] = g_strdup (f[j]);
        }
        out->dns[n] = NULL;
        return TRUE;
    }
    return FALSE;
}

void
vortex_context_clear (VortexContext *context)
{
    g_clear_pointer (&context->dns[0], g_free);
    g_clear_pointer (&context->dns[1], g_free);
}

gboolean
vortex_parse_ifst (const gchar *reply, guint cid, guint *interface, gchar **address)
{
    g_autoptr(GPtrArray) lines = answer_lines (reply, "+EPDN:");
    guint                i, n;

    for (i = 0; i < lines->len; i++) {
        /* the first time: cid, new, RAT, interface, MTU, address type, address
         * after that:     cid, update, interface, address type, address */
        gchar **f = g_ptr_array_index (lines, i);
        guint   len = g_strv_length (f);
        guint   at, addr;

        if (len < 5 || !to_uint (f[0], 255, &n) || n != cid)
            continue;
        if (g_str_equal (f[1], "new"))
            at = 3, addr = 6;
        else if (g_str_equal (f[1], "update"))
            at = 2, addr = 4;
        else
            continue;
        if (addr >= len || !to_uint (f[at], G_MAXUINT16, interface) || !is_ipv4 (f[addr]))
            continue;
        *address = g_strdup (f[addr]);
        return TRUE;
    }
    return FALSE;
}

static void
stored_free (VortexStored *stored)
{
    g_free (stored->pdu);
    g_free (stored);
}

GPtrArray *
vortex_parse_stored (const gchar *reply)
{
    GPtrArray             *texts = g_ptr_array_new_with_free_func ((GDestroyNotify) stored_free);
    g_autoptr(GRegex)      r = g_regex_new ("\\+CMGL:\\s*(\\d+)\\s*,[^\\r\\n]*\\r\\n([0-9A-Fa-f]+)(?=\\r|$)", G_REGEX_RAW, 0, NULL);
    g_autoptr(GMatchInfo)  match = NULL;

    for (g_regex_match (r, reply ? reply : "", 0, &match); g_match_info_matches (match); g_match_info_next (match, NULL)) {
        g_autofree gchar *index = g_match_info_fetch (match, 1);
        VortexStored     *stored;
        guint             n;

        if (!to_uint (index, G_MAXUINT16, &n))
            continue;
        stored = g_new (VortexStored, 1);
        stored->index = n;
        stored->pdu = g_match_info_fetch (match, 2);
        g_ptr_array_add (texts, stored);
    }
    return texts;
}

/* The octet at this place of the PDU, or -1 past its end */
static gint
octet (const gchar *pdu, gsize at)
{
    if (strlen (pdu) < 2 * at + 2 || !g_ascii_isxdigit (pdu[2 * at]) || !g_ascii_isxdigit (pdu[2 * at + 1]))
        return -1;
    return g_ascii_xdigit_value (pdu[2 * at]) << 4 | g_ascii_xdigit_value (pdu[2 * at + 1]);
}

gboolean
vortex_pdu_for_sim (const gchar *pdu)
{
    /* 23.040 SMS-DELIVER: service centre, first octet, sender's digits and type, sender, protocol, coding scheme */
    gint  centre = octet (pdu, 0), digits, dcs;
    gsize at;

    if (centre < 0 || (digits = octet (pdu, centre + 2)) < 0)
        return FALSE;
    at = centre + 4 + (digits + 1) / 2 + 1;
    dcs = octet (pdu, at);
    if (dcs < 0)
        return FALSE;
    /* 23.038: a class is there in 00x1xxxx, 01x1xxxx and 1111xxxx */
    return ((dcs & 0x90) == 0x10 || (dcs & 0xf0) == 0xf0) && (dcs & 3) == 2;
}

gchar *
vortex_pau_name (const gchar *pau)
{
    const gchar *open = pau ? strchr (pau, '<') : NULL;
    g_autofree gchar *name = NULL;
    GString     *kept;

    if (!open)          /* a bare address (sip:..., tel:...) or nothing: no name */
        return NULL;
    name = g_strndup (pau, (gsize) (open - pau));
    kept = g_string_new (NULL);
    for (const gchar *c = name; *c; c++)      /* its quotes and escapes go; nothing that would break a line stays */
        if (*c != '"' && *c != '\\' && (guchar) *c >= 0x20)
            g_string_append_c (kept, *c);
    g_strstrip (kept->str);
    if (!kept->str[0] || !g_utf8_validate (kept->str, -1, NULL)) {
        g_string_free (kept, TRUE);
        return NULL;
    }
    return g_string_free (kept, FALSE);
}

gchar *
vortex_geo_answer (const gchar *request, guint mcc, const gchar *mac)
{
    guint        account, broadcast;
    gchar        latitude[32], longitude[32], accuracy[32];
    gchar        country[3] = "";
    gboolean     located;

    if (!request || sscanf (request, " %u , %u , %31[-0-9.] , %31[-0-9.] , %31[-0-9.]", &account, &broadcast, latitude,
                            longitude, accuracy) != 5)
        return NULL;
    for (gsize i = 0; i < G_N_ELEMENTS (mcc_iso); i++)
        if (mcc_iso[i].mcc == mcc) {
            country[0] = g_ascii_toupper (mcc_iso[i].iso[0]); country[1] = g_ascii_toupper (mcc_iso[i].iso[1]);
            break;
        }
    located = g_ascii_strtod (latitude, NULL) != 0 || g_ascii_strtod (longitude, NULL) != 0 ||
              g_ascii_strtod (accuracy, NULL) != 0;
    if (!mac || strlen (mac) != 17 || strspn (mac, "0123456789abcdefABCDEF:") != 17)
        mac = "";
    return g_strdup_printf ("+EIMSGEO=%u,%u,%s,%s,%s,\"%s\",\"\",\"Unknown\",\"\",\"%s\",\"%s\",0,0,0,0,68", account, broadcast,
                            latitude, longitude, accuracy, located ? "GPS" : "Network", country, mac);
}

gint
vortex_handover_wifi (guint pdn, gint stage, gint ran)
{
    if (pdn != 0 || stage != 1)
        return -1;
    return ran == 2 || ran > 3 ? 1 : ran == 1 || ran == 3 ? 0 : -1;
}

gint
vortex_rssi_thresholds (const gchar *fields, gint *thresholds, guint max)
{
    g_auto(GStrv) word = g_strsplit (fields ? fields : "", ",", -1);
    guint         n = g_strv_length (word), count, i;
    gint64        value;

    for (i = 0; i < n; i++)
        g_strstrip (word[i]);
    if (n < 1 || !g_ascii_string_to_signed (word[0], 10, 0, 1, &value, NULL))
        return -1;
    if (value == 0)
        return 0;
    if (n < 2 || !g_ascii_string_to_signed (word[1], 10, 1, max, &value, NULL) || n < 2 + (guint) value)
        return -1;
    count = (guint) value;
    for (i = 0; i < count; i++) {
        if (!g_ascii_string_to_signed (word[2 + i], 10, -127, 0, &value, NULL))
            return -1;
        thresholds[i] = (gint) value;
    }
    return (gint) count;
}

guint
vortex_rssi_band (gint rssi, const gint *thresholds, guint count)
{
    guint i, band = 0;

    for (i = 0; i < count; i++)
        band += rssi >= thresholds[i];
    return band;
}

VortexDtmf
vortex_dtmf_command (const gchar *command, guint *number, gchar *digit)
{
    g_autofree gchar *text = g_strstrip (g_strdup (command ? command : ""));
    const gchar      *rest;
    gchar            *end;
    guint64           value;

    if (g_ascii_strncasecmp (text, "AT+FLIPDTMF", 11) != 0)
        return VORTEX_DTMF_NONE;
    rest = text + 11;
    if (g_str_equal (rest, "?"))
        return VORTEX_DTMF_QUERY;
    if (g_ascii_strncasecmp (rest, "START=", 6) == 0) {
        rest += 6;
        if (!g_ascii_isdigit (*rest))
            return VORTEX_DTMF_INVALID;
        value = g_ascii_strtoull (rest, &end, 10);
        if (value < 1 || value > 32 || end[0] != ',' || !end[1] || end[2] || !strchr ("0123456789*#ABCD", end[1]))
            return VORTEX_DTMF_INVALID;
        *number = (guint) value;
        *digit = end[1];
        return VORTEX_DTMF_START;
    }
    if (g_ascii_strncasecmp (rest, "STOP=", 5) == 0) {
        rest += 5;
        if (!g_ascii_isdigit (*rest))
            return VORTEX_DTMF_INVALID;
        value = g_ascii_strtoull (rest, &end, 10);
        if (value < 1 || value > G_MAXINT || *end)
            return VORTEX_DTMF_INVALID;
        *number = (guint) value;
        return VORTEX_DTMF_STOP;
    }
    return VORTEX_DTMF_INVALID;
}

gint
vortex_ussi_type (guint m, guint n, guint error)
{
    if (m == 3)
        return n == 0 ? 0 : 4;
    if (m != 1)
        return 4;
    switch (n) {
    case 0:
    case 2:  return 0;
    case 1:  return 1;
    case 4:  return error ? 2 : 4;
    case 5:  return 5;
    default: return 4;
    }
}

static gchar *
ussd_decoded (const guint8 *bytes, gsize length, gboolean ucs2)
{
    if (ucs2)
        return length % 2 ? NULL : g_convert ((const gchar *) bytes, (gssize) length, "UTF-8", "UTF-16BE", NULL, NULL, NULL);
    return g_utf8_validate ((const gchar *) bytes, (gssize) length, NULL) && !memchr (bytes, 0, length) ?
           g_strndup ((const gchar *) bytes, length) : NULL;
}

gchar *
vortex_ussd_text (const gchar *text, gboolean ucs2)
{
    gsize             length = text ? strlen (text) : 0, i;
    g_autofree guint8 *bytes = NULL;
    gchar            *out = NULL, *end;

    if (!text)
        return NULL;
    if (length && length % 2 == 0 && strspn (text, "0123456789ABCDEFabcdef") == length) {
        bytes = g_malloc (length / 2);
        for (i = 0; i < length / 2; i++)
            bytes[i] = (guint8) (g_ascii_xdigit_value (text[2 * i]) << 4 | g_ascii_xdigit_value (text[2 * i + 1]));
        out = ussd_decoded (bytes, length / 2, ucs2);
        if (!out)
            out = ussd_decoded (bytes, length / 2, !ucs2);
    } else if (g_utf8_validate (text, -1, NULL))
        out = g_strdup (text);
    if (!out)
        return NULL;
    for (i = 0; out[i]; i++) {
        if (((guchar) out[i] < 0x20 && !strchr ("\r\n\t", out[i])) || out[i] == 0x7f)
            out[i] = ' ';
    }
    if (strlen (out) > VORTEX_USSD_TEXT_MAX) {
        end = out + VORTEX_USSD_TEXT_MAX;
        while (end > out && ((guchar) *end & 0xc0) == 0x80)
            end--;
        *end = '\0';
    }
    return out;
}

gchar *
vortex_ussd_ucs2 (const gchar *code)
{
    GString *hex;

    if (!code)
        return NULL;
    hex = g_string_new (NULL);
    for (; *code; code++) {
        if ((guchar) *code >= 0x80) {
            g_string_free (hex, TRUE);
            return NULL;
        }
        g_string_append_printf (hex, "00%02X", (guchar) *code);
    }
    return g_string_free (hex, FALSE);
}

static gboolean
ss_number (const gchar *s)
{
    gsize n = s ? strlen (s) : 0;

    return n && n <= 40 && strspn (s, "+0123456789") == n && !strchr (s + 1, '+');
}

VortexSs
vortex_ss_command (const gchar *command, gchar **at, guint *reason)
{
    static const gchar *const codes[] = { "21", "67", "61", "62", "002", "004" };
    static const gchar *const actions[] = { "#", "*", NULL, "**", "##" };
    g_auto(GStrv) fields = NULL;
    const gchar  *argument;
    guint64       action, why, seconds = 0;
    gsize         count;

    if (!command || !g_str_has_prefix (command, "AT+FLIPSS="))
        return VORTEX_SS_NONE;
    argument = command + strlen ("AT+FLIPSS=");
    *reason = 0;
    if (g_str_equal (argument, "cw?")) {
        *at = g_strdup ("AT+ECUSD=1,1,\"*#43#\"");
        return VORTEX_SS_CW_QUERY;
    }
    if (g_str_equal (argument, "cw,0") || g_str_equal (argument, "cw,1")) {
        *at = g_strdup_printf ("AT+ECUSD=1,1,\"%s43*11#\"", argument[3] == '1' ? "*" : "#");
        return VORTEX_SS_CW_SET;
    }
    if (g_str_has_prefix (argument, "cf?")) {
        if (!g_ascii_string_to_unsigned (argument + 3, 10, 0, 3, &why, NULL))
            return VORTEX_SS_INVALID;
        *reason = (guint) why;
        *at = g_strdup_printf ("AT+ECUSD=1,1,\"*#%s**11#\"", codes[why]);
        return VORTEX_SS_CF_QUERY;
    }
    if (!g_str_has_prefix (argument, "cf,"))
        return VORTEX_SS_INVALID;
    fields = g_strsplit (argument + 3, ",", -1);
    count = g_strv_length (fields);
    if (count < 2 || count > 4 ||
        !g_ascii_string_to_unsigned (fields[0], 10, 0, 4, &action, NULL) || !actions[action] ||
        !g_ascii_string_to_unsigned (fields[1], 10, 0, 5, &why, NULL) ||
        (count >= 3 && !ss_number (fields[2])) ||
        (count == 4 && (why != 2 || !g_ascii_string_to_unsigned (fields[3], 10, 5, 30, &seconds, NULL) || seconds % 5)) ||
        ((action == 1 || action == 3) && count < 3) || ((action == 0 || action == 4) && count > 2))
        return VORTEX_SS_INVALID;
    *reason = (guint) why;
    if (action == 1 && count >= 3)
        action = 3;
    if (count == 2)
        *at = g_strdup_printf ("AT+ECUSD=1,1,\"%s%s**11#\"", actions[action], codes[why]);
    else if (count == 3)
        *at = g_strdup_printf ("AT+ECUSD=1,1,\"%s%s*%s*11#\"", actions[action], codes[why], fields[2]);
    else
        *at = g_strdup_printf ("AT+ECUSD=1,1,\"%s%s*%s*11*%u#\"", actions[action], codes[why], fields[2], (guint) seconds);
    return VORTEX_SS_CF_SET;
}

/* A number in a +CCFC answer: as it is, or hexadecimal UCS2 (AT+CSCS="UCS2"); "" when it is neither */
static gchar *
ss_answer_number (const gchar *field)
{
    g_autofree gchar *decoded = vortex_ussd_text (field, TRUE);

    if (ss_number (field))
        return g_strdup (field);
    return g_strdup (decoded && ss_number (decoded) ? decoded : "");
}

gchar *
vortex_ss_answer (VortexSs kind, guint reason, const gchar *reply)
{
    g_autoptr(GPtrArray) lines = NULL;
    GString             *out;
    gboolean             waiting = FALSE;
    guint                i, status, service;

    if (kind == VORTEX_SS_CW_SET || kind == VORTEX_SS_CF_SET)
        return g_strdup ("");
    if (kind != VORTEX_SS_CW_QUERY && kind != VORTEX_SS_CF_QUERY)
        return NULL;
    lines = answer_lines (reply, kind == VORTEX_SS_CW_QUERY ? "+CCWA:" : "+CCFC:");
    out = g_string_new (NULL);
    for (i = 0; i < lines->len; i++) {
        gchar **f = g_ptr_array_index (lines, i);
        guint   n = g_strv_length (f), seconds = 0;

        if (n < 1 || !to_uint (f[0], 1, &status) || (n >= 2 && !to_uint (f[1], 255, &service))) {
            g_string_free (out, TRUE);
            return NULL;
        }
        if (n < 2)
            service = 0;    /* status alone: for every class (27.007) */
        if (kind == VORTEX_SS_CW_QUERY) {
            waiting |= status == 1 && (service == 0 || (service & 1));
            continue;
        }
        if (n >= 7 && *f[6] && !to_uint (f[6], 30, &seconds)) {
            g_string_free (out, TRUE);
            return NULL;
        }
        {
            g_autofree gchar *number = n >= 3 ? ss_answer_number (f[2]) : g_strdup ("");

            g_string_append_printf (out, "+FLIPSS: cf,%u,%u,%u,%u,%s\n", reason, status, service, seconds, number);
        }
    }
    if (kind == VORTEX_SS_CW_QUERY)
        g_string_append_printf (out, "+FLIPSS: cw,%d\n", waiting);
    return g_string_free (out, FALSE);
}

gboolean
vortex_simread_parse (const gchar *argument, VortexSimRead *read)
{
    g_auto(GStrv) f = NULL;
    guint64       file, a = 0, b = 0;
    gboolean      binary;
    guint         n;

    if (!argument || strlen (argument) < 6 || strspn (argument, "0123456789ABCDEF") != 4 || argument[4] != ',')
        return FALSE;
    f = g_strsplit (argument, ",", -1);
    n = g_strv_length (f);
    file = g_ascii_strtoull (f[0], NULL, 16);
    binary = file == 0x6f16 || file == 0x6f38;
    if (!binary && file != 0x6f17 && file != 0x6f40 && file != 0x6fc7 && file != 0x6fc9)
        return FALSE;
    *read = (VortexSimRead) { .file = (guint) file };
    if (n == 2 && g_str_equal (f[1], "meta")) {
        read->command = 192;
        return TRUE;
    }
    if (binary && n == 3 && g_str_equal (f[1], "data") && g_ascii_string_to_unsigned (f[2], 10, 1, 255, &a, NULL)) {
        read->command = 176;
        read->p3 = (guint) a;
        return TRUE;
    }
    if (!binary && n == 4 && g_str_equal (f[1], "record") && g_ascii_string_to_unsigned (f[2], 10, 1, 255, &a, NULL) &&
        g_ascii_string_to_unsigned (f[3], 10, 1, 255, &b, NULL)) {
        *read = (VortexSimRead) { .file = (guint) file, .command = 178, .p1 = (guint) a, .p2 = 4, .p3 = (guint) b };
        return TRUE;
    }
    return FALSE;
}

gchar *
vortex_simread_command (const VortexSimRead *read, guint application)
{
    /* as rild-sim-read.h's sim_io_path: CPHS in DF GSM even on a USIM; MSISDN in DF TELECOM on a SIM */
    const gchar *path = read->file == 0x6f16 || read->file == 0x6f17 ? "3F007F20" :
                        application == 2 ? "3F007FFF" : read->file == 0x6f40 ? "3F007F10" : "3F007F20";

    return g_strdup_printf ("AT+CRSM=%u,%u,%u,%u,%u,,\"%s\"", read->command, read->file, read->p1, read->p2, read->p3, path);
}

gboolean
vortex_crsm_is_fcp (const gchar *hex)
{
    return hex && g_ascii_strncasecmp (hex, "62", 2) == 0;
}

/* The 2G header of an FCP template (TS 102 221 11.1.1.3), or NULL when it holds no EF descriptor */
static gchar *
fcp_header (const guint8 *fcp, gsize length)
{
    guint  structure = 255, record = 0, size = 0, id = 0, i;
    gsize  at = 2;

    if (length < 2 || fcp[0] != 0x62 || fcp[1] > length - 2)
        return NULL;
    length = (gsize) fcp[1] + 2;
    while (at + 2 <= length) {
        guint tag = fcp[at], n = fcp[at + 1];
        const guint8 *v = fcp + at + 2;

        if (at + 2 + n > length)
            return NULL;
        if (tag == 0x82 && n >= 2) {
            switch (v[0] & 0x07) {
            case 1: structure = 0; break;
            case 2: structure = 1; break;
            case 6: structure = 3; break;
            default: return NULL;   /* a DF, or not an EF we read */
            }
            if (structure && n >= 5) {
                record = (guint) v[2] << 8 | v[3];
                if (record > 255 || !record)
                    return NULL;
                if (!size)
                    size = record * v[4];
            }
        } else if (tag == 0x83 && n == 2)
            id = (guint) v[0] << 8 | v[1];
        else if (tag == 0x80 && n >= 2)
            size = (guint) v[n - 2] << 8 | v[n - 1];
        at += 2 + n;
    }
    if (structure == 255 || size > 0xffff)
        return NULL;
    {
        guint8 h[15] = { 0, 0, size >> 8, size & 0xff, id >> 8, id & 0xff, 4, 0, 0, 0, 0, 0, 2, structure, record };
        GString *out = g_string_new (NULL);

        for (i = 0; i < sizeof h; i++)
            g_string_append_printf (out, "%02X", h[i]);
        return g_string_free (out, FALSE);
    }
}

gboolean
vortex_crsm_reply (const gchar *reply, gboolean meta, guint *sw1, guint *sw2, gchar **hex)
{
    g_autoptr(GPtrArray) lines = answer_lines (reply, "+CRSM:");
    gchar              **f;
    guint                n;
    const gchar         *data;

    if (lines->len != 1)
        return FALSE;
    f = g_ptr_array_index (lines, 0);
    n = g_strv_length (f);
    if (n < 2 || n > 3 || !to_uint (f[0], 255, sw1) || !to_uint (f[1], 255, sw2))
        return FALSE;
    data = n == 3 ? f[2] : "";
    if (strlen (data) % 2 || strlen (data) > 512 || strspn (data, "0123456789abcdefABCDEF") != strlen (data))
        return FALSE;
    if (meta && vortex_crsm_is_fcp (data)) {
        gsize   length = strlen (data) / 2, i;
        guint8 *fcp = g_malloc (length);

        for (i = 0; i < length; i++)
            fcp[i] = (guint8) (g_ascii_xdigit_value (data[2 * i]) << 4 | g_ascii_xdigit_value (data[2 * i + 1]));
        *hex = fcp_header (fcp, length);
        g_free (fcp);
        return *hex != NULL;
    }
    *hex = g_ascii_strup (data, -1);
    return TRUE;
}
