/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Host test of vortex-parse.c, run by build.sh. The answers have the modem's form; the addresses are documentation's. */
#include "vortex-parse.h"

#include <string.h>

#define CONTEXT(cid, apn, mtu) \
    "+CGCONTRDP: " cid ",5,\"" apn "\",\"\",\"\",\"192.0.2.53\",\"192.0.2.54\",\"\",\"\",0,," mtu ",,\r\n"

static void
test_apn (void)
{
    g_assert_true (vortex_apn_valid ("fast.example-1.com"));
    g_assert_true (vortex_apn_valid ("a"));
    g_assert_false (vortex_apn_valid (NULL));
    g_assert_false (vortex_apn_valid (""));
    g_assert_false (vortex_apn_valid ("a\",\"b"));
    g_assert_false (vortex_apn_valid ("a b"));
    g_assert_false (vortex_apn_valid ("a\n"));
    g_assert_false (vortex_apn_valid ("a\rAT"));
    g_assert_false (vortex_apn_valid (".a"));
}

static void
test_context (void)
{
    VortexContext c = { 0 };
    const gchar  *reply = CONTEXT ("1", "ims.mnc001.mcc001.gprs", "1400")
                          CONTEXT ("3", "Example.com.mnc001.mcc001.gprs", "1430");

    g_assert_true (vortex_parse_context (reply, "example.COM", &c));
    g_assert_cmpuint (c.cid, ==, 3);
    g_assert_cmpuint (c.mtu, ==, 1430);
    g_assert_cmpstr (c.dns[0], ==, "192.0.2.53");
    g_assert_cmpstr (c.dns[1], ==, "192.0.2.54");
    g_assert_null (c.dns[2]);
    vortex_context_clear (&c);

    /* another APN that only starts the same is not this one */
    g_assert_false (vortex_parse_context (reply, "example", &c));
    g_assert_false (vortex_parse_context (reply, "im", &c));
    g_assert_false (vortex_parse_context ("", "ims", &c));
    g_assert_false (vortex_parse_context ("+CGCONTRDP: 3,5,\"ims\"\r\n", "ims", &c));

    /* no MTU, one too large, no DNS */
    g_assert_true (vortex_parse_context (CONTEXT ("0", "a", ""), "a", &c));
    g_assert_cmpuint (c.mtu, ==, VORTEX_MTU);
    vortex_context_clear (&c);
    g_assert_true (vortex_parse_context (CONTEXT ("0", "a", "9000"), "a", &c));
    g_assert_cmpuint (c.mtu, ==, VORTEX_MTU);
    vortex_context_clear (&c);
    g_assert_true (vortex_parse_context ("+CGCONTRDP: 0,5,\"a\",\"\",\"\",\"0.0.0.0\",\"\"\r\n", "a", &c));
    g_assert_null (c.dns[0]);
}

static void
test_ifst (void)
{
    g_autofree gchar *address = NULL;
    guint             interface = 0;

    g_assert_true (vortex_parse_ifst ("+EPDN: 0, \"new\", 1, 201, 1500, 1, \"192.0.2.9\"\r\n", 0, &interface, &address));
    g_assert_cmpuint (interface, ==, 201);
    g_assert_cmpstr (address, ==, "192.0.2.9");
    g_clear_pointer (&address, g_free);
    g_assert_true (vortex_parse_ifst ("+EPDN: 0, \"update\", 300, 1, \"192.0.2.9\"\r\n", 0, &interface, &address));
    g_assert_cmpuint (interface, ==, 300);
    g_clear_pointer (&address, g_free);

    g_assert_false (vortex_parse_ifst ("+EPDN: 1, \"update\", 300, 1, \"192.0.2.9\"\r\n", 0, &interface, &address));
    g_assert_false (vortex_parse_ifst ("+EPDN: 0, \"new\", 1, 201, 1500\r\n", 0, &interface, &address));
    g_assert_false (vortex_parse_ifst ("+EPDN: 0, \"update\", 300, 2, \"2001:db8::1\"\r\n", 0, &interface, &address));
    g_assert_false (vortex_parse_ifst ("+EPDN: , \"dcchg\", 129\r\n", 0, &interface, &address));
    g_assert_false (vortex_parse_ifst (NULL, 0, &interface, &address));
    g_assert_null (address);
}

static gchar *
strip (const gchar *regex, const gchar *text)
{
    g_autoptr(GRegex) r = g_regex_new (regex, G_REGEX_RAW, 0, NULL);

    return g_regex_replace_literal (r, text, -1, 0, "", 0, NULL);
}

