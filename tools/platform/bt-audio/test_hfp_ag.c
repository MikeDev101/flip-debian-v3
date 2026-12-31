/* Host tests of hfp_ag.c: a fake headset sends AT lines and a fake phone records actions. Build: make test */
#include "hfp_ag.h"
#include <stdio.h>
#include <string.h>
static char out[8192]; static size_t out_len;
static char acts[2048]; static int action_result;
static void send_(void *c, const char *b, size_t n) { (void)c; if (out_len + n < sizeof out) { memcpy(out + out_len, b, n); out_len += n; out[out_len] = 0; } }
static int action_(void *c, enum hfp_action w, int v, const char *num)
{
    (void)c; static const char *names[] = { "answer", "hangup", "dial", "redial", "dtmf", "chld", "vgs", "vgm", "nrec_off", "audio", "battery" };
    char b[96]; snprintf(b, sizeof b, "%s:%d:%s;", names[w], v, num ? num : ""); strncat(acts, b, sizeof acts - strlen(acts) - 1);
    return action_result;
}
static const struct hfp_ag_ops ops = { send_, action_ };
static int failures, checks;
#define CHECK(cond, ...) do { checks++; if (!(cond)) { failures++; printf("FAIL %s:%d: ", __func__, __LINE__); printf(__VA_ARGS__); printf("\n  out=[%s]\n  acts=[%s]\n", out, acts); } } while (0)
static void reset(void) { out_len = 0; out[0] = 0; acts[0] = 0; action_result = 0; }
static void at(struct hfp_ag *ag, const char *line) { reset(); hfp_ag_input(ag, line, strlen(line)); hfp_ag_input(ag, "\r", 1); }
static int has(const char *s) { return strstr(out, s) != NULL; }
static int ends_ok(void) { return out_len >= 6 && !strcmp(out + out_len - 6, "\r\nOK\r\n"); }

/* The usual SLC dialogue of a headset with codec negotiation and three-way calling (HF features 0xBF). */
static void connect(struct hfp_ag *ag, int three_way, int msbc, int hf_features, const char *bac)
{
    hfp_ag_init(ag, &ops, NULL, three_way, msbc);
    char b[32]; snprintf(b, sizeof b, "AT+BRSF=%d", hf_features); at(ag, b);
    if (bac) at(ag, bac);
    at(ag, "AT+CIND=?"); at(ag, "AT+CIND?"); at(ag, "AT+CMER=3,0,0,1");
    if (three_way && (hf_features & 2)) at(ag, "AT+CHLD=?");
}

static void test_slc_and_features(void)
{
    struct hfp_ag ag; hfp_ag_init(&ag, &ops, NULL, 0, 1);
    at(&ag, "AT+BRSF=191");
    CHECK(has("+BRSF: 1890") && ends_ok(), "AG features ECNR|REJECT|ECS|EXTERR|CODEC|HFIND = 2+32+64+256+512+1024");
    at(&ag, "AT+CIND=?");
    CHECK(has("+CIND: (\"call\",(0,1)),(\"callsetup\",(0-3)),(\"service\",(0,1)),(\"signal\",(0-5)),(\"roam\",(0,1)),(\"battchg\",(0-5)),(\"callheld\",(0-2))"), "indicator order");
    struct hfp_call ring = { 1, 0, HFP_INCOMING, "+15550100123", "" }; hfp_ag_calls(&ag, &ring, 1);
    at(&ag, "ATA"); CHECK(has("ERROR") && !acts[0], "no answer before the SLC, even with a call ringing");
    at(&ag, "ATD5550100123;"); CHECK(has("ERROR") && !acts[0], "no dial before the SLC");
    reset(); hfp_ag_ring_tick(&ag); CHECK(!out_len, "no RING before the SLC");
    hfp_ag_calls(&ag, NULL, 0);
    at(&ag, "AT+CMER=3,0,0,1"); CHECK(ends_ok() && ag.slc, "SLC after CMER without three-way");
    struct hfp_ag t; connect(&t, 1, 0, 0xBF, NULL);
    CHECK(t.slc, "SLC after CHLD=? with three-way");
    struct hfp_ag u; hfp_ag_init(&u, &ops, NULL, 1, 0); at(&u, "AT+BRSF=191"); at(&u, "AT+CMER=3,0,0,1");
    CHECK(!u.slc, "with three-way on both sides the SLC waits for AT+CHLD=?");
    at(&u, "AT+CHLD=?"); CHECK(has("+CHLD: (0,1,2)") && u.slc, "CHLD list");
}

