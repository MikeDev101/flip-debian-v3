#!/usr/bin/env python3
"""Runs on the phone: a fixed, short list of AT commands on /dev/wwan0at0. No argument takes other commands.

  vortex-ccci-at.py check   AT, then AT+CPIN? (retried while the SIM is busy)
  vortex-ccci-at.py radio   AT+CFUN=1 (radio on: the modem registers on the network; owner's go-ahead 2026-12-18),
                            then read-only status: SIM, function level, registration, signal, current operator

  vortex-ccci-at.py handover  AT+CFUN=1, then wait until the SIM is ready, for vortex-modem.service. Exit 0: ready;
                            with VoLTE on (the default; /etc/flip/volte holding 0 is off) the IMS settings go first (IMS below);
                            3: the radio is on but the SIM is not usable (still busy after a minute); 4: no SIM; 5: it wants its PIN or PUK;
                            1: the modem did not take the command
  vortex-ccci-at.py standby   the same with the radio left off (AT+CFUN=4, the SIM on: airplane mode, as the stock RIL
                            starts in it), so that ModemManager and IMS (Wi-Fi calling) have the modem there too
  vortex-ccci-at.py power   is the radio off? Exit 0: off; 5: on; 1: no answer
  vortex-ccci-at.py off     the same, and a radio that is on is turned off first (AT+EFUN=0, as ModemManager's plugin)

Never AT+COPS=? (the modem stopped after it on the vendor kernel), never a dial or a text. Only each command's own
response lines and its result code are printed: unsolicited vendor lines can carry subscriber identities.
"""
import os
import re
import select
import subprocess
import sys
import time

PORT = "/dev/wwan0at0"
SIM_S, POLL_S = 60, 2
ASK, ASK_S = 5, 3
NO_SIM = 3  # answers in a row: with a SIM it says READY or busy (14), never 10 (every start seen, 2026-12-21)
STATUS = ["AT+CFUN?", "AT+CPIN?", "AT+CREG?", "AT+CGREG?", "AT+CEREG?", "AT+CSQ", "AT+COPS?"]


def cmd(fd, c, timeout=5.0):
    os.write(fd, (c + "\r").encode())
    out, end = b"", time.monotonic() + timeout
    while time.monotonic() < end and not (b"OK\r" in out or b"ERROR" in out):
        if select.select([fd], [], [], 0.5)[0]:
            out += os.read(fd, 4096)
    prefix = c[2:].split("=")[0].rstrip("?") + ":"  # "AT+CPIN?" -> "+CPIN:"
    keep = [l for l in out.decode(errors="replace").replace("\r", "").split("\n")
            if l.startswith(prefix) or l in ("OK", "ERROR") or l.startswith("+CME ERROR")]
    text = " | ".join(keep) if keep else "(no answer in %.0f s)" % timeout
    print(c, "->", text, flush=True)
    return text


def wait_sim(fd):
    for _ in range(20):
        if "CME ERROR: 14" not in cmd(fd, "AT+CPIN?"):
            return
        time.sleep(3)


# The stock RIL's IMS settings before radio on (docs/telephony/B-ims.md, TCL Flip trace): the modem's APN table entry
# for IMS (an empty APN name lets the network choose), the NetAgent's capability sync, then VoLTE and IMS on. The sixth
# AT+EIMSCFG value is the modem's IMS master switch, not emergency IMS (owner's OK, 2026-12-22): its firmware powers its
# IMS controller on only with it. The modem then brings up the IMS PDN, which the ModemManager plugin sets up
# (vortex-ims-link), and the stock IMS programs register (vortex-ims.service). Never a query of AT+EIMSCFG (it hangs
# the port). AT+EIWLPLEN=1 is stock's IWLAN operation mode (RmcDcMiscImpl::syncIwlanOperationModeToMd, sent at every
# start): the modem keeps it across restarts, and at 0 it has no RAT priority list for IMS and refuses the IMS PDN on
# LTE too (seen on the phone, 2026-12-23). Never 0. AT+EEPDG=1 just before it, as stock (RmcDcMiscImpl::init ->
# syncEpdgConfigToMd: AT+EEPDG=<RfxRilUtils::isWfcSupport()>, persist.vendor.mtk_wfc_support=1 in stock's vendor
# build.prop): the modem's Wi-Fi offload module is told the phone supports ePDG (its request MSG_ID_ATP_WO_EEPDG_REQ).
# The IMS entry's bearer_bitmask is stock's 0x7FFFFFFF, every network Wi-Fi (IWLAN) included (requestSyncApnTable:
# mvn r2, #0x80000000): the modem keeps it as the APN's RAT list, and with 0 it has no Wi-Fi entry for IMS
# (d2rm_parse_request_apn "get NULL WLAN apn info") and refuses every IMS PDN over Wi-Fi without asking epdg_wod (its
# trace, on the phone, 2026-12-23). VoLTE on LTE registers with either value.
APN_OPTIONS = ("protocol=IPV4V6;roaming_protocol=IPV4V6;authtype=0;carrier_enabled=1;max_conns=0;max_conns_time=0;"
               "wait_time=0;bearer_bitmask=2147483647;inactive_timer=0")