/* What is taken out of the stream must be the reports, whole, and never an answer. */
static void
test_reports (void)
{
    const gchar          *text = "\r\n+EWIFIPDNACT: 0\r\n\r\n+EIF: 100, ifup, 1, 192.0.2.9, 1\r\n\r\n+EIF: 100, mtu, 1500\r\n\r\nOK\r\n";
    g_autoptr(GRegex)     r = g_regex_new (VORTEX_EIF_REGEX, G_REGEX_RAW, 0, NULL);
    g_autoptr(GMatchInfo) m = NULL;
    g_autofree gchar     *rest = NULL, *clean = NULL, *kept = NULL, *state = NULL, *type = NULL;

    g_assert_true (g_regex_match (r, text, 0, &m));
    state = g_match_info_fetch (m, 2);
    type = g_match_info_fetch (m, 3);
    g_assert_cmpstr (state, ==, "up");
    g_assert_cmpstr (type, ==, "1");
    rest = strip (VORTEX_EIF_REGEX, text);
    clean = strip (VORTEX_NOISE_REGEX, rest);
    g_assert_cmpstr (clean, ==, "\r\nOK\r\n");
    /* the other order must leave the interface report for its own handler */
    g_clear_pointer (&rest, g_free);
    g_clear_pointer (&clean, g_free);
    rest = strip (VORTEX_NOISE_REGEX, text);
    g_assert_cmpstr (rest, ==, "\r\n+EIF: 100, ifup, 1, 192.0.2.9, 1\r\n\r\nOK\r\n");
    clean = strip (VORTEX_NOISE_REGEX, "\r\n+EIF: 201, ifdown, 0\r\n");
    g_assert_cmpstr (clean, ==, "\r\n+EIF: 201, ifdown, 0\r\n");
    kept = strip (VORTEX_NOISE_REGEX, "\r\n+EPDN: , \"dcchg\", 129\r\n\r\n+EPDN: 0, \"new\", 1\r\n");
    g_assert_cmpstr (kept, ==, "\r\n+EPDN: 0, \"new\", 1\r\n");
    /* the modem's RAT priority report, which came inside +CIND's answer (seen on the phone, 2026-12-23) */
    g_clear_pointer (&clean, g_free);
    clean = strip (VORTEX_NOISE_REGEX, "\r\n+EIWLPL: \"notify\",\"ims\",4,4,4,\"cellular > wifi\"\r\n+CIND: 1,3\r\n");
    g_assert_cmpstr (clean, ==, "+CIND: 1,3\r\n");
}

/* IMS: the bearer notification is answered; the other reports are logged by name and first number, never whole */
static void
test_ims (void)
{
    const gchar          *text = "\r\n+EIMSPDN: \"notify\",3,1,\"ims\"\r\n\r\n+CIREGU: 1,1\r\n"
                                 "\r\n+EIMSREGINFO: 1,\"sip:+15555550123@example.org\"\r\n\r\nOK\r\n";
    g_autoptr(GRegex)     pdn = g_regex_new (VORTEX_EIMSPDN_REGEX, G_REGEX_RAW, 0, NULL);
    g_autoptr(GRegex)     ims = g_regex_new (VORTEX_IMS_REGEX, G_REGEX_RAW, 0, NULL);
    g_autoptr(GMatchInfo) m = NULL;
    g_autofree gchar     *id = NULL, *rest = NULL, *clean = NULL, *name = NULL, *number = NULL, *word = NULL;

    g_assert_true (g_regex_match (pdn, text, 0, &m));
    id = g_match_info_fetch (m, 1);
    g_assert_cmpstr (id, ==, "3");
    g_clear_pointer (&m, g_match_info_free);
    g_assert_false (g_regex_match (pdn, "\r\n+EIMSPDN: \"onoff\",1\r\n", 0, NULL));
    rest = strip (VORTEX_EIMSPDN_REGEX, text);
    clean = strip (VORTEX_IMS_REGEX, rest);
    g_assert_cmpstr (clean, ==, "\r\nOK\r\n");
    g_assert_true (g_regex_match (ims, "\r\n+EIMSREGINFO: 1,\"sip:+15555550123@example.org\"\r\n", 0, &m));
    name = g_match_info_fetch (m, 1);
    number = g_match_info_fetch (m, 3);
    g_assert_cmpstr (name, ==, "EIMSREGINFO");
    g_assert_cmpstr (number, ==, "1");
    g_clear_pointer (&m, g_match_info_free);
    g_assert_true (g_regex_match (ims, "\r\n+EIMSPDN: \"onoff\",1\r\n", 0, &m));
    word = g_match_info_fetch (m, 2);
    g_assert_cmpstr (word, ==, "onoff");
    g_clear_pointer (&m, g_match_info_free);
    /* several at once inside a command's answer, as the modem sent them during +CIND? (made-up values) */
    g_clear_pointer (&clean, g_free);
    clean = strip (VORTEX_IMS_REGEX, "\r\n+EIMSGEO:0,1,0,0,0,\"\",\"\",\"\",\"\",\"\",\"\",\"\"\r\n\r\n+EIREG=1\r\n"
                   "\r\n+CIND: 0,2,0,0,0,0,0\r\n\r\n+EIMSREGURI: 0,\"sip:+15555550123@example.org\"\r\n"
                   "\r\n+ESIPREGINFO: 0,\"REGISTER\",\"200 OK\"\r\n\r\nOK\r\n");
    g_assert_cmpstr (clean, ==, "\r\n+CIND: 0,2,0,0,0,0,0\r\n\r\nOK\r\n");
    /* one not named before (seen on the phone), and an answer of another family that is kept */
    g_clear_pointer (&clean, g_free);
    clean = strip (VORTEX_IMS_REGEX, "\r\n+EIMSXUI:0,0,sip:a@example.org,sip:b@example.org\r\n\r\n+CIND: 0,2,1,0,0,0,0\r\n");
    g_assert_cmpstr (clean, ==, "\r\n+CIND: 0,2,1,0,0,0,0\r\n");
    g_clear_pointer (&clean, g_free);
    clean = strip (VORTEX_IMS_REGEX, "\r\n+EIF: 201, mtu, 1500\r\n\r\n+ESIMS: 1\r\n");
    g_assert_cmpstr (clean, ==, "\r\n+EIF: 201, mtu, 1500\r\n\r\n+ESIMS: 1\r\n");
}

