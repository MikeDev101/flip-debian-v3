/* Hands-Free Profile audio gateway core (HFP 1.7, AG role): the AT dialogue with a headset or car kit over an
 * RFCOMM channel that BlueZ hands over (Profile1 NewConnection). Pure logic, no I/O: bytes in, lines out through
 * callbacks, phone actions out through one callback whose result decides OK or ERROR. One instance per link. */
#ifndef HFP_AG_H
#define HFP_AG_H
#include <stddef.h>

enum hfp_call_state { HFP_ACTIVE = 0, HFP_HELD = 1, HFP_DIALING = 2, HFP_ALERTING = 3, HFP_INCOMING = 4, HFP_WAITING = 5 };
struct hfp_call { int index; int outgoing; enum hfp_call_state state; char number[33], name[64]; };   /* name: "" when not known */

enum hfp_action {
    HFP_DO_ANSWER, HFP_DO_HANGUP, HFP_DO_DIAL, HFP_DO_REDIAL, HFP_DO_DTMF, HFP_DO_CHLD,
    HFP_DO_SPEAKER_GAIN, HFP_DO_MIC_GAIN, HFP_DO_NREC_OFF, HFP_DO_AUDIO_CONNECT, HFP_DO_HEADSET_BATTERY,
};
/* Return 0 when the phone accepted the action (the AG replies OK), a CME error code otherwise (3 not allowed,
 * 30 no service, ...), HFP_LATER when the phone has yet to say: hfp_ag_answer() then gives the reply, and no input is
 * taken until it does. HEADSET_BATTERY is a report (0..100), its result unused. For DIAL the number has passed only syntax checks: the phone applies its own dial guard. */
enum { HFP_LATER = -1 };
struct hfp_ag_ops {
    void (*send)(void *ctx, const char *bytes, size_t len);
    int (*action)(void *ctx, enum hfp_action what, int value, const char *number);
};

#define HFP_AG_MAX_CALLS 4
struct hfp_ag {
    const struct hfp_ag_ops *ops; void *ctx;
    int ag_features, hf_features, three_way;
    int slc, events, clip, ccwa, cmee, nrec;
    int hf_msbc, codec, pending_codec;                 /* codec: 1 CVSD, 2 mSBC; 0 = not negotiated yet */
    int ind[7], ind_active;                            /* indicator values (order of AT+CIND=?) and BIA mask */
    struct hfp_call calls[HFP_AG_MAX_CALLS]; int ncalls;
    char operator_name[17];
    char line[128]; size_t used; int overflow, waiting;
};
enum { IND_CALL, IND_CALLSETUP, IND_SERVICE, IND_SIGNAL, IND_ROAM, IND_BATTCHG, IND_CALLHELD };

/* three_way: the phone supports call waiting and hold (+CHLD); msbc: the audio path can do wide band. */
void hfp_ag_init(struct hfp_ag *ag, const struct hfp_ag_ops *ops, void *ctx, int three_way, int msbc);
size_t hfp_ag_input(struct hfp_ag *ag, const char *bytes, size_t len);   /* how much was taken: less while an answer is owed */
void hfp_ag_answer(struct hfp_ag *ag, int result);
void hfp_ag_narrow_band(struct hfp_ag *ag);            /* a wide band link was refused: CVSD from now on */
/* Phone state: the full call list each time it changes (as AT+CLCC would report it). */
void hfp_ag_calls(struct hfp_ag *ag, const struct hfp_call *calls, int n);
void hfp_ag_network(struct hfp_ag *ag, int service, int signal_0_5, int roaming, const char *operator_name);
void hfp_ag_battery(struct hfp_ag *ag, int level_0_5);
void hfp_ag_ring_tick(struct hfp_ag *ag);              /* every 3 s while a call is incoming (not waiting) */
void hfp_ag_speaker_volume(struct hfp_ag *ag, int gain_0_15);   /* volume changed on the phone */
int hfp_ag_audio_connect(struct hfp_ag *ag);           /* the phone wants audio on the headset: 0 started */
#endif
