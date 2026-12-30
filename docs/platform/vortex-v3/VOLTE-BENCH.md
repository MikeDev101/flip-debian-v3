# Vortex V3: VoLTE bench and hardware checks

State on 2026-12-17: on a PC bench, with stand-in servers and invented SIM values, the stock software registers and completes calls over LTE
and through a Wi-Fi tunnel, with made-up voice packets. On the phone (vendor 4.14 kernel) LTE, data and the carrier's IMS bearer work, but the phone does not
register to IMS yet, and no call has been made. On the mainline kernel nothing of this has run.

## Inputs

The stock files come from the owner's own full dump (`super.img`, `md1img_a.img`) and stay outside Git, in
`artifacts/vortex-v3-volte/`: `stock/` (vendor daemons, libraries, init files, modem sections, framework jars),
`derived/` (modem symbol list) and `MANIFEST.txt` (sha256 of each file). The partitions inside `super.img` are
contiguous, so `debugfs "super.img?offset=N"` reads them in place: vendor_a 503316480, system_a 714080256.

## Running the stock daemons off the phone

    scripts/volte-bench/volte-bench.py --stock artifacts/vortex-v3-volte/stock --out RUN_DIR

Needs `qemu-arm-static`, `bwrap` and `arm-linux-gnueabihf-gcc`. The daemons get their own network namespace
(`unshare`, `ip`), so nothing reaches a network. `RUN_DIR/trace` holds each socket and modem-port message in hex, `RUN_DIR/log` the
daemons' own log. `--reply rules.json` answers modem messages; the format is in the script's help.

Seen in an 8 second run with no replies:

| Link | Observed |
|---|---|
| `volte_ua`, `volte_imcb` to `volte_stack` | Unix stream `/dev/socket/volte_stack`; each message starts with a 12 byte header, first word type, second word payload length |
| `volte_imcb` to `volte_ua` | Unix stream `/dev/socket/volte_ua`, same header |
| `volte_imsm_93` to `volte_imcb` | Unix stream `/dev/socket/volte_imsa1` |
| `volte_imcb` to modem | `/dev/ccci_imsc`, 3456 byte messages, first word the message id (100012 and 100013 at start-up, sent for three SIM slots) |
| `volte_imsm_93` to modem | `/dev/ccci_imsm`, 8 byte header then payload; first message is `AP_ID_IMSM_GET_VERSION_REQ` |

All four daemons stay up for the run.

With the reverse engineering thread's first replies (2026-12-16, synthetic, not captured from a modem):

- `ccci_imsm`: `volte_imsm_93` accepts the version answer ("AP version = 6, MD version = 6") and goes on to
  `AP_ID_SIMMNGR_SIM_INSERT_CHECK_REQ` (0x0004).
  With made-up answers for SIM inserted, ready and USIM-only it continues to `AP_ID_SIMMNGR_QUERY_SIM_INFO_REQ` (0x0001).
  With a made-up test-network IMSI (001/01) it finishes the SIM queries and tells `volte_imcb` that the SIM is ready.
- SIM ready on `ccci_imsc`: `volte_imcb` sends 100009. Asked with 100014 (SIM query) and 100016 (read USIM), it fetches
  the answers from `volte_imsm_93` and returns 100015 (5 bytes) and 100017 (264 bytes, carrying the IMSI).
- Registration start: message 100023 makes `volte_imcb` ask for a data connection, and `volte_imsm_93` sends
  `AP_ID_D2CM_ACT_DATA_CALL_REQ` (0x0201) with the APN type in the body. Account 0 asks for `ims`, account 1 for
  `emergency`. Only account 0 is to be used, on the bench and later on the phone.
- Data connection answer: `volte_imsm_93` takes a 6352 byte `ACT_DATA_CALL_CNF` (0x8201) and then sends
  `+EIMSPDN: "notify", 8, 1, "ims"` to the modem side (0x0601). The numbers come from a probe message, not real values.