/* Call progress as the modem sent it for an outgoing VoLTE call (made-up number), and the speech request */
static void
test_calls (void)
{
    static const struct { const gchar *line, *call, *message, *inband, *direction, *number; } cases[] = {
        { "\r\n+ECPI: 1,130,0,0,0,0,\"5555550123\",129,\"\"\r\n", "1", "130", "0", "0", "5555550123" },
        { "\r\n+ECPI: 1,2,1,1,0,20,\"5555550123\",129,\"\"\r\n", "1", "2", "1", "0", "5555550123" },
        { "\r\n+ECPI: 1,6,0,1,0,20,\"5555550123\",129,\"\"\r\n", "1", "6", "0", "0", "5555550123" },
        { "\r\n+ECPI: 1,133,0,0,0,20,\"5555550123\",129,\"\",16\r\n", "1", "133", "0", "0", "5555550123" },
        { "\r\n+ECPI: 2,0,0,0,1,0\r\n", "2", "0", "0", "1", "" },  /* no number */
        { "\r\n+ECPI: 3,0,1,0,1,20,\"5555550123\",129,\"<sip:+15555550123@example.org>\"\r\n", "3", "0", "1", "1", "5555550123" },
    };
    g_autoptr(GRegex) ecpi = g_regex_new (VORTEX_ECPI_REGEX, G_REGEX_RAW, 0, NULL);
    g_autoptr(GRegex) speech = g_regex_new (VORTEX_ESPEECH_REGEX, G_REGEX_RAW, 0, NULL);
    g_autofree gchar *clean = NULL, *on = NULL;
    g_autoptr(GMatchInfo) s = NULL;

    for (guint i = 0; i < G_N_ELEMENTS (cases); i++) {
        g_autoptr(GMatchInfo) m = NULL;
        g_autofree gchar *call = NULL, *message = NULL, *inband = NULL, *direction = NULL, *number = NULL;

        g_assert_true (g_regex_match (ecpi, cases[i].line, 0, &m));
        call = g_match_info_fetch (m, 1); message = g_match_info_fetch (m, 2); inband = g_match_info_fetch (m, 3);
        direction = g_match_info_fetch (m, 4); number = g_match_info_fetch (m, 5);
        g_assert_cmpstr (call, ==, cases[i].call);
        g_assert_cmpstr (message, ==, cases[i].message);
        g_assert_cmpstr (inband, ==, cases[i].inband);
        g_assert_cmpstr (direction, ==, cases[i].direction);
        g_assert_cmpstr (number ? number : "", ==, cases[i].number);
    }
    {   /* the network's name for the caller (CNAP), group 6 */
        g_autoptr(GMatchInfo) m = NULL;
        g_autofree gchar *name = NULL;
        g_autofree gchar *bare = NULL, *named = NULL;
        g_assert_true (g_regex_match (ecpi, "\r\n+ECPI: 3,0,1,0,1,20,\"5555550123\",129,\"\"EXAMPLE NAME\" <sip:+15555550123@example.org;user=phone>\"\r\n", 0, &m));
        name = g_match_info_fetch (m, 6);
        g_assert_cmpstr (name, ==, "\"EXAMPLE NAME\" <sip:+15555550123@example.org;user=phone>");
        named = vortex_pau_name (name);
        g_assert_cmpstr (named, ==, "EXAMPLE NAME");
        /* as seen on the phone: the address alone, no name */
        bare = vortex_pau_name ("<sip:+15555550123@example.org;user=phone>");
        g_assert_null (bare);
        g_assert_null (vortex_pau_name ("sip:+15555550123@example.org"));
        g_assert_null (vortex_pau_name (""));
        g_assert_null (vortex_pau_name ("\"\" <tel:+15555550123>"));
        g_clear_pointer (&named, g_free);
        named = vortex_pau_name ("Example Name <tel:+15555550123>");
        g_assert_cmpstr (named, ==, "Example Name");
    }
    clean = strip (VORTEX_ECPI_REGEX, "\r\n+ECPI: 1,2,0,1,0,20,\"5555550123\",129,\"\"\r\n\r\n+CIND: 0,2,1,0,0,0,0\r\n");
    g_assert_cmpstr (clean, ==, "\r\n+CIND: 0,2,1,0,0,0,0\r\n");
    {   /* an incoming call waiting for approval (made-up number): call, number, sequence */
        g_autoptr(GRegex) eaic = g_regex_new (VORTEX_EAIC_REGEX, G_REGEX_RAW, 0, NULL);
        g_autoptr(GMatchInfo) e = NULL;
        g_autofree gchar *call = NULL, *number = NULL, *sequence = NULL, *rest = NULL;

        g_assert_true (g_regex_match (eaic, "\r\n+EAIC: 1,\"5555550123\",129,20,7\r\n", 0, &e));
        call = g_match_info_fetch (e, 1); number = g_match_info_fetch (e, 2); sequence = g_match_info_fetch (e, 3);
        g_assert_cmpstr (call, ==, "1"); g_assert_cmpstr (number, ==, "5555550123"); g_assert_cmpstr (sequence, ==, "7");
        g_clear_pointer (&e, g_match_info_free);
        g_assert_true (g_regex_match (eaic, "\r\n+EAIC: 2,\"\",,,12,\"\"\r\n", 0, &e));   /* withheld */
        g_clear_pointer (&sequence, g_free); sequence = g_match_info_fetch (e, 3);
        g_assert_cmpstr (sequence, ==, "12");
        rest = strip (VORTEX_EAIC_REGEX, "\r\n+EAIC: 1,\"5555550123\",129,20,7\r\n\r\n+CIND: 0,2\r\n");
        g_assert_cmpstr (rest, ==, "\r\n+CIND: 0,2\r\n");
    }
    g_assert_true (g_regex_match (speech, "\r\n+ESPEECH: 1,4,0\r\n", 0, &s));
    on = g_match_info_fetch (s, 1);
    g_assert_cmpstr (on, ==, "1");
}

