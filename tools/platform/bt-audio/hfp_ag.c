/* See hfp_ag.h. Behaviour follows the HFP 1.7 AG procedures and the order the stock (Fluoride) AG uses for the
 * indicators: call, callsetup, service, signal, roam, battchg, callheld. */
#include "hfp_ag.h"
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { AG_3WAY = 1, AG_ECNR = 2, AG_REJECT = 32, AG_ECS = 64, AG_EXT_ERR = 256, AG_CODEC_NEG = 512, AG_HF_IND = 1024 };
enum { HF_3WAY = 2, HF_REMOTE_VOL = 16, HF_CODEC_NEG = 128 };
enum { HF_IND_BATTERY = 2 };                        /* the assigned number of the battery level indicator */
static const char *const IND_NAMES[7] = { "call", "callsetup", "service", "signal", "roam", "battchg", "callheld" };
static const char *const IND_RANGES[7] = { "(0,1)", "(0-3)", "(0,1)", "(0-5)", "(0,1)", "(0-5)", "(0-2)" };

static void put(struct hfp_ag *ag, const char *text)
{
    char buf[200]; int n = snprintf(buf, sizeof buf, "\r\n%s\r\n", text);
    if (n > 0) ag->ops->send(ag->ctx, buf, (size_t)n < sizeof buf ? (size_t)n : sizeof buf - 1);
}
static void ok(struct hfp_ag *ag) { put(ag, "OK"); }
static void error(struct hfp_ag *ag, int cme)
{
    char b[32];
    if (ag->cmee) { snprintf(b, sizeof b, "+CME ERROR: %d", cme); put(ag, b); } else put(ag, "ERROR");
}
static void reply(struct hfp_ag *ag, int result)
{
    if (result == HFP_LATER) ag->waiting = 1; else if (result) error(ag, result); else ok(ag);
}
void hfp_ag_answer(struct hfp_ag *ag, int result)
{
    if (!ag->waiting) return;
    ag->waiting = 0;
    reply(ag, result);
}
static int act(struct hfp_ag *ag, enum hfp_action what, int value, const char *number)
{
    return ag->ops->action(ag->ctx, what, value, number);
}

void hfp_ag_init(struct hfp_ag *ag, const struct hfp_ag_ops *ops, void *ctx, int three_way, int msbc)
{
    memset(ag, 0, sizeof *ag);
    ag->ops = ops; ag->ctx = ctx; ag->three_way = three_way;
    ag->ag_features = AG_ECNR | AG_REJECT | AG_ECS | AG_EXT_ERR | AG_HF_IND | (three_way ? AG_3WAY : 0) | (msbc ? AG_CODEC_NEG : 0);
    ag->ind_active = 0x7f; ag->nrec = 1;
}

static int has_call(const struct hfp_ag *ag, enum hfp_call_state s)
{
    for (int i = 0; i < ag->ncalls; i++) if (ag->calls[i].state == s) return 1;
    return 0;
}
static void derive(const struct hfp_ag *ag, int out[3])
{
    int active = has_call(ag, HFP_ACTIVE), held = has_call(ag, HFP_HELD);
    out[0] = active || held;
    out[1] = has_call(ag, HFP_INCOMING) || has_call(ag, HFP_WAITING) ? 1 : has_call(ag, HFP_DIALING) ? 2 : has_call(ag, HFP_ALERTING) ? 3 : 0;
    out[2] = held ? (active ? 1 : 2) : 0;
}
static void ciev(struct hfp_ag *ag, int which, int value)
{
    if (ag->ind[which] == value) return;
    ag->ind[which] = value;
    /* call, callsetup and callheld cannot be deactivated (HFP 1.7 4.35) */
    int always = which == IND_CALL || which == IND_CALLSETUP || which == IND_CALLHELD;
    if (!ag->slc || !ag->events || (!always && !(ag->ind_active & (1 << which)))) return;
    char b[32]; snprintf(b, sizeof b, "+CIEV: %d,%d", which + 1, value); put(ag, b);
}