- Interface answer: after `AP_ID_ATP_IMSM_EIMSPDN_RSP` (0x8603) it stores the connection (P-CSCF, addresses, interface)
  and asks for the cell information (0x0401).
- Cell answer: after a 96 byte `AP_ID_IMSM_GET_CELL_INFO_CNF` (0x8401) it sends `AT+ECSRA=3` to the modem side (0x0602).
- AT answer: after `AP_ID_ATP_IMSM_L4_CMD_RSP` (0x8602) it adds a rule (priority 999, mark 0xa/0xffff) and a default route in
  table 2454 for the data interface, for IPv4 and IPv6, and tells `volte_imcb` that the connection is up. `volte_imcb` passes
  the addresses to `volte_ua` and looks for a P-CSCF. A probe message without one stops there.
- Real addresses: with a P-CSCF, the phone address and a bearer QCI in the 0x8201 answer, `volte_imcb` reaches `CONNECTED` and
  `volte_stack` opens its SIP sockets and goes from `Connecting` to `Unregistered`. It then waits for a cell identity
  ("wait cell_id update to trigger reg") and sends no SIP. This needs bearer QCI 0, probably because our 100023 request leaves the QCI at 0;
  QCI 5 is refused ("SGN match failed").
- Cell identity: `volte_imcb` sends 100032 (query state request) and waits for 100033 (query state answer: u32 account, cell
  identity text at +4, 52 bytes at +0x44). `volte_stack` starts to register only after that answer.
- Identities: 100022 (runtime settings, 2912 byte body) carries the private identity (+0x2c), public identities (+0x130), home
  domain (+0x639, without `sip:`) and User-Agent (+0x93a). `volte_imcb` reads only as many bytes as the message header says.
  `volte_stack` exits with an assertion if the User-Agent is empty.
- Registration: with those, `volte_stack` sends a SIP REGISTER over TCP to the stand-in P-CSCF, takes its 401 challenge and asks
  the SIM for the AKA response (`AP_ID_SIMMNGR_SIM_AKA_REQ`, answered by 0x8002 with a TS 31.102 result). Its second REGISTER
  carries a correct AKAv1-MD5 digest for the invented result (checked by hand; the registrar does not check it). After the
  200 it goes to `Registered`, reports that to the modem side (100026, state 2) and subscribes to its registration state.
  The expiry comes from 100022 +0x8e8. IPsec: see below.
- Outgoing call: 100054 (dial string, u32 account at +0x80, u32 call id at +0x84) makes `volte_ua` send an INVITE, and a refusal
  from the stand-in ends it cleanly. The audio port comes from the range in 100022 (+0x8c4 start, +0x8c8 size). The codecs also need the call
  capability setting 11005, sent in 100118 (0x10 AMR, 0x20 AMR-WB, 0x40 G.711). With it the offer has AMR-WB, AMR and telephone-event.
  The stand-in answers, the call goes `INIT`, `DELIVERED`, `ACTIVE`, and the stand-in's BYE ends it. No audio was sent.
- Audio bearer: a second 100118 message with mode 2 and settings 100005 and 100006 = 1 lets `volte_imcb` put the audio on the registration
  bearer instead of a dedicated one ("media default fallback support = 1"). The call then ends without the assertion that used to
  stop `volte_imcb`, and all four daemons stay up. A dedicated bearer and audio itself are still untried.
- Audio settings: when the call is answered `volte_imcb` sends the modem 100074 (2516 byte body), and 100076 when it ends. Seen in 100074, with
  meanings read off the bench's own values: phone address +0x24, remote address +0x48, ports as 16-bit numbers at +0x40 (remote RTP, remote
  RTCP, local RTCP, local RTP), payload types +0xb5 (AMR-WB, 96) and +0xb8 (telephone-event, 105), ptime +0xc0, maxptime +0xc4, AMR modes from
  +0xc8, network id +0xe8, IMEI +0x14c. 100051 is call progress and carries none of this. The bench does not answer 100074.