/* The modem's location request for Wi-Fi calling, answered as stock does without a location of its own */
static void
test_geo (void)
{
    g_autofree gchar *none = vortex_geo_answer (" 1,0,0.000000,0.000000,0.000000,0", 310, "02:00:00:00:00:01");
    g_autofree gchar *gps = vortex_geo_answer ("1,1,38.5,-77.25,20.0,0", 234, "junk");
    g_autofree gchar *unknown = vortex_geo_answer ("1,0,0,0,0,0", 1, NULL);

    g_assert_cmpstr (none, ==, "+EIMSGEO=1,0,0.000000,0.000000,0.000000,\"Network\",\"\",\"Unknown\",\"\",\"US\","
                               "\"02:00:00:00:00:01\",0,0,0,0,68");
    g_assert_cmpstr (gps, ==, "+EIMSGEO=1,1,38.5,-77.25,20.0,\"GPS\",\"\",\"Unknown\",\"\",\"GB\",\"\",0,0,0,0,68");
    g_assert_cmpstr (unknown, ==, "+EIMSGEO=1,0,0,0,0,\"Network\",\"\",\"Unknown\",\"\",\"\",\"\",0,0,0,0,68");
    g_assert_null (vortex_geo_answer ("1,0,\"x\",0,0,0", 310, NULL));
    g_assert_null (vortex_geo_answer (NULL, 310, NULL));
}

/* The modem's handover reports and Wi-Fi calling errors */
static void
test_handover (void)
{
    g_autoptr(GRegex)     handover = g_regex_new (VORTEX_EPDNHANDOVER_REGEX, G_REGEX_RAW, 0, NULL);
    g_autoptr(GRegex)     error = g_regex_new (VORTEX_EWOPDNERR_REGEX, G_REGEX_RAW, 0, NULL);
    g_autoptr(GMatchInfo) match = NULL;
    g_autofree gchar     *ran = NULL, *cause = NULL;

    g_assert_true (g_regex_match (handover, "\r\n+EPDNHANDOVER: 0,1,1,2,0\r\n", 0, &match));
    ran = g_match_info_fetch (match, 3);
    g_assert_cmpstr (ran, ==, "2");
    g_clear_pointer (&match, g_match_info_free);
    g_assert_true (g_regex_match (handover, "\r\n+EPDNHANDOVER: 0,-1,2,1,0\r\n", 0, &match));
    g_clear_pointer (&match, g_match_info_free);
    g_assert_true (g_regex_match (error, "\r\n+EWOPDNERR: 1,8002,24,0\r\n", 0, &match));
    cause = g_match_info_fetch (match, 1);
    g_assert_cmpstr (cause, ==, "8002");
    /* the network agent's move reports, as the phone gave them (address replaced), and Wi-Fi calling's state */
    {
        g_autoptr(GRegex)     move = g_regex_new (VORTEX_EIFHO_REGEX, G_REGEX_RAW, 0, NULL);
        g_autoptr(GRegex)     wfc = g_regex_new (VORTEX_EWFC_REGEX, G_REGEX_RAW, 0, NULL);
        g_autoptr(GMatchInfo) m = NULL;
        g_autofree gchar     *id = NULL, *state = NULL, *success = NULL, *to = NULL, *rest = NULL, *clean = NULL;
        const gchar          *text = "\r\n+EIF: 40100, ho, 1, 0, 1, 2, 1, 2, \"20:01:0D:B8:00:00:00:00:00:00:00:00:00:00:00:01\"\r\n"
                                     "\r\n+EIF: 40100, ho, 1, 1, 0, 2, 1, 0\r\n\r\n+EIF: 201, mtu, 1280\r\n\r\nOK\r\n";

        g_assert_true (g_regex_match (move, text, 0, &m));
        g_assert_true (g_match_info_next (m, NULL));    /* the second: the end */
        id = g_match_info_fetch (m, 1);
        state = g_match_info_fetch (m, 3);
        success = g_match_info_fetch (m, 4);
        to = g_match_info_fetch (m, 6);
        g_assert_cmpstr (id, ==, "40100");
        g_assert_cmpstr (state, ==, "1");
        g_assert_cmpstr (success, ==, "0");
        g_assert_cmpstr (to, ==, "1");
        g_assert_false (g_regex_match (move, "\r\n+EIF: 201, ifup, 2, 1\r\n", 0, NULL));
        rest = strip (VORTEX_EIFHO_REGEX, text);
        clean = strip (VORTEX_NOISE_REGEX, rest);
        g_assert_cmpstr (clean, ==, "\r\nOK\r\n");
        g_clear_pointer (&m, g_match_info_free);
        g_assert_true (g_regex_match (wfc, "\r\n+EWFC: 1\r\n", 0, &m));
        g_clear_pointer (&state, g_free);
        state = g_match_info_fetch (m, 1);
        g_assert_cmpstr (state, ==, "1");
        g_assert_false (g_regex_match (wfc, "\r\n+EWFCRVOUT: 1\r\n", 0, NULL));
    }
    g_assert_cmpint (vortex_handover_wifi (0, 1, 2), ==, 1);
    g_assert_cmpint (vortex_handover_wifi (0, 1, 18), ==, 1);
    g_assert_cmpint (vortex_handover_wifi (0, 1, 1), ==, 0);
    g_assert_cmpint (vortex_handover_wifi (0, 0, 2), ==, -1);
    g_assert_cmpint (vortex_handover_wifi (0, -1, 2), ==, -1);
    g_assert_cmpint (vortex_handover_wifi (1, 1, 2), ==, -1);
    g_assert_cmpint (vortex_handover_wifi (0, 1, 0), ==, -1);
}

