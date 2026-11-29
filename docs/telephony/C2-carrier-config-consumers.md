# Which stock carrier-config keys matter, and who reads them (from /run/flip/carrier-config.json)

Values in the right column are what a Verizon-network SIM (311480, incl. MVNOs without their own file) gets;
other carriers differ. Every consumer must read the key (stock default when absent), never hard-code.

| Area | Key | Consumer | Verizon-network value |
|---|---|---|---|
| **Dialing** | `dial_string_replace_string_array` (`from:to`, `MDN` = own number; stock `CallTracker.convertNumberIfNecessary`, applied on every IMS dial when the dialled string equals `from`) | dialer/flip-rild before ATD | `*611:+19085594899`, `*86:+1MDN` |
| Voicemail | `default_vm_number_string`, `mdn_is_additional_voicemail_number_bool`, `voicemail_notification_persistent_bool` | long-press 1, MWI icon | `*86`, true, true |
| Caller name | `filtered_cnap_names_string_array` (never show these network names) | incoming call UI, call log | `WIRELESS CALLER`, `UNKNOWN NAME` |
| Call features | `allow_hold_in_ims_call`, `support_swap_after_merge_bool`, `is_ims_conference_size_enforced_bool`, `allow_hold_call_during_emergency_bool`, `dtmf_type_enabled_bool` | in-call softkeys | hold **false**, swap-after-merge false, enforced, true, true |
| Call fail text | `ims_reasoninfo_mapping_string_array` | call-ended reason | e.g. simultaneous-call-limit mapping |
| Call forwarding | `call_forwarding_blocks_while_roaming_string_array`, `support_3gpp_call_forwarding_while_roaming_bool` | dialer when roaming | `*71`, `*72` blocked; false |
| Operator name | `carrier_name_override_bool` + `carrier_name_string`; `sim_country_iso_override_string` | status/home operator text, country logic | `Verizon`; `us` |
| Signal bars | `lte_rsrp_thresholds_int_array`, `lte_earfcns_rsrp_boost_int`, `boosted_lte_earfcns_string_array`, `use_only_rsrp_for_lte_signal_bar_bool` | flip-rild (done) | −115/−105/−95/−85; 6 dB on 600–1199, 1950–2399 |
| SMS | `sms_requires_destination_number_conversion_bool`, `smsToMmsTextThreshold`, `emailGatewayNumber` | composer/send | true; 7 segments → MMS; 6245 |
| MMS | `enabledTransID`, `enabledNotifyWapMMSC`, `httpParams`, `uaProfTagName`, `mmsCloseConnection`, `maxMessageSize`, `maxImageWidth/Height`, `recipientLimit`, `maxSubjectLength`, `allowAttachAudio`, `aliasEnabled` | the MMS transport and the composer limits | true, true, MDN headers, `Profile`, true, 1 258 291, 2592×1944, 20, 80, audio attachments **not allowed**, true |
| Data cost | `carrier_metered_apn_types_strings`, `carrier_metered_roaming_apn_types_strings` | data-usage counter (which bearers count), data-off rules | home: default, dun, supl (MMS **not** metered); roaming: + mms |
| Data retry | `carrier_data_call_permanent_failure_strings` (+ retry config) | data bearer retry policy | list of permanent causes |
| APN editing | `allow_adding_apns_bool`, `read_only_apn_fields_string_array`, `apn_expand_bool` | Settings › APN | no adding; listed fields read-only |
| IMS | `carrier_volte_available_bool`, `carrier_volte_provisioned_bool`, `carrier_allow_turnoff_ims_bool`, `volte_replacement_rat_int` | flip-ims, Settings (no VoLTE off switch) | true, true, **false**, 6 |
| Emergency | `broadcast_emergency_call_state_changes_bool` and the ECC lists (RIL) | emergency state | true |
| Wi-Fi calling / video / RTT | `carrier_default_wfc_ims_*`, `rtt_*`, `*video*` | gated features (later) | present |

Not yet consumed: dial-string replacement, CNAP filtering, hide Hold on carriers that forbid it, audio
attachments not allowed on Verizon MMS, MMS bearer not counted as mobile data at home, no "turn VoLTE off" switch.