- Audio over Wi-Fi: the modem codes and packs the speech itself; `wfca` only moves finished RTP and RTCP packets between `/dev/ccci_imsa` and the two
  sockets `volte_ua` hands it. With the bench playing the modem, five made-up RTP packets and one RTCP packet went through the tunnel to
  the stand-in P-CSCF, which sends them back, and came out on `ccci_imsa` again. They carried no real speech. All numbers little endian:
  - Header, 4 bytes: type, then zeros. `wfca` reads the header, the fixed body and the packet in three separate reads.
  - Stream, 52 bytes: u32 number chosen by the modem, u32 0, u8 0, u8 IP version (1 or 2), phone address (16), remote address (16), u16 phone port, u16 remote
    port, two bytes for priority, u32 network id (0xf000a, as in 100074).
  - To `wfca`: type 1 + stream opens it (answer type 2: number, filter number). Type 0x80 + stream + u32 length + packet sends.
    Type 4 + number + filter number closes it (answer type 3); the bench sends that after 100076.
  - From `wfca`: type 0x81 (second header byte 0x84): u32 filter number, u32 length, packet, u32 28, then the received IPv4 and UDP headers.

## Wi-Fi calling daemons

Run only when named: `volte-bench.py ... epdg_wod`, `... wfca` or `... starter`. The first two wait until the modem port reports the modem as ready, which the
shim answers. All IKE traffic stays in the sandbox.

- `epdg_wod` adds its `iptables` chains (recorded in the trace; they fail, there is no `iptables` in the sandbox), then sends the text
  `wostatusget=1` on `/dev/ccci_woa` once a second until it gets an answer. Messages are NUL-terminated text: `name=values` asks,
  `name:values` answers. With made-up answers: `wostatusget:1,1` makes it send `woreset=`, and answering that makes it exit. Ready needs two
  messages from the modem side: `wostatusget=0` and `wostatusget:1,0`. It then takes made-up SIM and Wi-Fi state, the
  gateway name (`woemset=0,"epdg_fqdn",...`) and `woattach=0,"ims",...`; the first number is the SIM slot and must match the slot of the
  other messages. It looks the name up, starts `charon`, writes `wo/pdn_0_1.conf` (deleted when the attempt ends; the trace keeps
  its text) and runs `stroke up-nb pdn_0_1`.
- Tunnel: with `epdg.py` as the gateway, `epdg_wod` and `charon` complete IKEv2 with EAP-AKA and report success (`+woattach:0,"ims",3,0,...`). The
  gateway checks the client's AKA response, its EAP checksum and its final AUTH; a wrong response is refused (error 1082).
  - SIM step: `wosimeauth=0,"RAND","AUTN"` to the modem, answered by `wosimeauth:0,144,0,"DB08<RES>10<CK>10<IK>"` (status words in decimal).
  - `charon` checks the gateway's certificate against `/vendor/etc/ipsec/ipsec.d/cacerts`, also with `server_nocert=yes`. The bench adds a CA of its own there.
  - In `woattach=0,"ims",3,"",T,0,0,0,"",""` T is the address type: 1 IPv4, 2 IPv6, 3 both; with 0 no address is asked for. With 3 the modem side gets
    `+wopcscf`, `+wodns` and the two tunnel addresses.
  - The modem side also gets the keys: `+woikedecryptadd`, and `+woespdecryptadd` for each direction. `wosim` fields: slot, IMSI, network, IMEI, private
    identity, two more networks, number.
  - `is_3gpp_roaming` is the second number of `wonwstate=<slot>,<roaming>,"<serving network>","",0`; with 0 there it logs 0.