static void test_incoming_call(void)
{
    struct hfp_ag ag; connect(&ag, 0, 0, 0xBF, NULL);
    at(&ag, "AT+CLIP=1");
    struct hfp_call c = { 1, 0, HFP_INCOMING, "+15550100123", "" };
    reset(); hfp_ag_calls(&ag, &c, 1);
    CHECK(!strcmp(out, "\r\n+CIEV: 2,1\r\n"), "callsetup=1 only");
    reset(); hfp_ag_ring_tick(&ag);
    CHECK(!strcmp(out, "\r\nRING\r\n\r\n+CLIP: \"+15550100123\",145\r\n"), "RING and CLIP with international type");
    at(&ag, "ATA"); CHECK(!strcmp(acts, "answer:0:;") && ends_ok(), "answer");
    c.state = HFP_ACTIVE; reset(); hfp_ag_calls(&ag, &c, 1);
    CHECK(!strcmp(out, "\r\n+CIEV: 1,1\r\n\r\n+CIEV: 2,0\r\n"), "call=1 before callsetup=0");
    reset(); hfp_ag_ring_tick(&ag); CHECK(!out_len, "no RING once answered");
    at(&ag, "AT+CHUP"); CHECK(!strcmp(acts, "hangup:0:;"), "hang up");
    reset(); hfp_ag_calls(&ag, NULL, 0); CHECK(!strcmp(out, "\r\n+CIEV: 1,0\r\n"), "call=0");
    at(&ag, "AT+CHUP"); CHECK(has("ERROR") && !acts[0], "no call to hang up");
}

static void test_reject_and_national_number(void)
{
    struct hfp_ag ag; connect(&ag, 0, 0, 0xBF, NULL); at(&ag, "AT+CLIP=1");
    struct hfp_call c = { 1, 0, HFP_INCOMING, "5550100123", "" };
    hfp_ag_calls(&ag, &c, 1); reset(); hfp_ag_ring_tick(&ag);
    CHECK(has("+CLIP: \"5550100123\",129"), "national type 129");
    at(&ag, "AT+CHUP"); CHECK(!strcmp(acts, "hangup:0:;"), "reject while ringing");
    reset(); hfp_ag_calls(&ag, NULL, 0); CHECK(!strcmp(out, "\r\n+CIEV: 2,0\r\n"), "only callsetup=0 for a rejected call");
    struct hfp_call w = { 2, 0, HFP_INCOMING, "", "" }; at(&ag, "AT+CLIP=1"); hfp_ag_calls(&ag, &w, 1); reset(); hfp_ag_ring_tick(&ag);
    CHECK(!strcmp(out, "\r\nRING\r\n"), "withheld number: RING without CLIP");
}

static void test_outgoing_and_guard(void)
{
    struct hfp_ag ag; connect(&ag, 0, 0, 0xBF, NULL);
    at(&ag, "ATD+15550100124;"); CHECK(!strcmp(acts, "dial:0:+15550100124;") && ends_ok(), "dial from the headset");
    reset(); action_result = 3; hfp_ag_input(&ag, "ATD5550100125;\r", 15);
    CHECK(has("ERROR") && !has("OK"), "a dial the phone refuses (guard) is ERROR, never OK");
    at(&ag, "AT+CMEE=1"); reset(); action_result = 30; hfp_ag_input(&ag, "AT+BLDN\r", 8);
    CHECK(has("+CME ERROR: 30"), "extended error code passes through");
    at(&ag, "ATD>1;"); CHECK(has("ERROR") && !acts[0], "memory dialling not offered");
    at(&ag, "ATD12a4;"); CHECK(has("ERROR") && !acts[0], "invalid digits refused before the phone");
    at(&ag, "ATD123"); CHECK(has("ERROR") && !acts[0], "data call (no ;) refused");
    at(&ag, "ATD123456789012345678901234567890123;"); CHECK(has("ERROR") && !acts[0], "over 32 digits");
    struct hfp_call c = { 1, 1, HFP_DIALING, "+15550100124", "" };
    reset(); hfp_ag_calls(&ag, &c, 1); CHECK(!strcmp(out, "\r\n+CIEV: 2,2\r\n"), "callsetup=2");
    c.state = HFP_ALERTING; reset(); hfp_ag_calls(&ag, &c, 1); CHECK(!strcmp(out, "\r\n+CIEV: 2,3\r\n"), "callsetup=3");
    at(&ag, "ATD5550100126;"); CHECK(has("ERROR") && !acts[0], "second call refused without three-way");
    at(&ag, "AT+CLCC"); CHECK(has("+CLCC: 1,0,3,0,0,\"+15550100124\",145") && ends_ok(), "CLCC outgoing alerting");
    at(&ag, "AT+VTS=5"); CHECK(has("ERROR") && !acts[0], "no DTMF before the call is active");
    c.state = HFP_ACTIVE; hfp_ag_calls(&ag, &c, 1);
    at(&ag, "AT+VTS=#"); CHECK(!strcmp(acts, "dtmf:35:;"), "DTMF #");
    at(&ag, "AT+VTS=12"); CHECK(has("ERROR"), "one tone per command");
}

