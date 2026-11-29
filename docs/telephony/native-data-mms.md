# Native cellular data and MMS integration

## Data calls

The stock RIL takes typed v15 data-call requests: setup (27, the firmware's 16-string ABI), list (57) and release
(41). The MMS APN (VZWAPP on the test line) uses profile id 4 with modem_cognitive=true; the APN merge keeps the stock
metadata, and the US Mobile override keeps this identity ([data-setup-profile](data-setup-profile.md)).

MediaTek returns synthetic CIDs such as 1210, which are valid release ids, and may report the local IPv4 address as
the gateway; the helper then uses a direct device route. Dedicated routing tables and output-interface rules serve
sockets bound to the context (`SO_BINDTODEVICE`); other programs keep their normal default route
([L](L-mobile-data.md)). `flip-data up mms` returns a private context for MMS HTTP and DNS; `flip-data down mms`
releases the native context and its rules. A failed Linux configuration rolls back the native allocation; a failed
release keeps the lease for cleanup.

Registration reporting combines EPS, packet and circuit registration, preferring a registered LTE domain while keeping
working 2G/3G service and roaming; SIM removal clears stale service; CGREG's optional quoted RAC is not mistaken for
the access technology.

## MMS

The `tools/telephony/mms` package is installed in the image. HTTP to the MMSC goes over the MMS context. Submission
needs stock's sender headers and the model's UA profile; the per-carrier HTTP-parameter table is installed with the
modules, including the behaviour for missing values. The inbox takes the sender from the MMS `From` field, not from the
WAP transport's own-number address. An ambiguous submission is never retried automatically. Verified on the phone:
picture messages sent to and received from a far end ([docs/messages](../messages/media.md)).

## SMS through the RIL

The bridge turns SMS submission into typed RIL request 25, keeping the SMSC and TPDU boundaries and returning the real
message reference. Host tests cover successful, malformed and concurrent requests; on the phone a four-part Unicode
text came back intact with a Delivered report.

## Carrier database

Stock product APNs with AOSP gap filling ([A4](A4-stock-apn-merge.md)): 1579 networks, 652 with an IMS profile and
1039 with an MMS profile; every network passes selection and modem-table generation offline. Only one carrier's SIM
has been tested on the phone.