- Tunnel interface: the fourth field of `woattach` is an interface name. With `xfrmN`, `epdg_wod` creates that XFRM interface on `wlan0`
  (interface id 0x574f0001), gives it the inner addresses and MTU 1280. With an empty name it makes no interface. That the real modem sends such a
  name is inferred from this, not seen.
- Registration and a call over Wi-Fi (all five daemons together): `volte_imsm_93` uses `xfrmN` instead of `ccmniN` if it got
  `AP_ID_ATP_IMSM_EXFRMEPDG_REQ` (0x8606, body: one byte, 1) and the 0x8201 answer says Wi-Fi (byte at +0x1820 = 2). N is the interface number
  at +0x194. The answer carries the inner addresses and is sent after `+woattach`. It logs `rat = IMSM_RAT_TYPE_WIFI`, puts a default route
  for `xfrm1` in table 3454, and `volte_stack` registers through the tunnel with sec-agree inside it (ESP in ESP), makes a call and
  takes the BYE. `P-Access-Network-Info` is `IEEE-802.11a;i-wlan-node-id=<address>`: on Wi-Fi the access point
  address comes from the cell information answer (0x8401), six raw bytes at +0x58.
  - Not covered: real speech, rekeying, EAP-AKA', NAT (UDP encapsulation), and moving between LTE and Wi-Fi.
- `starter --daemon charon`, as `epdg_wod` runs it, works on its own: `charon` (strongSwan 5.1.2) stays up with its IKE ports 10500 and 14500
  and its control socket open. The sandbox has a `wlan0` (192.168.50.2) and resolves the test network's gateway name to
  192.168.50.1, where `epdg.py` answers.
- `wfca` writes nothing to `/dev/ccci_imsa` at start-up. It listens on `/dev/socket/wfca` and `wfca_rds` and on the abstract socket
  `MDM_rtp_OTA_msg_ctrl`. During a call attempt `volte_ua` connects to it and hands over its two audio sockets.

`--prop ro.build.type=eng` makes `volte_imsm_93` log addresses and P-CSCF values that a `user` build hides. The daemons run
as root of the sandbox's own network, because `volte_imsm_93` needs to set routes there; without that it fails with EPERM.

The bench has a data interface (`ccmni1`, 10.45.0.3 and fd45::3) and a stand-in P-CSCF (`sip_registrar.py`, 10.45.0.2
and fd45::2). The registrar passed its own test and has answered `volte_stack`. It does not check the AKA response and
takes sec-agree.

- IPsec to the P-CSCF: `volte_stack` offers it when setting 1009 (100022 +0x931) has bit 0 set. With 2 alone it stays off, over LTE and
  over Wi-Fi; bit 1 is probably the same for roaming (read from the code, not tested). 14009 (+0x933, a bit mask) picks the algorithms it offers. Setting 14010 (+0x934) is not "IPsec supported", as assumed before: it turns HTTP
  digest on and IPsec off, and then no REGISTER is sent. 1005 and 1006 (+0x8bc, +0x8c0) are the first local port and the number of ports.
- With 14009 = 0x7f the `Security-Client` offer has six entries: HMAC-MD5-96 and HMAC-SHA-1-96, each with no encryption, 3DES and AES-CBC.
  `--security ALG/EALG` makes the P-CSCF pick one. All six register and complete a call over the protected ports (client port 50100 to 5064).
  The two sides have their own kernel state, so this also checks the keys `volte_stack` installs. With a wrong IK from the SIM
  the P-CSCF's kernel refuses every packet and there is no registration.
- The P-CSCF answers on the client's connection. It never opens one of its own to the client's protected server port.
- `ccci_imsc`: `volte_imcb` accepts message 100008 as the IMS start-up indication. It initialises the SIM slot and
  sends two 100026 messages for it (registration state, accounts 0 and 1 for slot 0). Byte 6 of the message must be 2,
  the module number of the IMCB; with 1 or 0 the message is dropped ("no callback regist for source").