static void test_waiting_and_hold(void)
{
    struct hfp_ag ag; connect(&ag, 1, 0, 0xBF, NULL); at(&ag, "AT+CCWA=1");
    struct hfp_call c[2] = { { 1, 1, HFP_ACTIVE, "+15550100124", "" }, { 2, 0, HFP_WAITING, "+15550100127", "" } };
    hfp_ag_calls(&ag, c, 1); reset(); hfp_ag_calls(&ag, c, 2);
    CHECK(has("+CIEV: 2,1") && has("+CCWA: \"+15550100127\",145"), "waiting call announced once");
    reset(); hfp_ag_calls(&ag, c, 2); CHECK(!out_len, "no repeat");
    reset(); hfp_ag_ring_tick(&ag); CHECK(!out_len, "a waiting call does not RING");
    at(&ag, "AT+CHLD=2"); CHECK(!strcmp(acts, "chld:2:;"), "hold active, accept waiting");
    c[0].state = HFP_HELD; c[1].state = HFP_ACTIVE; reset(); hfp_ag_calls(&ag, c, 2);
    CHECK(!strcmp(out, "\r\n+CIEV: 2,0\r\n\r\n+CIEV: 7,1\r\n"), "callsetup 0 then callheld 1");
    c[1].state = HFP_HELD; reset(); hfp_ag_calls(&ag, c, 2); CHECK(!strcmp(out, "\r\n+CIEV: 7,2\r\n"), "all held: callheld 2");
    at(&ag, "AT+CHLD=3"); CHECK(has("ERROR") && !acts[0], "no conference: not offered");
}

static void test_indicators_and_bia(void)
{
    struct hfp_ag ag; hfp_ag_init(&ag, &ops, NULL, 0, 0);
    hfp_ag_network(&ag, 1, 4, 0, "Test");
    at(&ag, "AT+BRSF=0"); at(&ag, "AT+CIND?"); CHECK(has("+CIND: 0,0,1,4,0,0,0"), "values before CMER");
    at(&ag, "AT+CMER=3,0,0,1");
    reset(); hfp_ag_network(&ag, 1, 2, 1, "Test"); CHECK(!strcmp(out, "\r\n+CIEV: 4,2\r\n\r\n+CIEV: 5,1\r\n"), "signal and roam");
    at(&ag, "AT+BIA=,,,0"); CHECK(ends_ok(), "BIA");
    reset(); hfp_ag_network(&ag, 1, 3, 1, "Test"); CHECK(!out_len, "signal deactivated");
    at(&ag, "AT+BIA=0,0,1,1"); reset(); hfp_ag_battery(&ag, 9); CHECK(!strcmp(out, "\r\n+CIEV: 6,5\r\n"), "battchg clamped, still active");
    struct hfp_call c = { 1, 0, HFP_INCOMING, "", "" }; reset(); hfp_ag_calls(&ag, &c, 1);
    CHECK(has("+CIEV: 2,1"), "callsetup can never be deactivated");
    at(&ag, "AT+COPS=3,0"); at(&ag, "AT+COPS?"); CHECK(has("+COPS: 0,0,\"Test\""), "operator");
    struct hfp_ag off; hfp_ag_init(&off, &ops, NULL, 0, 0); at(&off, "AT+BRSF=0"); at(&off, "AT+CMER=3,0,0,0");
    reset(); hfp_ag_battery(&off, 3); CHECK(!out_len, "no events when CMER ind=0");
}