/* Made-up texts from 15550100123: class 0 (none), 1 and 2, and one whose sender is a name */
static void
test_texts (void)
{
    const gchar          *text = "\r\n+CMT: ,24\r\n07915155010000F0040B915155100021F300006221120200000004D4F29C0E\r\n\r\n+CDS: 25\r\n0006\r\n\r\nOK\r\n";
    const gchar          *list = "\r\n+CPMS: 1, 2, 0, 2, 0, 2\r\n\r\n+CMGL: 1,0,,24\r\n07915155\r\n+CMGL: 12,0,\"\",3\r\n0004AB\r\n";
    g_autofree gchar     *rest = strip (VORTEX_SMS_REGEX, text);
    g_autofree gchar     *half = strip (VORTEX_SMS_REGEX, "\r\n+CMT: ,24\r\n0791515501");
    g_autoptr(GPtrArray)  texts = vortex_parse_stored (list), none = vortex_parse_stored ("\r\n+CPMS: 0, 2, 0, 2, 0, 2\r\n");

    g_assert_cmpstr (rest, ==, "\r\nOK\r\n");
    g_assert_cmpstr (half, ==, "\r\n+CMT: ,24\r\n0791515501"); /* the rest is still to come */
    g_assert_cmpuint (texts->len, ==, 2);
    g_assert_cmpuint (((VortexStored *) g_ptr_array_index (texts, 1))->index, ==, 12);
    g_assert_cmpstr (((VortexStored *) g_ptr_array_index (texts, 1))->pdu, ==, "0004AB");
    g_assert_cmpuint (none->len, ==, 0);

    g_assert_false (vortex_pdu_for_sim ("07915155010000F0040B915155100021F300006221120200000004D4F29C0E"));
    g_assert_false (vortex_pdu_for_sim ("07915155010000F0040B915155100021F300116221120200000004D4F29C0E"));
    g_assert_true (vortex_pdu_for_sim ("07915155010000F0040B915155100021F300126221120200000004D4F29C0E"));
    g_assert_true (vortex_pdu_for_sim ("00040B915155100021F300F66221120200000004D4F29C0E"));
    g_assert_true (vortex_pdu_for_sim ("000407D0C1E1300800126221120200000004D4F29C0E"));
    g_assert_false (vortex_pdu_for_sim ("00040B915155100021F3")); /* cut short */
    g_assert_false (vortex_pdu_for_sim (""));
}


/* Keypad tones: only well-formed requests are taken, anything else of the family is refused, the rest is the modem's */
static void
test_dtmf (void)
{
    guint number = 0;
    gchar digit = 0;

    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMF?\n", &number, &digit), ==, VORTEX_DTMF_QUERY);
    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMFSTART=3,7\n", &number, &digit), ==, VORTEX_DTMF_START);
    g_assert_cmpuint (number, ==, 3);
    g_assert_cmpint (digit, ==, '7');
    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMFSTART=1,#", &number, &digit), ==, VORTEX_DTMF_START);
    g_assert_cmpint (digit, ==, '#');
    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMFSTOP=12\n", &number, &digit), ==, VORTEX_DTMF_STOP);
    g_assert_cmpuint (number, ==, 12);
    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMFSTART=0,1", &number, &digit), ==, VORTEX_DTMF_INVALID);
    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMFSTART=33,1", &number, &digit), ==, VORTEX_DTMF_INVALID);
    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMFSTART=2,x", &number, &digit), ==, VORTEX_DTMF_INVALID);
    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMFSTART=2,12", &number, &digit), ==, VORTEX_DTMF_INVALID);
    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMFSTOP=0", &number, &digit), ==, VORTEX_DTMF_INVALID);
    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMFSTOP=", &number, &digit), ==, VORTEX_DTMF_INVALID);
    g_assert_cmpint (vortex_dtmf_command ("AT+FLIPDTMFX", &number, &digit), ==, VORTEX_DTMF_INVALID);
    g_assert_cmpint (vortex_dtmf_command ("AT+CLCC", &number, &digit), ==, VORTEX_DTMF_NONE);
    g_assert_cmpint (vortex_dtmf_command ("AT+VTS=1", &number, &digit), ==, VORTEX_DTMF_NONE);
}

/* Wi-Fi's signal thresholds, as the phone's modem sent them */
static void
test_rssi (void)
{
    g_autoptr(GRegex)     config = g_regex_new (VORTEX_EWIFIRSSITHRCFG_REGEX, G_REGEX_RAW, 0, NULL);
    g_autoptr(GMatchInfo) match = NULL;
    g_autofree gchar     *fields = NULL;
    gint                  thr[4] = { 0 };

    g_assert_true (g_regex_match (config, "\r\n+EWIFIRSSITHRCFG: 1,2,-80,-70\r\n", 0, &match));
    fields = g_match_info_fetch (match, 1);
    g_assert_cmpint (vortex_rssi_thresholds (fields, thr, 4), ==, 2);
    g_assert_cmpint (thr[0], ==, -80);
    g_assert_cmpint (thr[1], ==, -70);
    g_assert_cmpint (vortex_rssi_thresholds ("0,2,-80,-70", thr, 4), ==, 0);
    g_assert_cmpint (vortex_rssi_thresholds ("1, 1, -75, 0", thr, 4), ==, 1);     /* with the SIM after them */
    g_assert_cmpint (vortex_rssi_thresholds ("1,3,-80,-70", thr, 4), ==, -1);     /* fewer than it says */
    g_assert_cmpint (vortex_rssi_thresholds ("1,5,-1,-2,-3,-4,-5", thr, 4), ==, -1);
    g_assert_cmpint (vortex_rssi_thresholds ("1,1,x", thr, 4), ==, -1);
    g_assert_cmpint (vortex_rssi_thresholds ("", thr, 4), ==, -1);
    g_assert_cmpint (vortex_rssi_thresholds (NULL, thr, 4), ==, -1);
    thr[0] = -80; thr[1] = -70;
    g_assert_cmpuint (vortex_rssi_band (-85, thr, 2), ==, 0);
    g_assert_cmpuint (vortex_rssi_band (-80, thr, 2), ==, 1);
    g_assert_cmpuint (vortex_rssi_band (-71, thr, 2), ==, 1);
    g_assert_cmpuint (vortex_rssi_band (-50, thr, 2), ==, 2);
    g_assert_cmpuint (vortex_rssi_band (-50, thr, 0), ==, 0);
}