The first version of the shim lost the rest of a modem message that was read in pieces, so the version answer was
never seen whole. Fixed: a port read now returns at most one message and keeps the remainder, as `eccci` does.

`charon` logs through `/dev/socket/logdw`, which the bench now provides; its lines are in `log`.

The daemons and the stand-in servers are in two network namespaces joined by links, so packets really cross an interface. `network.pcap`
has them; `xfrm-phone` and `xfrm-network` have each side's IPsec state at the end.

Limits: qemu-user has no `SO_MARK`, which the daemons use to pick the routing table of their interface; the shim passes the socket to
`volte-bench.py`, which sets it. qemu-user also refuses some netlink families. The one for IPsec (XFRM) is relayed to the sandbox's own kernel, so real security
associations are installed there; the Wi-Fi monitoring path still fails to open its socket. The property values are fixed in the script, not read from a phone.

## Checks on the phone (2026-12-16, vendor 4.14 kernel)

Mike approved the 4.14 LTE tests, then paused all LTE work the same evening because the phone was where there is no reception. The phone
was put back on Kernel #153 and booted normally. The seven calibration and identity partitions had the same checksums before and after.

| Check | Result |
|---|---|
| Installed Debian runs on 4.14 | Yes (armhf), in the BusyBox init, with ADB as `VORTEXV3-LINUX` |
| Modem ready (`md1:4`), AT, `AT+CPIN?` | Yes, with the two start-up fixes below; SIM `READY` |
| IMS ports | `ccci_imsc`, `imsm`, `imsa`, `imsv`, `imsem`, `imsdc`, `mdx_sta` all exist and open |
| IMS settings | `AT+CIREG?` `0,0,0`; `AT+CIREP?` `1,0`; `AT+CAVIMS?` `0`; `AT+EIMSCFG=?` is accepted but the read form is not; `AT+EIMSPDN?` gives ERROR |
| Version request on `ccci_imsm` | Answered, see below |
| LTE attach, data, IMS bearer, registration, call | **Not shown** that day. No cell was measured in several minutes, as LTE only and with all radio types allowed. See the next section |

The missing signal fitted the missing reception: with reception the same setup attached the next day.

Version answer of the real modem to the 24 bytes `volte_imsm_93` sends (8 + 16, the pointer field zero):

```
54 24 00 10 0c 00 00 00  6a 01 6a 01 77 03 02 84 d8 00 c5 63 00 00 00 00
02 00 0c 00 01 00 00 00  06 00 00 00
```

The bench has answered `01 00 0c 00 00 00 00 00 06 00 00 00`. The real first byte is 2 and the second word is 1, and the first eight
bytes of the message header are not zero. Rounds from 19 on use the real answer, and `volte_imsm_93` accepts it.

Start-up fixes (`scripts/volte-bench/phone/`):
- After this boot the CCB control memory held noise. Setting only sizes and end guards let the modem stop on
  `ccci_shm_bm.c:222`, with a bad ring index. `ccb-probe-clear.c` also sets the start guards and clears the ring indices.
  A mainline modem driver has to initialise this memory itself.
- `ccci_mdinit` stops the modem 6 s after it is ready unless `init.svc.vendor.gsm0710muxd` reads `running`. `ready-property-muxd.c` says so.
- `AT+COPS=?` was followed by a modem stop both times. The second one was `dcl_tty.c:1429`; the log of the first was lost. Do not use it here.

`start-modem.sh` runs in `/run/lte`, works on RAM copies of the calibration partitions and mounts the vendor partition read-only. It needs the
private files of `out/modem/live-payload` and is not a boot service. On 4.14 without Android the battery level reads -1, so
`vortex-flash-boot.sh` refuses to start from there: check the voltage and enter fastboot first with `reboot-mode`.

## LTE on the phone (2026-12-17, vendor 4.14 kernel, with reception)