static void test_codec_negotiation(void)
{
    struct hfp_ag ag; connect(&ag, 0, 1, 0xBF, "AT+BAC=1,2");
    reset(); CHECK(hfp_ag_audio_connect(&ag) == 0 && !strcmp(out, "\r\n+BCS: 2\r\n") && !acts[0], "AG proposes mSBC, waits");
    at(&ag, "AT+BCS=2"); CHECK(ends_ok() && !strcmp(acts, "audio:2:;"), "confirmed: audio with mSBC");
    reset(); hfp_ag_audio_connect(&ag); CHECK(!out_len && !strcmp(acts, "audio:2:;"), "codec kept for the link");
    struct hfp_ag n; connect(&n, 0, 1, 0xBF, "AT+BAC=1");
    reset(); hfp_ag_audio_connect(&n); CHECK(!strcmp(out, "\r\n+BCS: 1\r\n"), "CVSD when the HF has no mSBC");
    at(&n, "AT+BCS=2"); CHECK(has("ERROR") && !acts[0], "wrong confirmation refused");
    struct hfp_ag x; connect(&x, 0, 0, 0xBF, "AT+BAC=1,2");
    reset(); hfp_ag_audio_connect(&x); CHECK(!out_len && !strcmp(acts, "audio:1:;"), "AG without mSBC: CVSD, no negotiation");
    struct hfp_ag y; connect(&y, 0, 1, 0x3F, NULL);
    reset(); hfp_ag_audio_connect(&y); CHECK(!strcmp(acts, "audio:1:;"), "HF without codec negotiation: CVSD");
    at(&ag, "AT+BAC=2"); CHECK(has("ERROR"), "CVSD is mandatory");
    at(&ag, "AT+BCC"); CHECK(has("OK") && has("+BCS: 2"), "HF asks for the codec connection");
}

static void test_volume_nrec_and_robustness(void)
{
    struct hfp_ag ag; connect(&ag, 0, 0, 0xBF, NULL);
    at(&ag, "AT+VGS=12"); CHECK(!strcmp(acts, "vgs:12:;"), "speaker gain");
    at(&ag, "AT+VGM=16"); CHECK(has("ERROR") && !acts[0], "gain over 15");
    reset(); hfp_ag_speaker_volume(&ag, 9); CHECK(!strcmp(out, "\r\n+VGS: 9\r\n"), "phone volume to the headset");
    struct hfp_ag q; connect(&q, 0, 0, 0x0F, NULL); reset(); hfp_ag_speaker_volume(&q, 9); CHECK(!out_len, "no remote volume support");
    at(&ag, "AT+NREC=0"); CHECK(!strcmp(acts, "nrec_off:0:;") && !ag.nrec, "noise reduction off on request");
    at(&ag, "at+clcc"); CHECK(ends_ok(), "lower case accepted");
    at(&ag, "AT+CPBR=?"); CHECK(has("ERROR"), "unknown command: ERROR, link stays");
    char big[300]; memset(big, 'A', sizeof big); reset(); hfp_ag_input(&ag, big, sizeof big); hfp_ag_input(&ag, "\r", 1);
    CHECK(has("ERROR") && !acts[0], "overlong line refused");
    char bia[260] = "AT+BIA="; for (int i = 0; i < 120; i++) strcat(bia, "1,"); strcat(bia, "\r");
    reset(); hfp_ag_input(&ag, bia, strlen(bia));
    CHECK(has("ERROR") && !has("OK"), "an overlong line is refused whole, not run truncated");
    at(&ag, "AT+CLCC"); CHECK(ends_ok(), "next line parsed normally after an overlong one");
    reset(); hfp_ag_input(&ag, "AT+VG", 5); hfp_ag_input(&ag, "S=3\rAT+VGM=4\r", 13);
    CHECK(!strcmp(acts, "vgs:3:;vgm:4:;"), "split and joined lines");
    at(&ag, "AT+CKPD=200"); CHECK(has("ERROR") && !acts[0], "HSP button with no call");
}

static void test_names(void)
{
    struct hfp_ag ag; connect(&ag, 1, 0, 0xBF, NULL); at(&ag, "AT+CLIP=1"); at(&ag, "AT+CCWA=1");
    struct hfp_call c[2] = { { 1, 0, HFP_INCOMING, "+15550100123", "Ann \"A\"\r\nATA" }, { 2, 0, HFP_WAITING, "5550100127", "Bob" } };
    hfp_ag_calls(&ag, c, 1); reset(); hfp_ag_ring_tick(&ag);
    CHECK(!strcmp(out, "\r\nRING\r\n\r\n+CLIP: \"+15550100123\",145,,,\"Ann  A   ATA\"\r\n"), "the name, as one field on one line");
    c[0].state = HFP_ACTIVE; reset(); hfp_ag_calls(&ag, c, 2);
    CHECK(has("+CCWA: \"5550100127\",129,1,\"Bob\"\r\n"), "a waiting call's name");
}

