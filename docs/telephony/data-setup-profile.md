# Setup-call profile ids versus bulk profile ids

The stock `DcTracker.setupData` (lines 2029-2033 of the extracted telephony-common smali) starts the connection
profile id at **-1**. Only a persistent APN reads its configured profile_id; a persistent zero id then calls the virtual
`getApnProfileID(apnType)`. MtkDcTracker inherits this setup method; its role lookup (lines 2215-2243) returns default
0, IMS 2, FOTA 3, CBS 4, MMS 1001, SUPL 1002 and other role ids. `MtkDataConnection.onConnect` (lines 466-469) passes
that id into `DcTracker.createDataProfile(ApnSetting,int,bool)`.

Bulk synchronization calls the other overload and uses the APN setting's stored profile id, so a correct 72-byte bulk
ABI ([data-profile-abi](data-profile-abi.md)) does not justify using the stored id for every setup call. The APN class
is independent of both.

The data helper follows the setup rule for its two roles: a non-persistent default or MMS APN gets -1; a persistent
explicit id keeps it; a persistent zero becomes default 0 or MMS 1001. Unknown authentication follows `DataProfile`:
none with no user name, PAP/CHAP otherwise. APN type bits use the stock `ApnSetting` mapping, shared with the bulk
serializer: default+supl is 21 (including hipri), MMS+CBS is 130. No APN name, carrier pack, modem firmware, radio mode
or vendor route is substituted. Host regressions cover a stored 0 for a dynamic APN, lost type bits, a lost MMS role id
and unknown authentication with a user name.

Verified on the phone: the MMS context (profile 4, types 130, persistent) activates IPv4 in about 1.1 s and releases
without losing IMS or the vendor IPv6 state. A default setup (profile -1, types 21, not persistent) is still refused in
0.4 s (cause 33, retry -1, unspecified), so the corrected parameters do not explain the test line's refusal
([default-data-modem-refusal](default-data-modem-refusal.md)); no automatic retry follows an unspecified delay for this
cause.
