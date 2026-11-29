# Why the stock RIL must power the SIM itself

If anything powers the SIM and loads its records **before** the stock RIL listens (as the bootstrap frontend did), the
RIL never learns the card type or that SMS is ready: `isSimInsert: 0`, an emergency list without 112 and 911, request 90
parked with "SMS Md isn't ready yet". This is why the radio starts in stock's order ([Q](Q-ril-first-boot-order.md)).
Evidence from libmtk-ril:

| State inside the RIL | Its only source | Recovery path if missed |
|---|---|---|
| Card type / "SIM inserted" (drives `DefaultEccNumberSource::update`, i.e. 112/911 in the list; `isSimInsert` in the XML source) | modem URCs `+EUSIM:` / `+ESIMS:` handled in `RmcCommSimUrcHandler::handleUrc` @0x18f18e (needHandle @0x18ef76). There is no `AT+EUSIM?` query anywhere in the library | none |
| SMS modem ready (`RtcGsmSmsController` flag at +0x71; gates every queued SMS-domain request, including cell-broadcast config 90/91) | modem URC **`+EIND: 1`** → `RmcCommSmsUrcHandler::onHandleUrc` @0x23cc18 → RIL URC 3012 `SMS_READY_NOTIFICATION` → flag set and property `vendor.sms.md.ready=1` (@0x22dbf0) | none: the constructor **resets** `vendor.sms.md.ready` to 0 (@0x22d0c4) and nothing queries the modem |
| Phonebook ready | `+EIND: 2` / `+EIND: 32` (`RmcPhbURCHandler`) | none |

These URCs are emitted **once**, when the SIM is powered and initialised. Stock order (constructor of
`RmcRadioRequestHandler` @0x24af80, i.e. the RIL's own start-up on the first AT channel):
`ATE0Q0V1`, `AT+CMEE=1`, `AT+CMER=1,0,0,2,0`, `AT+ICCID=1`, **`AT+ESIMS=1`** (enable SIM status URCs), …,
then **`AT+ESIMS`** (power the SIM) unless the modem advertises `POWER_ON_WITHOUT_ESIMS`, and only later, on the
framework's radio-power request, `AT+EFUN=1`. So on stock the RIL is always listening before the SIM is powered.
A stock rild that restarts abnormally does not rely on replay either: `muxreport` resets the modem and the
restarted RIL sends `AT+EBOOT=1` (silent reboot, no PIN prompt); see [Q](Q-ril-first-boot-order.md).

In the bootstrap order, `flip-modem` sends the same commands through its own frontend (including `AT+ESIMS=1` and
`AT+EFUN=1`), reads the SIM, sets APNs and starts IMS, and only then hands over to the stock RIL. The SIM's one-time URCs
have gone to the bootstrap frontend; the RIL starts with a powered, initialised SIM and never hears them: no card type,
so the default emergency source is never updated (the list holds only the four XML additions); the SMS-ready flag false,
so request 90 is parked for good. Measured on the phone: 4 of 6 emergency numbers, SMS not ready, alert channels not
applied in that order; 6 of 6, SMS ready and channels applied with the stock RIL first.

## Other ways out, not taken

- Re-power the SIM through the RIL once it serves (`AT+ESIMPOWER=0` then `=1`, the command stock's own
  `handleSetSimCardPower` @0x183fd6 sends; AOSP SET_SIM_CARD_POWER), so the URCs replay while it listens. Tried on the
  phone: the emergency list went from 4 to 6 entries, `vendor.sms.md.ready` to 1 and the alert channels applied, which
  confirms the diagnosis, but registration stayed searching until a reboot.
- End the bootstrap phase with a cold SIM (`AT+ESIMPOWER=0`, or no SIM-dependent steps before the handover): the SIM
  initialises twice.

Starting the stock RIL first needs neither and makes everything SIM-state-dependent (the emergency list with defaults,
Condition 2 routing, SMS-domain requests, the phonebook-ready event) behave as on stock.