static void test_headset_battery(void)
{
    struct hfp_ag ag; hfp_ag_init(&ag, &ops, NULL, 0, 0); at(&ag, "AT+BRSF=447");
    at(&ag, "AT+BIND=1,2"); CHECK(!strcmp(out, "\r\nOK\r\n"), "the headset's indicators, before the SLC");
    at(&ag, "AT+BIND=?"); CHECK(has("+BIND: (2)") && ends_ok(), "ours");
    at(&ag, "AT+BIND?"); CHECK(has("+BIND: 2,1") && ends_ok(), "enabled");
    at(&ag, "AT+BIEV=2,85"); CHECK(!strcmp(acts, "battery:85:;") && ends_ok(), "HF indicator");
    at(&ag, "AT+BIEV=2,101"); CHECK(has("ERROR") && !acts[0], "over 100");
    at(&ag, "AT+BIEV=1,1"); CHECK(has("ERROR") && !acts[0], "an indicator not offered");
    at(&ag, "AT+XAPL=05AC-1234-0100,10"); CHECK(has("+XAPL=iPhone,") && ends_ok(), "battery reports asked for");
    at(&ag, "AT+IPHONEACCEV=2,2,1,1,6"); CHECK(!strcmp(acts, "battery:70:;") && ends_ok(), "Apple's report, not the first pair");
    at(&ag, "AT+IPHONEACCEV=1,1,12"); CHECK(!acts[0], "out of range");
    at(&ag, "AT+IPHONEACCEV=2000000000"); CHECK(!acts[0] && ends_ok(), "a count with nothing behind it");
    at(&ag, "AT+XEVENT=BATTERY,5,11,300,0"); CHECK(!strcmp(acts, "battery:50:;") && ends_ok(), "Plantronics' report");
    at(&ag, "AT+XEVENT=BATTERY,5,1"); CHECK(!acts[0], "no scale");
    at(&ag, "AT+XEVENT=USER-AGENT,X"); CHECK(!acts[0] && ends_ok(), "other events");
}

static void test_late_answers_and_codec_fallback(void)
{
    struct hfp_ag ag; connect(&ag, 0, 1, 0xBF, "AT+BAC=1,2");
    reset(); action_result = HFP_LATER;
    size_t n = hfp_ag_input(&ag, "AT+BLDN\rAT+CLCC\r", 16);
    CHECK(n == 8 && !out_len && !strcmp(acts, "redial:0:;"), "nothing is said or taken before the phone's word");
    CHECK(!hfp_ag_input(&ag, "AT+CLCC\r", 8) && !out_len, "still nothing");
    hfp_ag_answer(&ag, 3); CHECK(has("ERROR") && !has("OK"), "its refusal");
    reset(); hfp_ag_answer(&ag, 0); CHECK(!out_len, "one answer for one command");
    CHECK(hfp_ag_input(&ag, "AT+CLCC\r", 8) == 8 && ends_ok(), "then the next command");
    reset(); action_result = 0; hfp_ag_audio_connect(&ag); CHECK(has("+BCS: 2"), "wide band offered");
    at(&ag, "AT+BAC=1"); CHECK(has("OK") && has("+BCS: 1"), "taken back by the headset: narrow band offered");
    at(&ag, "AT+BCS=1"); CHECK(!strcmp(acts, "audio:1:;"), "and used");
    struct hfp_ag f; connect(&f, 0, 1, 0xBF, "AT+BAC=1,2"); hfp_ag_audio_connect(&f); at(&f, "AT+BCS=2");
    hfp_ag_narrow_band(&f); reset(); hfp_ag_audio_connect(&f); CHECK(has("+BCS: 1"), "a wide band link that failed: narrow band");
}

int main(void)
{
    test_names(); test_headset_battery(); test_late_answers_and_codec_fallback();
    test_slc_and_features(); test_incoming_call(); test_reject_and_national_number(); test_outgoing_and_guard();
    test_waiting_and_hold(); test_indicators_and_bia(); test_codec_negotiation(); test_volume_nrec_and_robustness();
    printf("%d/%d checks passed\n", checks - failures, checks);
    return failures != 0;
}