static void
test_ussd (void)
{
    g_autoptr(GRegex)      ussi = g_regex_new (VORTEX_EIUSD_REGEX, G_REGEX_RAW, 0, NULL);
    g_autoptr(GRegex)      cusd = g_regex_new (VORTEX_CUSD_REGEX, G_REGEX_RAW, 0, NULL);
    g_autoptr(GMatchInfo)  match = NULL;
    g_autofree gchar      *text = NULL, *hex = NULL, *code = NULL;
    gchar                  longest[2 * (VORTEX_USSD_TEXT_MAX + 10) + 1];

    /* the forms seen on the phone: an answer (hexadecimal UTF-8), and the network's refusal of an unknown code (SIP 603) */
    g_assert_true (g_regex_match (ussi, "\r\n+EIUSD: 1,2,\"48690A3A29\",\"en-US\",0,0,0\r\n", 0, &match));
    text = g_match_info_fetch (match, 3);
    g_assert_cmpstr (text, ==, "48690A3A29");
    g_clear_pointer (&match, g_match_info_free);
    g_assert_true (g_regex_match (ussi, "\r\n+EIUSD: 3,4,\"\",\"\",0,603,0\r\n", 0, &match));
    g_clear_pointer (&match, g_match_info_free);
    g_assert_false (g_regex_match (ussi, "\r\n+EIUSD: 1,2\r\n", 0, NULL));
    g_assert_true (g_regex_match (cusd, "\r\n+CUSD: 4\r\n", 0, NULL));
    g_assert_true (g_regex_match (cusd, "\r\n+CUSD: 1,\"00480069\",72\r\n", 0, &match));
    g_clear_pointer (&text, g_free);
    text = g_match_info_fetch (match, 2);
    g_assert_cmpstr (text, ==, "00480069");

    /* stock's convertUssiToUssdUrc */
    g_assert_cmpint (vortex_ussi_type (1, 2, 0), ==, 0);
    g_assert_cmpint (vortex_ussi_type (1, 0, 0), ==, 0);
    g_assert_cmpint (vortex_ussi_type (1, 1, 0), ==, 1);
    g_assert_cmpint (vortex_ussi_type (1, 4, 0), ==, 4);
    g_assert_cmpint (vortex_ussi_type (1, 4, 3), ==, 2);
    g_assert_cmpint (vortex_ussi_type (1, 5, 0), ==, 5);
    g_assert_cmpint (vortex_ussi_type (1, 9, 0), ==, 4);
    g_assert_cmpint (vortex_ussi_type (3, 0, 0), ==, 0);
    g_assert_cmpint (vortex_ussi_type (3, 4, 0), ==, 4);
    g_assert_cmpint (vortex_ussi_type (2, 0, 0), ==, 4);

    /* hexadecimal UTF-8 over IMS, hexadecimal UTF-16 in AT+CSCS="UCS2"; line breaks kept, other controls made spaces */
    g_clear_pointer (&text, g_free);
    text = vortex_ussd_text ("48690A3A29", FALSE);
    g_assert_cmpstr (text, ==, "Hi\n:)");
    g_clear_pointer (&text, g_free);
    text = vortex_ussd_text ("C3A9", FALSE);
    g_assert_cmpstr (text, ==, "\xc3\xa9");
    g_clear_pointer (&text, g_free);
    text = vortex_ussd_text ("004800690009000D000A0007", TRUE);
    g_assert_cmpstr (text, ==, "Hi\t\r\n ");
    g_clear_pointer (&text, g_free);
    text = vortex_ussd_text ("00E9", TRUE);
    g_assert_cmpstr (text, ==, "\xc3\xa9");
    /* UCS2 asked, but odd: UTF-8 */
    g_clear_pointer (&text, g_free);
    text = vortex_ussd_text ("414243", TRUE);
    g_assert_cmpstr (text, ==, "ABC");
    /* not hexadecimal: as it is */
    g_clear_pointer (&text, g_free);
    text = vortex_ussd_text ("Balance: 5", FALSE);
    g_assert_cmpstr (text, ==, "Balance: 5");
    g_clear_pointer (&text, g_free);
    text = vortex_ussd_text ("", FALSE);
    g_assert_cmpstr (text, ==, "");
    g_assert_null (vortex_ussd_text (NULL, FALSE));
    g_assert_null (vortex_ussd_text ("\xff\xfe", FALSE));
    g_assert_null (vortex_ussd_text ("FF", FALSE));             /* neither UTF-8 nor (odd) UTF-16 */
    g_assert_null (vortex_ussd_text ("D800", TRUE));           /* a lone surrogate, and not UTF-8 */
    /* cut at a character, never inside one */
    for (guint i = 0; i < VORTEX_USSD_TEXT_MAX + 10; i++)
        memcpy (longest + 2 * i, i == VORTEX_USSD_TEXT_MAX - 1 ? "C3" : i == VORTEX_USSD_TEXT_MAX ? "A9" : "41", 2);
    longest[sizeof longest - 1] = '\0';
    g_clear_pointer (&text, g_free);
    text = vortex_ussd_text (longest, FALSE);
    g_assert_cmpuint (strlen (text), ==, VORTEX_USSD_TEXT_MAX - 1);
    g_assert_true (g_utf8_validate (text, -1, NULL));

    hex = vortex_ussd_ucs2 ("*#225#");
    g_assert_cmpstr (hex, ==, "002A00230032003200350023");
    g_assert_null (vortex_ussd_ucs2 ("\xc3\xa9"));
    code = vortex_ussd_ucs2 ("");
    g_assert_cmpstr (code, ==, "");
}

