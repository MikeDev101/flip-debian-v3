# Visual voicemail (Vortex V3)

The Voicemail app lists voicemails with caller, time and length, plays them in place, and calls back, sends a message or deletes from Options. Without it (carrier has none, or turned
off) the app still calls voicemail, and holding 1 always does.

## Parts

| Part | What it does |
|---|---|
| `vvmd` 1.1 (Debian's source, GPL-2.0-or-later) | The carrier protocols and the mailbox (IMAP over TLS). Built by `tools/telephony/visual-voicemail/build.sh` with `vvmd.patch`, our mailbox side (`flip-service.c`) and our plugin (`flip.c`) in the place of its ModemManager one |
| `vortex-vvmd.service` | Runs it as `flip-ui`, started by D-Bus on a call; it ends after 30 s with nothing to do. Files in `/var/lib/flip/vvm`: `state`, `list`, and vvmd's store |
| `flip-vvm` (root, through flip-hookd) | Which SIM and carrier, the texts to the carrier, handing over the carrier's texts |
| `voicemail_mstore.py`, `vortex-voicemail-sync` | T-Mobile US's own service, in the place of vvmd (below) |
| `message_store.py` | Keeps the carrier's texts (`//VVM:STATUS:`, `//VVM:SYNC:`, `STATE?state=`, `MBOXUPDATE?m=`) out of Messages. The status text holds the mailbox password: its PDUs are not kept, and the text itself goes once vvmd has it |
| `build/gui/visual_voicemail.c` | The app, the alert, the outer display; `voicemail_notice.c` the icon and the row in Notifications |

vvmd's own plugin was not used because it takes texts and mobile data from ModemManager; here the texts are in the phone's own store, and the mailbox is reached over Wi-Fi as well.

## Turning on

`Turn on visual voicemail` sends one text to the carrier (such as `Activate:dt=6` to 127 for Mint Mobile). The carrier answers with a text naming the mailbox. Until then: "Waiting for carrier"
and "Ask carrier again". Turning off tells the carrier first (otherwise it would go on announcing voicemails only this way), then removes the mailbox data and copies from the phone.

Carrier settings: the stock carrier configuration if it names them, else `carriers.json` (from mobile-broadband-provider-info, by `make-carriers.py`): T-Mobile, Mint Mobile, Ting,
AT&T, FirstNet and Verizon in the US, Bouygues and Free in France, Iliad in Italy, Vodafone in Australia. Not possible: OMTP mailboxes (vvmd cannot ask for one), and setting up
a line at Verizon that never had it (vvm3's self-provisioning is left out).

## T-Mobile US

T-Mobile opens no mailbox the old way any more: `Activate:dt=6` to 122 is answered `st=B` (blocked), `STATUS:dt=6` with "provisioned" and no login (this phone, 2026-12-29; Android users see the same,
GrapheneOS os-issue-tracker 1951). Its replacement is JSON over HTTPS at `wsg.t-mobile.com`, not documented by T-Mobile; written up by
[tmovvm](https://github.com/chenxiaolong/tmovvm/blob/master/PROTOCOL.md). `flip-vvm` uses it for every SIM whose settings name CVVM and 122:

- The login is the SIM's (GBA), with flip-ut's connection and key server. The key is derived for `wsg.t-mobile.com` and security `010001002F`, whatever cipher is used and although the challenge names an inner host.
- `on` sets `vvmon` in the profile; T-Mobile does not let it be turned off again, so `off` only forgets it here. No text is sent.
- An exchange runs in `vortex-voicemail-sync.service`, started by its path unit when `/run/flip-vvm/wanted` appears: after the carrier's message waiting indication (or a text to port 1808), when Voicemail is
  opened, and after heard or delete. One that fails is tried again after 1, 5, 15 and 60 minutes, then at the next occasion.
- The sounds and what the service has not been told yet are in `/var/lib/flip/vvm/mstore/<SIM>/`; `state` and `list` are the same two files as with vvmd.

## Rules

- **Voicemails stay with the carrier until deleted on the phone.** vvmd normally empties the mailbox while downloading. Heard and deleted go both ways, also after time without service.
- A login the carrier refuses is not tried again by itself; the carrier may lock the mailbox.
- A mailbox text from an ordinary phone number counts only while an answer is awaited: it could name a stranger's server.
- One alert (message tone, vibration, notice, outer display) for what came in one go. If the mailbox cannot be reached, the announcement itself still alerts: "New voicemail. No connection".

## Tests

- `tools/telephony/visual-voicemail/test.sh`: real vvmd (with sanitizers), Dovecot over TLS and D-Bus in a container; one test goes from the carrier's PDUs to the list and back.
- `tests/test_visual_voicemail.py`: store, `flip-vvm`, the text to the carrier. `tests/test_voicemail_mstore.py`: T-Mobile's service, with a stand-in that checks the login. `tests/test_voicemail_ui.py`: the app on the ARM interface. Captures 1212 to 1233.

- On the phone, 2026-12-30, with a real voicemail at T-Mobile: turned on, listed 25 s later with caller, time and length, played, and marked heard at T-Mobile (its waiting mark went to 0).

## Next

Call screening, an answering machine on the phone and transcripts: [plan](call-screening-plan.md).

## Open

- The alert for a new voicemail and Delete were verified by the owner on the phone (2026-12-30). Not yet on the phone: no connection. No carrier with a vvmd mailbox has been tried; Mint Mobile (127) may have closed its own as T-Mobile did.
- T-Mobile's texts come to application port 1808 (stock asks from there too; an ordinary text to 122 was answered as well).
- Playback uses the loudspeaker route like voice notes; no earpiece choice. Greetings and the mailbox PIN are not offered. No transcripts.
- When automatic suspend comes, a sync must hold the phone awake; today the phone does not suspend.