static int number_type(const char *n) { return n[0] == '+' ? 145 : 129; }
/* "NUMBER",TYPE and what stands between it and the name the phone knows for it, when it knows one. */
static void put_caller(struct hfp_ag *ag, const char *result, const struct hfp_call *call, const char *between)
{
    char b[160];
    int n = snprintf(b, sizeof b, "%s: \"%s\",%d", result, call->number, number_type(call->number));
    if (call->name[0]) snprintf(b + n, sizeof b - (size_t)n, "%s\"%s\"", between, call->name);
    put(ag, b);
}

void hfp_ag_calls(struct hfp_ag *ag, const struct hfp_call *calls, int n)
{
    if (n < 0) n = 0;
    if (n > HFP_AG_MAX_CALLS) n = HFP_AG_MAX_CALLS;
    int had_waiting = has_call(ag, HFP_WAITING);
    if (n) memcpy(ag->calls, calls, sizeof *calls * (size_t)n);
    ag->ncalls = n;
    for (int i = 0; i < n; i++) {
        struct hfp_call *k = &ag->calls[i];
        k->number[sizeof k->number - 1] = k->name[sizeof k->name - 1] = 0;
        for (char *c = k->name; *c; c++) if ((unsigned char)*c < 32 || *c == 127 || *c == '"') *c = ' ';   /* one quoted field */
    }
    int v[3]; derive(ag, v);
    /* A call that connects is reported before its setup ends; a call that ends is reported last. */
    if (v[0]) ciev(ag, IND_CALL, 1);
    ciev(ag, IND_CALLSETUP, v[1]);
    ciev(ag, IND_CALLHELD, v[2]);
    if (!v[0]) ciev(ag, IND_CALL, 0);
    if (!had_waiting && ag->slc && ag->ccwa)
        for (int i = 0; i < n; i++)
            if (ag->calls[i].state == HFP_WAITING) put_caller(ag, "+CCWA", &ag->calls[i], ",1,");       /* class 1: voice */
}

void hfp_ag_network(struct hfp_ag *ag, int service, int signal, int roaming, const char *name)
{
    ciev(ag, IND_SERVICE, !!service);
    ciev(ag, IND_SIGNAL, signal < 0 ? 0 : signal > 5 ? 5 : signal);
    ciev(ag, IND_ROAM, !!roaming);
    snprintf(ag->operator_name, sizeof ag->operator_name, "%s", name ? name : "");
}
void hfp_ag_battery(struct hfp_ag *ag, int level) { ciev(ag, IND_BATTCHG, level < 0 ? 0 : level > 5 ? 5 : level); }

void hfp_ag_ring_tick(struct hfp_ag *ag)
{
    if (!ag->slc) return;
    for (int i = 0; i < ag->ncalls; i++)
        if (ag->calls[i].state == HFP_INCOMING) {
            put(ag, "RING");
            if (ag->clip && ag->calls[i].number[0]) put_caller(ag, "+CLIP", &ag->calls[i], ",,,");       /* no subaddress */
            return;
        }
}

void hfp_ag_speaker_volume(struct hfp_ag *ag, int gain)
{
    if (!ag->slc || !(ag->hf_features & HF_REMOTE_VOL) || gain < 0 || gain > 15) return;
    char b[16]; snprintf(b, sizeof b, "+VGS: %d", gain); put(ag, b);
}

static int codec_negotiation(const struct hfp_ag *ag)
{
    return (ag->ag_features & AG_CODEC_NEG) && (ag->hf_features & HF_CODEC_NEG);
}
int hfp_ag_audio_connect(struct hfp_ag *ag)
{
    if (!ag->slc) return -1;
    if (codec_negotiation(ag) && !ag->codec) {          /* AG picks; the HF confirms with AT+BCS */
        ag->pending_codec = ag->hf_msbc ? 2 : 1;
        char b[16]; snprintf(b, sizeof b, "+BCS: %d", ag->pending_codec); put(ag, b);
        return 0;
    }
    return act(ag, HFP_DO_AUDIO_CONNECT, ag->codec ? ag->codec : 1, NULL);
}