static void
test_ss (void)
{
    static const struct { const gchar *in, *at; VortexSs kind; guint reason; } good[] = {
        { "AT+FLIPSS=cw?",                  "AT+ECUSD=1,1,\"*#43#\"",              VORTEX_SS_CW_QUERY, 0 },
        { "AT+FLIPSS=cw,1",                 "AT+ECUSD=1,1,\"*43*11#\"",            VORTEX_SS_CW_SET,   0 },
        { "AT+FLIPSS=cw,0",                 "AT+ECUSD=1,1,\"#43*11#\"",            VORTEX_SS_CW_SET,   0 },
        { "AT+FLIPSS=cf?0",                 "AT+ECUSD=1,1,\"*#21**11#\"",          VORTEX_SS_CF_QUERY, 0 },
        { "AT+FLIPSS=cf?3",                 "AT+ECUSD=1,1,\"*#62**11#\"",          VORTEX_SS_CF_QUERY, 3 },
        { "AT+FLIPSS=cf,3,1,+15550100",     "AT+ECUSD=1,1,\"**67*+15550100*11#\"", VORTEX_SS_CF_SET,   1 },
        { "AT+FLIPSS=cf,1,0,5550100",       "AT+ECUSD=1,1,\"**21*5550100*11#\"",   VORTEX_SS_CF_SET,   0 },
        { "AT+FLIPSS=cf,3,2,5550100,20",    "AT+ECUSD=1,1,\"**61*5550100*11*20#\"", VORTEX_SS_CF_SET,  2 },
        { "AT+FLIPSS=cf,0,2",               "AT+ECUSD=1,1,\"#61**11#\"",           VORTEX_SS_CF_SET,   2 },
        { "AT+FLIPSS=cf,4,4",               "AT+ECUSD=1,1,\"##002**11#\"",         VORTEX_SS_CF_SET,   4 },
    };
    static const gchar *const bad[] = {
        "AT+FLIPSS=cw,2", "AT+FLIPSS=cw", "AT+FLIPSS=cf?4", "AT+FLIPSS=cf?", "AT+FLIPSS=cf,3,1", "AT+FLIPSS=cf,1,0",
        "AT+FLIPSS=cf,0,0,5550100", "AT+FLIPSS=cf,2,0", "AT+FLIPSS=cf,3,1,555#0100", "AT+FLIPSS=cf,3,1,55+5",
        "AT+FLIPSS=cf,3,0,5550100,20", "AT+FLIPSS=cf,3,2,5550100,7", "AT+FLIPSS=cf,3,2,5550100,35", "AT+FLIPSS=cf,3,6,1",
        "AT+FLIPSS=clir?",
    };
    guint reason;

    for (guint i = 0; i < G_N_ELEMENTS (good); i++) {
        g_autofree gchar *at = NULL;

        g_assert_cmpint (vortex_ss_command (good[i].in, &at, &reason), ==, good[i].kind);
        g_assert_cmpstr (at, ==, good[i].at);
        g_assert_cmpuint (reason, ==, good[i].reason);
    }
    for (guint i = 0; i < G_N_ELEMENTS (bad); i++) {
        gchar *at = NULL;

        g_assert_cmpint (vortex_ss_command (bad[i], &at, &reason), ==, VORTEX_SS_INVALID);
        g_assert_null (at);
    }
    g_assert_cmpint (vortex_ss_command ("AT+FLIPUSSD=1", NULL, &reason), ==, VORTEX_SS_NONE);

    {
        g_autofree gchar *on = vortex_ss_answer (VORTEX_SS_CW_QUERY, 0, "+CCWA: 1,1\r\n");
        g_autofree gchar *all = vortex_ss_answer (VORTEX_SS_CW_QUERY, 0, "+CCWA: 1\r\n");
        g_autofree gchar *data_only = vortex_ss_answer (VORTEX_SS_CW_QUERY, 0, "+CCWA: 1,2\r\n+CCWA: 0,1\r\n");
        g_autofree gchar *off = vortex_ss_answer (VORTEX_SS_CW_QUERY, 0, "+CCWA: 0,7\r\n");
        g_autofree gchar *cf_off = vortex_ss_answer (VORTEX_SS_CF_QUERY, 1, "+CCFC: 0,1\r\n");
        g_autofree gchar *cf_on = vortex_ss_answer (VORTEX_SS_CF_QUERY, 2, "+CCFC: 1,1,\"+15550100\",145,,,20\r\n");
        g_autofree gchar *cf_ucs2 = vortex_ss_answer (VORTEX_SS_CF_QUERY, 0, "+CCFC: 1,1,\"002B0031003500350035\",145\r\n");
        g_autofree gchar *cf_empty = vortex_ss_answer (VORTEX_SS_CF_QUERY, 0, "");
        g_autofree gchar *set = vortex_ss_answer (VORTEX_SS_CF_SET, 0, "");

        g_assert_cmpstr (on, ==, "+FLIPSS: cw,1\n");
        g_assert_cmpstr (all, ==, "+FLIPSS: cw,1\n");
        g_assert_cmpstr (data_only, ==, "+FLIPSS: cw,0\n");
        g_assert_cmpstr (off, ==, "+FLIPSS: cw,0\n");
        g_assert_cmpstr (cf_off, ==, "+FLIPSS: cf,1,0,1,0,\n");
        g_assert_cmpstr (cf_on, ==, "+FLIPSS: cf,2,1,1,20,+15550100\n");
        g_assert_cmpstr (cf_ucs2, ==, "+FLIPSS: cf,0,1,1,0,+1555\n");
        g_assert_cmpstr (cf_empty, ==, "");
        g_assert_cmpstr (set, ==, "");
        g_assert_null (vortex_ss_answer (VORTEX_SS_CW_QUERY, 0, "+CCWA: x,1\r\n"));
        g_assert_null (vortex_ss_answer (VORTEX_SS_CF_QUERY, 0, "+CCFC: 2,1\r\n"));
    }
}

