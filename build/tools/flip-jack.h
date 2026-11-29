/* The wired jack as the stock framework sees it, shared by the audio owner (flip-audiod.c) and the interface
 * (shell.c): stock WiredAccessoryManager.notifyWiredAccessoryChanged (services.jar) takes SW_HEADPHONE_INSERT,
 * SW_MICROPHONE_INSERT and SW_LINEOUT_INSERT; the microphone alone or with headphones is a headset (BIT_HEADSET,
 * AUDIO_DEVICE_OUT_WIRED_HEADSET = 4, with AUDIO_DEVICE_IN_WIRED_HEADSET), headphones alone are headphones
 * (BIT_HEADSET_NO_MIC, AUDIO_DEVICE_OUT_WIRED_HEADPHONE = 8), anything else nothing (line out has no port in the
 * stock audio_policy_configuration.xml). The MT6357 driver reports a 4-pole plug as the microphone switch alone
 * (kernel drivers/misc/mediatek/accdet/mt6357/accdet.c, send_accdet_status_event). SWITCHES: bit N = switch N. */
#ifndef FLIP_JACK_H
#define FLIP_JACK_H
#include <linux/input.h>
enum { FLIP_JACK_NONE = 0, FLIP_JACK_HEADSET = 4, FLIP_JACK_HEADPHONE = 8 };
static inline int flip_jack_device(unsigned switches)
{
    switch (switches & ((1u << SW_HEADPHONE_INSERT) | (1u << SW_MICROPHONE_INSERT) | (1u << SW_LINEOUT_INSERT))) {
    case 1u << SW_HEADPHONE_INSERT: return FLIP_JACK_HEADPHONE;
    case 1u << SW_MICROPHONE_INSERT:
    case (1u << SW_HEADPHONE_INSERT) | (1u << SW_MICROPHONE_INSERT): return FLIP_JACK_HEADSET;
    default: return FLIP_JACK_NONE;
    }
}
#endif