void hfp_ag_narrow_band(struct hfp_ag *ag) { ag->hf_msbc = 0; ag->codec = ag->pending_codec = 0; }

/* The headset's own battery, 0..100, from whichever of the four ways it uses. */
static void headset_battery(struct hfp_ag *ag, int percent)
{
    act(ag, HFP_DO_HEADSET_BATTERY, percent < 0 ? 0 : percent > 100 ? 100 : percent, NULL);
}
/* Apple's AT+IPHONEACCEV=<count>,<key>,<value>,...: key 1 is the battery, 0..9 for ten steps. */
static void accessory_event(struct hfp_ag *ag, const char *s)
{
    int count, used, key, value;
    if (sscanf(s, "%d%n", &count, &used) != 1) { error(ag, 4); return; }
    for (s += used; count-- > 0 && sscanf(s, ",%d,%d%n", &key, &value, &used) == 2; s += used)
        if (key == 1 && value >= 0 && value <= 9) headset_battery(ag, (value + 1) * 10);
    ok(ag);
}

static int valid_number(const char *s)
{
    size_t n = strlen(s);
    if (!n || n > 32) return 0;
    for (size_t i = 0; i < n; i++)
        if (!(isdigit((unsigned char)s[i]) || s[i] == '*' || s[i] == '#' || (s[i] == '+' && i == 0))) return 0;
    return 1;
}
static int parse_int(const char *s, int lo, int hi, int *out)
{
    char *end; long v = strtol(s, &end, 10);
    if (end == s || *end || v < lo || v > hi) return 0;
    *out = (int)v; return 1;
}
static void maybe_slc(struct hfp_ag *ag)
{
    /* Established after AT+CMER, or after AT+CHLD=? when both sides support three-way calling (HFP 1.7 4.2.1.6). */
    if (!(ag->three_way && (ag->hf_features & HF_3WAY))) ag->slc = 1;
}

