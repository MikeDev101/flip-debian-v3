# Modem image extraction and code analysis

[md1imgpy](https://github.com/R0rt1z2/md1imgpy) extracts the modem image `dump/md1img.img` (left unchanged; analysis
files stay in the ignored `build/logs/takeover/`). It has six sections: `md1rom` (22,604,708 bytes), `md1drdi`
(943,552 bytes) and four certificates, with no separate debug section. The ROM is uncompressed MIPS32 with MIPS16 code;
string and data pointers are based at `0x90000000`. The reset stub is valid MIPS32: `lui a2,0x155; addiu
a2,a2,-0x691c; jr a2`.

Useful ROM offsets (add `0x90000000` for runtime addresses):

| Item | ROM offset | Pointer references |
|---|---|---|
| `SBP_ACL_SUPPORT` | `0x14414e4` | SBP name table `0x1448bd8` |
| `+EATT ERROR: ACL` | `0x143dadc` | `0x9ef448` |
| `pam_acl.c` path | `0x147403c` | `0xbee444`, `0xbee828`, `0xbee94c`, `0xbeea88` |
| `EF_EST not supported!` | `0x14b93f4` | `0xd506f0` |

## Symbols and tools

The stock vendor `/etc/mddb/DbgInfo_*` supplies function symbols as CATI records: a NUL-terminated function name
followed by little-endian start and end addresses. `tools/telephony/md1-symbols.py` recovers 91,322 records and builds
an analysis-only ELF with `STO_MIPS16` symbols for GNU MIPS objdump. The ELF must include `.MIPS.abiflags` with ASE
mask 0x4400 (MIPS16e2); without it objdump misreads extended XORI/ANDI/ORI, LUI and conditional moves (the
[binutils opcode tests](https://sources.debian.org/src/binutils/2.43.1-5/gas/testsuite/gas/mips/mips16e2.d) confirm
`f0006a82` is XORI, not LI). `tools/telephony/md1-xrefs.py ROM DBGINFO FUNCTION ...` finds candidate MIPS16 JAL/JALX
callers; candidates are checked in the ELF, because literal pools can look like instructions.

## Findings

- **ACL.** `pam_sbp_is_acl_supported` (`0x90bf2130`) queries SBP feature 217; `pam_acl_is_active` (`0x90bee464`)
  tests `usim_query_acl_type() == 2` (it does not infer activation from EF_ACL contents); `pam_acl_is_apn_in_efacl`
  (`0x90bee82c`) parses the EF_ACL DD entries; `l4c_ps_acl_rej_rind` (`0x909ef414`) emits the ACL indication. On the
  test SIM, service 35 is disabled, EF_EST starts 00 and the 255-byte EF_ACL is all FF. `sbp_general_set_md_feature`
  updates both protocol stacks; its AT path also writes a feature override to NVRAM, while the per-source runtime SET
  (fourth argument 1) does not. No feature toggle or SIM write is part of the product.
- **The "ACL" rejection is a missing administration APN.** The only validated caller of `l4c_ps_acl_rej_rind`,
  `tcm_pdp_activate_rej_hdlr+0x22a` (`0x909c1126`), emits it for PDP cause 4876 (gated by SBP 121), and
  `pam_esmreg_pdn_conn_est_req_handler` (`0x90bf544c`) assigns that cause when `pam_vzw_grant_check_apn_class_1_and_2`
  (`0x90bf72f0`) fails: enabled APNs of **both** Verizon classes 1 and 2 are required. Syncing the full matched table,
  including **VZWADMIN / type=fota / class 2**, makes the line register (CEREG stat 1, AcT 7; CGATT 1) with SBP 12 and
  the ACL feature at 1.
- **User-data preference.** CME 5752 on PDN activation comes from `mod_d2am_is_pdn_allowed` (`0x902458b4`) when
  `d2am_is_pdn_allowed_vzw` (`0x9024576c`) rejects the user-data settings. The stock RIL's
  `requestSyncDataSettingsToMd` (`0x001b08f4`) sends `EDALLOW=2,<default-data-SIM+1>` and
  `ECNCFG=<data-on>,<roaming-on>,,<IMS-test>`; both are sent ([data-settings-abi](data-settings-abi.md)).
- **PDN activation.** Stock `activatePdn` (`0x001a142c`) uses EAPNACT with the APN and type; binding uses EPDN with
  `ifst` followed by address discovery.

The refusal of the internet APN on the test line is traced in [default-data-modem-refusal](default-data-modem-refusal.md).
