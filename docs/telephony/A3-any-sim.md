# A3: any SIM, configured automatically

Inserting any SIM gives the operator pack and SBP, the data, IMS and MMS APNs, the modem's APN table, the
initial-attach APN, radio on and automatic network selection, with no user step. The pieces:

| Piece | What |
|---|---|
| `flip-carrier` | profile selection for every network, the attach APN by `ia` type, the Gen93 `EAPNSET` table |
| `flip-carrier-pack` | SIM → operator pack ([A](A-registration-sbp.md), [carrier-pack-lifecycle](carrier-pack-lifecycle.md)) |
| `flip-radio-restore` | runs both when the SIM becomes ready, after every backend start and after a modem reset ([Q](Q-ril-first-boot-order.md)) |

## Selection rules

1. Rows without an `apn` field are skipped (they would break `CGDCONT`).
2. A carrier-id mismatch (for example Cosmote 20201, Vodafone NL 20404, Telekom DE 26201) falls back to the operator's
   plain non-MVNO rows.
3. An unknown network, or a network with only other MVNOs' rows, gets a blank APN (the network assigns its default,
   3GPP), flagged `network_default`. Another MVNO's possibly authenticated APN is never borrowed.
4. EF_AD without the MNC length: Android's MccTable rule (3 digits for North American and Caribbean MCCs, otherwise
   2), preferring a database match.
5. The modem's APN table always has an IMS entry (the stock RIL's default `ims` when the carrier has none).

Coverage, measured offline against `carriers.json` (1272 networks): every network gets a data profile, unknown
networks included; no SIM fails on a missing MNC length (49 would without rule 4). A PIN or PUK is reported and never
answered automatically (no lock-outs).

Tests (host): `tools/telephony/test_flip_carrier_ia.py` (every database network, the fallbacks), `tests/test_carrier.py`,
`tools/telephony/test-carrier-pack.sh`.

## Limits

- Operator packs ship only for OP07, OP08, OP12, OP20 and OP236 on this firmware; other carriers run the modem's
  generic profile (OP00), as stock Android on this phone does.
- Verified on one carrier's SIM only; a SIM of another operator has not been inserted.