static void command(struct hfp_ag *ag, char *c)
{
    for (char *p = c; *p && *p != '=' && *p != '?'; p++) *p = (char)toupper((unsigned char)*p);
    char b[160]; int v;
    if (!strncmp(c, "AT+BRSF=", 8)) {
        if (!parse_int(c + 8, 0, 0xffff, &v)) { error(ag, 4); return; }
        ag->hf_features = v; snprintf(b, sizeof b, "+BRSF: %d", ag->ag_features); put(ag, b); ok(ag);
    } else if (!strncmp(c, "AT+BAC=", 7)) {
        int cvsd = 0; ag->hf_msbc = 0;
        for (char *t = strtok(c + 7, ","); t; t = strtok(NULL, ","))
            if (parse_int(t, 0, 255, &v)) { cvsd |= v == 1; ag->hf_msbc |= v == 2; }
        if (!cvsd) { error(ag, 4); return; }                  /* CVSD is mandatory */
        int again = ag->pending_codec;                        /* the headset refuses the codec offered: offer another */
        ag->codec = ag->pending_codec = 0; ok(ag);
        if (again) hfp_ag_audio_connect(ag);
    } else if (!strcmp(c, "AT+CIND=?")) {
        int n = snprintf(b, sizeof b, "+CIND: ");
        for (int i = 0; i < 7; i++) n += snprintf(b + n, sizeof b - (size_t)n, "%s(\"%s\",%s)", i ? "," : "", IND_NAMES[i], IND_RANGES[i]);
        put(ag, b); ok(ag);
    } else if (!strcmp(c, "AT+CIND?")) {
        int d[3]; derive(ag, d); ag->ind[IND_CALL] = d[0]; ag->ind[IND_CALLSETUP] = d[1]; ag->ind[IND_CALLHELD] = d[2];
        snprintf(b, sizeof b, "+CIND: %d,%d,%d,%d,%d,%d,%d", ag->ind[0], ag->ind[1], ag->ind[2], ag->ind[3], ag->ind[4], ag->ind[5], ag->ind[6]);
        put(ag, b); ok(ag);
    } else if (!strncmp(c, "AT+CMER=", 8)) {
        int mode, ind; char *s = c + 8;           /* 3,0,0,<ind>[,...] */
        if (sscanf(s, "%d,%*d,%*d,%d", &mode, &ind) != 2 || mode != 3) { error(ag, 4); return; }
        ag->events = ind == 1; ok(ag);
        if (ag->events) maybe_slc(ag);
    } else if (!strcmp(c, "AT+CHLD=?")) {
        if (!ag->three_way) { error(ag, 4); return; }
        put(ag, "+CHLD: (0,1,2)"); ok(ag); ag->slc = 1;
    } else if (!strcmp(c, "AT+BIND=?")) {
        put(ag, "+BIND: (2)"); ok(ag);
    } else if (!strcmp(c, "AT+BIND?")) {
        put(ag, "+BIND: 2,1"); ok(ag);
    } else if (!strncmp(c, "AT+BIND=", 8)) {
        ok(ag);                                    /* the headset's list; of it only the battery is used */
    } else if (!strncmp(c, "AT+BIEV=", 8)) {
        int which;
        if (sscanf(c + 8, "%d,%d", &which, &v) != 2 || which != HF_IND_BATTERY || v < 0 || v > 100) { error(ag, 4); return; }
        headset_battery(ag, v); ok(ag);
    } else if (!strncmp(c, "AT+XAPL=", 8)) {
        put(ag, "+XAPL=iPhone,2"); ok(ag);         /* 2: battery reports are wanted; headsets send them to this name only */
    } else if (!strncmp(c, "AT+IPHONEACCEV=", 15)) {
        accessory_event(ag, c + 15);
    } else if (!strncmp(c, "AT+XEVENT=", 10)) {
        int level, levels;                         /* Plantronics: BATTERY,<level>,<levels>,... */
        if (sscanf(c + 10, "BATTERY,%d,%d", &level, &levels) == 2 && levels > 1 && level >= 0 && level < levels)
            headset_battery(ag, level * 100 / (levels - 1));
        ok(ag);
    } else if (!ag->slc) {
        error(ag, 3);                              /* nothing else before the service level connection */
    } else if (!strncmp(c, "AT+CHLD=", 8)) {
        if (!ag->three_way || !parse_int(c + 8, 0, 2, &v)) { error(ag, 4); return; }
        reply(ag, act(ag, HFP_DO_CHLD, v, NULL));
    } else if (!strcmp(c, "ATA") || !strcmp(c, "AT+CKPD=200")) {
        if (has_call(ag, HFP_INCOMING)) reply(ag, act(ag, HFP_DO_ANSWER, 0, NULL));
        else if (c[2] == '+' && ag->ncalls) reply(ag, act(ag, HFP_DO_HANGUP, 0, NULL));   /* headset button */
        else error(ag, 3);
    } else if (!strcmp(c, "AT+CHUP")) {
        if (ag->ncalls) reply(ag, act(ag, HFP_DO_HANGUP, 0, NULL)); else error(ag, 3);
    } else if (c[0] == 'A' && c[1] == 'T' && c[2] == 'D') {
        size_t n = strlen(c);
        if (n < 5 || c[n - 1] != ';' || c[3] == '>') { error(ag, 4); return; }   /* memory dialling: not offered */
        c[n - 1] = 0;
        if (!valid_number(c + 3)) { error(ag, 4); return; }
        if (ag->ncalls && !ag->three_way) { error(ag, 3); return; }
        reply(ag, act(ag, HFP_DO_DIAL, 0, c + 3));
    } else if (!strcmp(c, "AT+BLDN")) {
        if (ag->ncalls && !ag->three_way) { error(ag, 3); return; }
        reply(ag, act(ag, HFP_DO_REDIAL, 0, NULL));
    } else if (!strncmp(c, "AT+VTS=", 7)) {
        char d = c[7];
        if (!has_call(ag, HFP_ACTIVE) || c[8] || !(isdigit((unsigned char)d) || d == '*' || d == '#' || (d >= 'A' && d <= 'D'))) { error(ag, 3); return; }
        reply(ag, act(ag, HFP_DO_DTMF, d, NULL));
    } else if (!strncmp(c, "AT+VGS=", 7) || !strncmp(c, "AT+VGM=", 7)) {
        if (!parse_int(c + 7, 0, 15, &v)) { error(ag, 4); return; }
        reply(ag, act(ag, c[5] == 'S' ? HFP_DO_SPEAKER_GAIN : HFP_DO_MIC_GAIN, v, NULL));
    } else if (!strncmp(c, "AT+CLIP=", 8) || !strncmp(c, "AT+CCWA=", 8) || !strncmp(c, "AT+CMEE=", 8)) {
        if (!parse_int(c + 8, 0, 1, &v)) { error(ag, 4); return; }
        if (c[4] == 'L') ag->clip = v; else if (c[4] == 'C') ag->ccwa = v; else ag->cmee = v;   /* CLIP, CCWA, CMEE */
        ok(ag);
    } else if (!strcmp(c, "AT+NREC=0")) {
        if (!(ag->ag_features & AG_ECNR)) { error(ag, 4); return; }
        int r = act(ag, HFP_DO_NREC_OFF, 0, NULL); if (!r) ag->nrec = 0; reply(ag, r);
    } else if (!strncmp(c, "AT+BIA=", 7)) {
        int i = 0; char *s = c + 7;
        for (;;) {                                        /* empty fields keep their setting */
            if (*s == '0' || *s == '1') { if (i < 7) ag->ind_active = (ag->ind_active & ~(1 << i)) | ((*s - '0') << i); s++; }
            if (*s != ',') break;
            s++; i++;
        }
        ok(ag);
    } else if (!strcmp(c, "AT+CLCC")) {
        for (int i = 0; i < ag->ncalls; i++) {
            const struct hfp_call *k = &ag->calls[i];
            snprintf(b, sizeof b, "+CLCC: %d,%d,%d,0,0,\"%s\",%d", k->index, k->outgoing ? 0 : 1, k->state, k->number, number_type(k->number));
            put(ag, b);
        }
        ok(ag);
    } else if (!strcmp(c, "AT+COPS=3,0")) {
        ok(ag);
    } else if (!strcmp(c, "AT+COPS?")) {
        snprintf(b, sizeof b, "+COPS: 0,0,\"%s\"", ag->operator_name); put(ag, b); ok(ag);
    } else if (!strcmp(c, "AT+CNUM") || !strcmp(c, "AT+BTRH?")) {
        ok(ag);                                           /* no subscriber number, no response-and-hold */
    } else if (!strcmp(c, "AT+BCC")) {
        if (!codec_negotiation(ag)) { error(ag, 4); return; }
        ok(ag); ag->codec = 0; hfp_ag_audio_connect(ag);
    } else if (!strncmp(c, "AT+BCS=", 7)) {
        if (!ag->pending_codec || !parse_int(c + 7, 1, 2, &v) || v != ag->pending_codec) { error(ag, 3); ag->pending_codec = 0; return; }
        ok(ag); ag->codec = v; ag->pending_codec = 0;
        act(ag, HFP_DO_AUDIO_CONNECT, v, NULL);
    } else {
        error(ag, 4);
    }
}

size_t hfp_ag_input(struct hfp_ag *ag, const char *bytes, size_t len)
{
    size_t i = 0;
    for (; i < len && !ag->waiting; i++) {
        char ch = bytes[i];
        if (ch == '\r' || ch == '\n') {
            if (ag->overflow) error(ag, 4);
            else if (ag->used) { ag->line[ag->used] = 0; command(ag, ag->line); }
            ag->used = 0; ag->overflow = 0;
        } else if (ag->used + 1 < sizeof ag->line) ag->line[ag->used++] = ch;
        else ag->overflow = 1;
    }
    return i;
}
