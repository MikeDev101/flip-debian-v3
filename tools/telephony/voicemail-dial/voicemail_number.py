#!/usr/bin/python3 -B
"""Which number "hold 1" dials: stock's decision, exactly (TRACE.md has every path:line).

Pure functions, no I/O. The carrier runtime feeds them per SIM and publishes the result (README.md):
  sim_mailbox()  the SIM's own mailbox number: EF_MBI -> EF_MBDN, else the CPHS mailbox      (MtkSIMRecords/SIMRecords)
  resolve()      SIM, user setting for this SIM, carrier config with roaming/IMS, own number   (TctGsmCdmaPhone)
  dial_string()  dial_string_replace_string_array, applied to EVERY dialled string            (CallTracker)
Voicemail-waiting state (MWI) is deliberately not an input of any of them."""

BCD = "0123456789*#,N;\0"           # PhoneNumberUtils BCD_EF_ADN_EXTENDED "*#,N;": A * B # C pause D wild E wait; F end


def decode_adn(record):
    """Number of an ADN-format record (EF_MBDN, CPHS mailbox): the last 14 bytes are
    length, TON/NPI, 10 BCD bytes, capability, extension. Empty or malformed -> ''.
    Extension records (more than 20 digits) are not followed: '' rather than a truncated number."""
    if len(record) < 14:
        return ""
    tail = record[-14:]
    length = tail[0]
    if length == 0xFF or length < 2 or length > 11:
        return ""
    if tail[13] != 0xFF:                       # number continues in EF_EXT6/EXT1: not supported, never guess
        return ""
    digits = []
    for byte in tail[2:1 + length]:
        for nibble in (byte & 0x0F, byte >> 4):
            if nibble == 0x0F:
                break
            if BCD[nibble] == "\0":
                return ""
            digits.append(BCD[nibble])
        else:
            continue
        break
    number = "".join(digits)
    if number and (tail[1] & 0x70) == 0x10 and not number.startswith("+"):
        number = "+" + number                  # TON international
    return number


def sim_mailbox(usim, ust_mbdn, mbi, mbdn, cphs_info, cphs_mailbox):
    """The SIM's mailbox number and which file gave it.
    usim: the active application is a USIM (not a 2G SIM); ust_mbdn: UST service MBDN available;
    mbi: EF_MBI record 1 bytes or None; mbdn: callable(index) -> EF_MBDN record bytes or None;
    cphs_info and cphs_mailbox are the corresponding EF bytes, None, or a reader returning them."""
    index = None
    if usim and ust_mbdn and mbi:
        index = mbi[0] & 0xFF
        if index in (0, 0xFF):
            index = None
    if index is not None:
        record = mbdn(index)
        number = decode_adn(record) if record is not None else ""
        if number:
            return number, "mbdn"
        # MBDN unreadable or empty: SIMRecords loads the CPHS mailbox next
    elif not cphs_enabled(cphs_info() if callable(cphs_info) else cphs_info):
        return "", "none"
    if callable(cphs_mailbox):
        cphs_mailbox = cphs_mailbox()
    number = decode_adn(cphs_mailbox) if cphs_mailbox is not None else ""
    return (number, "cphs") if number else ("", "none")


def cphs_enabled(info):
    """SIMRecords.isCphsMailboxEnabled: EF_CPHS_INFO byte 1, bits 0x30 both set."""
    return bool(info) and len(info) > 1 and (info[1] & 0x30) == 0x30


def resolve(sim_number, user, imsi, config, roaming, ims_registered, line1, national=None):
    """TctGsmCdmaPhone.getVoiceMailNumber, GSM phone type. Returns (number, source).
    user: (number, imsi) the person saved in Settings, or None. It REPLACES the SIM's number when saved for
    this same SIM (IMSI equal), even when the saved number is empty.
    config: the SIM's resolved carrier config (dict). national: callable(line1) -> national digits or None
    (libphonenumber; only for config_telephony_nocountry_number_for_voicemail_bool)."""
    number, source = sim_number or "", "sim"
    if user is not None and user[1] and imsi and user[1] == imsi:
        number, source = user[0] or "", "user"
    if not number:
        default = config.get("default_vm_number_string") or ""
        roam = config.get("default_vm_number_roaming_string") or ""
        roam_ims = config.get("default_vm_number_roaming_and_ims_unregistered_string") or ""
        if default:
            number, source = default, "carrier"
        if roaming:
            if roam_ims and not ims_registered:
                number, source = roam_ims, "carrier-roaming-ims-unregistered"
            elif roam:
                number, source = roam, "carrier-roaming"
    if not number and config.get("config_telephony_use_own_number_for_voicemail_bool"):
        number, source = line1 or "", "own-number"
    if not number and config.get("config_telephony_nocountry_number_for_voicemail_bool"):
        if national is None:
            return "", "unsupported-national-own-number"
        number, source = national(line1 or ""), "own-number-national"
        number = number or ""
    return (number, source) if number else ("", "none")


def dial_string(dialled, replacements, line1):
    """CallTracker.convertNumberIfNecessary: the first "from:to" whose from equals the whole dialled string
    (at least 3 characters) is replaced. "to" ending in MDN takes the own number: as-is when it starts with '+',
    else prefixed by the rest of "to"; with no own number nothing is replaced."""
    if not dialled or not replacements or len(dialled) < 3:
        return dialled
    for entry in replacements:
        parts = (entry or "").split(":")
        while parts and not parts[-1]:          # Java String.split drops trailing empty strings
            parts.pop()
        if len(parts) < 2 or not parts[0] or dialled != parts[0]:
            continue
        target = parts[1]
        if not target:
            return dialled
        if target.endswith("MDN"):
            if not line1:
                return dialled
            return line1 if line1.startswith("+") else target[:-3] + line1
        return target
    return dialled