IMS = ['AT+EAPNLOCK=1', 'AT+EAPNSET="ims",1,"",""', 'AT+EAPNSET="ims",2,"type=ims;%s"' % APN_OPTIONS, 'AT+EAPNLOCK=0',
       'AT+EIFCONFIG=3', 'AT+ECFGSET="mtk_ct_volte_support","1"', 'AT+CIREG=2', 'AT+CIREP=1',
       'AT+ECFGSET="report_eimsreginfo_urc","1"', 'AT+EEPDG=1', 'AT+EIWLPLEN=1', 'AT+EIMSESS=1', 'AT+EIMSCFG=1,0,0,0,1,1', 'AT+EIMSVOLTE=1',
       'AT+EIMS=1', 'AT+EIMSPDN="onoff",1']
VOLTE = os.environ.get("VORTEX_ROOT", "") + "/etc/flip/volte"


def volte_on():
    """On unless switched off (0): the default, US networks have nothing older to fall back on (owner, 2026-12-23)."""
    try:
        with open(VOLTE) as f:
            return f.read().strip() != "0"
    except OSError:
        return True


def wifi_calling_on():
    """As the HD Calling options and roaming have it now (vortex-ims calling-mode, 0: none); off when it cannot be told."""
    try:
        mode = subprocess.run(["vortex-ims", "calling-mode"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    return mode in ("1", "2", "3")


def ims_commands():
    """IMS, with Wi-Fi calling's bearer (third AT+EIMSCFG value, stock triggerImsCfg) when it is switched on. Never
    AT+EIMSWFC: this modem does not answer it by itself (VOWIFI-PLAN.md)."""
    if not wifi_calling_on():
        return IMS
    return [c if c != 'AT+EIMSCFG=1,0,0,0,1,1' else 'AT+EIMSCFG=1,0,1,0,1,1' for c in IMS]


def handover(fd, level="1"):
    cmd(fd, "AT")
    if volte_on():
        for c in ims_commands():  # one the modem refuses leaves IMS off; the radio still comes on
            cmd(fd, c)
    # as the stock RIL before radio on (persist.vendor.radio.mtk_dsbp_support=2): the modem takes its carrier profile from
    # the SIM when the SIM starts, for every carrier; IMS needs the carrier's profile. An old modem refusing it is no failure.
    cmd(fd, "AT+EDSBP=2")
    if not cmd(fd, "AT+CFUN=" + level, timeout=30).endswith("OK"):
        return 1
    end = time.monotonic() + SIM_S  # the clock is set from the network meanwhile
    missing = 0
    while time.monotonic() < end:
        answer = cmd(fd, "AT+CPIN?")
        if "+CPIN: READY" in answer:
            return 0
        if re.search(r"\+CPIN: ?SIM P[IU][NK]\b", answer):  # a person's to type
            return 5
        if "+CPIN:" in answer:  # another lock, such as a network's
            return 3
        missing = missing + 1 if answer == "+CME ERROR: 10" else 0  # 27.007: SIM not inserted
        if missing == NO_SIM:
            return 4
        time.sleep(POLL_S)
    return 3


def power(fd):
    """As exit codes: the function level is 0 before the first radio-on and 4 after a radio-off."""
    for _ in range(ASK):  # right after its start the modem may not answer yet
        answer = re.search(r"\+CFUN: ?(\d+)", cmd(fd, "AT+CFUN?", timeout=ASK_S))
        if answer:
            return 0 if answer[1] in "04" else 5
    return 1


def off(fd):
    result = power(fd)
    if result == 5:
        cmd(fd, "AT+EFUN=0", timeout=30)
        result = power(fd)
    return result


def standby(fd):
    return handover(fd, "4")


ANSWERS = {"handover": handover, "standby": standby, "power": power, "off": off}


def main():
    args = sys.argv[1:]
    if len(args) != 1 or args[0] not in ("check", "radio", *ANSWERS):
        sys.exit(__doc__)
    fd = os.open(PORT, os.O_RDWR | os.O_NOCTTY)
    try:
        if args[0] in ANSWERS:
            return ANSWERS[args[0]](fd)
        cmd(fd, "AT")
        if args[0] == "check":
            wait_sim(fd)
            return
        cmd(fd, "AT+CFUN=1", timeout=30)
        wait_sim(fd)
        for _ in range(12):  # up to a minute for registration
            for c in STATUS:
                cmd(fd, c)
            if re.search(r"\+CEREG: \d+,\s*[15]\b", cmd(fd, "AT+CEREG?")):
                return
            time.sleep(5)
        raise SystemExit("LTE registration was not confirmed before timeout")
    finally:
        os.close(fd)


if __name__ == "__main__":
    sys.exit(main())