static void
test_simread (void)
{
    VortexSimRead read;
    gchar        *at, *hex = NULL;
    guint         sw1, sw2;

    g_assert_true (vortex_simread_parse ("6F38,meta", &read));
    at = vortex_simread_command (&read, 2);
    g_assert_cmpstr (at, ==, "AT+CRSM=192,28472,0,0,0,,\"3F007FFF\"");
    g_free (at);
    g_assert_true (vortex_simread_parse ("6FC7,record,1,30", &read));
    at = vortex_simread_command (&read, 2);
    g_assert_cmpstr (at, ==, "AT+CRSM=178,28615,1,4,30,,\"3F007FFF\"");
    g_free (at);
    g_assert_true (vortex_simread_parse ("6F40,record,1,28", &read));
    at = vortex_simread_command (&read, 1);
    g_assert_cmpstr (at, ==, "AT+CRSM=178,28480,1,4,28,,\"3F007F10\"");
    g_free (at);
    g_assert_true (vortex_simread_parse ("6F16,data,20", &read));
    at = vortex_simread_command (&read, 2);
    g_assert_cmpstr (at, ==, "AT+CRSM=176,28438,0,0,20,,\"3F007F20\"");
    g_free (at);
    for (const gchar *const *bad = (const gchar *const[]) { "6F07,meta", "6F38,record,1,10", "6FC7,data,10",
                                                            "6FC7,record,0,10", "6F38,data,256", "6f38,meta",
                                                            "6F38,meta,1", "6F38", NULL }; *bad; bad++)
        g_assert_false (vortex_simread_parse (*bad, &read));

    /* a USIM's linear fixed EF MBDN: FCP with 82 05 42 21 00 1E 02 (record 30, 2 records) and 83 6FC7 */
    g_assert_true (vortex_crsm_reply ("+CRSM: 144,0,\"621A82054221001E0283026FC7A506C00100CA01808A01058002003C\"\r\n",
                                      TRUE, &sw1, &sw2, &hex));
    g_assert_cmpuint (sw1, ==, 144);
    g_assert_cmpstr (hex, ==, "0000003C6FC704000000000002011E");
    g_free (hex);
    /* transparent EF UST: 82 02 41 21, size 80 02 000A */
    g_assert_true (vortex_crsm_reply ("+CRSM: 144,0,\"620F8202412183026F388002000A8A0105\"", TRUE, &sw1, &sw2, &hex));
    g_assert_cmpstr (hex, ==, "0000000A6F38040000000000020000");
    g_free (hex);
    /* a 2G SIM's header passes as it is; a data read is not converted; a missing file has no data */
    g_assert_true (vortex_crsm_reply ("+CRSM: 144,0,\"0000001e6fc7040011f0440102011e\"", TRUE, &sw1, &sw2, &hex));
    g_assert_cmpstr (hex, ==, "0000001E6FC7040011F0440102011E");
    g_free (hex);
    g_assert_true (vortex_crsm_reply ("+CRSM: 106,130", TRUE, &sw1, &sw2, &hex));
    g_assert_cmpuint (sw1, ==, 106);
    g_assert_cmpstr (hex, ==, "");
    g_free (hex);
    g_assert_true (vortex_crsm_is_fcp ("62"));
    g_assert_false (vortex_crsm_reply ("+CRSM: 144,0,\"6203820178\"", TRUE, &sw1, &sw2, &hex));   /* a DF */
    g_assert_false (vortex_crsm_reply ("+CRSM: 144,0,\"ABC\"", FALSE, &sw1, &sw2, &hex));
    g_assert_false (vortex_crsm_reply ("", FALSE, &sw1, &sw2, &hex));
}

int
main (int argc, char **argv)
{
    g_test_init (&argc, &argv, NULL);
    g_test_add_func ("/vortex/apn", test_apn);
    g_test_add_func ("/vortex/geo", test_geo);
    g_test_add_func ("/vortex/handover", test_handover);
    g_test_add_func ("/vortex/context", test_context);
    g_test_add_func ("/vortex/ifst", test_ifst);
    g_test_add_func ("/vortex/reports", test_reports);
    g_test_add_func ("/vortex/texts", test_texts);
    g_test_add_func ("/vortex/ims", test_ims);
    g_test_add_func ("/vortex/calls", test_calls);
    g_test_add_func ("/vortex/dtmf", test_dtmf);
    g_test_add_func ("/vortex/rssi", test_rssi);
    g_test_add_func ("/vortex/ussd", test_ussd);
    g_test_add_func ("/vortex/ss", test_ss);
    g_test_add_func ("/vortex/simread", test_simread);
    return g_test_run ();
}