Nothing was dialed and no SMS was sent (owner: no test calls). The seven partitions had the same checksums before and after, and the phone is back on Kernel #154.

| Check | Result |
|---|---|
| LTE attach | Yes, home network (`+CEREG: 0,1`) |
| Data | Yes: `AT+EAPNACT=1,"<apn>","default",0`, then `AT+EPDN=0,"ifst",0` gives `ccmni0`; 4 of 4 pings and an HTTPS page |
| Network supports voice over LTE | Yes (`+CIREP: 1,1`) |
| IMS bearer | Yes: QCI 5, IPv6, with P-CSCF addresses |
| Stock IMS daemons on the phone | Run, and exchange messages with the modem on `ccci_imsc` and `ccci_imsm` |
| IMS registration | **No.** The modem never sends 100022 or 100023, and `+CIREG` stays `2,0,0`. Cause unknown |

- `AT+CGACT=1,<cid>` fails here; the stock way is `AT+EAPNACT`.
- The carrier profile is 0 at first. `AT+EDSBP=2`, as the stock RIL sends it, makes the modem choose one from the SIM when the SIM starts again (`CFUN=0`).
- `AT+EAPNACT=1,"ims","ims",0` first gave ERROR and then blocked the command channel. It worked after the carrier profile and the APN table
  (`AT+EAPNLOCK`, `AT+EAPNSET`) were set; which of the two it needs was not tested. `AT+EAPNSET` with the `ims` entry itself got no final answer.
- `AT+EIMS=1` is often answered with `+EIMS: 0`, which probably means IMS is off. That is the next thing to explain.
- Next try (from the stock RIL, not tested in full): with the stock daemons running, carrier profile and APN table set, send `AT+EIMSPDN="onoff",1` before
  `AT+EIMS=1`, and answer each `+EIMSPDN: "notify",<a>,<b>,"ims"` with `AT+EIMSPDN="confirm",<a>,<b>`. "onoff" alone was sent once with the
  profile set but no APN table and nobody answering "notify", and changed nothing. `ims-register.sh` does not send it yet.
- For that run, also try to record what the modem says about refusing IMS, with the stock `md_monitor` and `md_monitor_ctrl` (the vendor partition's `bin` and `etc/mddb`).
  Neither has been run here. They deliver structured status records, described in `mdm_layout_desc_1_ulwctg_n.dat`. Record 16820
  (`EM_IMC_IMC_INFO_IND`) has `ims_support` at +28 and fields for the SIM, radio and network state; 16822 has the registration. Ask for those two:
  `md_monitor_ctrl --create-session 2`, then for the session number `--subscribe-trap N EM 16820` (and 16822), `--set-trap-receiver N NAME`, `--enable-trap N`, and
  `--run-trap-receiver N NAME` in a second shell (usage text checked on the PC; not run against a modem). `md_monitor` is a HIDL service, so it
  also needs the stock `hwservicemanager` and `em_filter_1_ulwctg_n.bin`; both are now with the stock files, copied from our firmware dump. Whether they start in the
  chroot without Android's SELinux and service manifest is untested. `md_monitor` writes to `/data/vendor/md_mon`: keep that in RAM, and treat the records as private, as they can hold SIM data.
  Also prove first that unsolicited lines such as `+EIMS: 1` arrive on `/dev/ttyC1`; on 2026-12-17 none were seen there.
- Scripts, in order: `start-modem.sh`, `start-ims.sh` (with `ims-run.c`, now `build/targets/vortex-v3/ims/ims-run.c`, and `shim.c` built with `-DPHONE`), `ims-register.sh`. The daemons run as root in a
  chroot in RAM; their log and trace hold SIM data, so they stay out of Git. `volte_imcb` does not open `ccci_imsc` if old links are left in `/dev/radio`.

These tests need the 32-bit Debian that was on the phone: the arm64 system cannot run on the 4.14 kernel. Calls need the owner's word first, and never an emergency number.
