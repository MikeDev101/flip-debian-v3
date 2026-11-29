# D: Every stock app and what this port does about it

Inventory of `system/app`, `system/priv-app`, `product/app|priv-app`, `vendor/app` (123 packages). Decision:
**Replace** (an equivalent of our own), **Replicate** (the essential behaviour in our stack, no UI of its own), **Run**
(the stock binary under Debian; native code only), **Ignore** (Android-only plumbing; reason given). How far each area
is proven: [FEATURES.md](../FEATURES.md).

## Phone duties

| Stock app | What it does | Decision | This port |
|---|---|---|---|
| GcsDialer, TctGcsPhone, TctGcsTeleService, TctGcsTelecom, OP07/08/12 Dialer/TeleService/Telecom(m) | dialler, call UI, in-call (hold, swap, conference, merge), call settings, MMI codes, per-operator call behaviour | Replace (GUI) + Replicate operator rules | dialler, calls, hold, two calls, call settings, MMI codes; merge not built |
| FPMessaging, MtkMmsService | SMS/MMS UI and MMS transport | Replace | done |
| FPContacts, FPContactsProvider, OP07/08/12Contacts | contacts, SIM contacts import, operator contact rules | Replace | contacts done; SIM contacts import not built |
| BlockedNumberProvider | call and SMS blocking | Replace (contact flag + call/SMS filter) | not built |
| CallLogBackup | call log | Replace (call log store) | done |
| CallRecorderService | call recording | Replace (optional; legal notice per state) | not built |
| **FPWea**, CellBroadcastServiceModulePlatform | **Wireless Emergency Alerts** UI, channel config | Replace (channel activation, alert screen, tone) | done ([D](../telephony/D-emergency-alerts.md)); no real alert received yet |
| **FPEmergencyInfo** | emergency information on the lock screen | Replace (ICE information screen) | not built |
| **Stk1**, SimAppDialog | **SIM Toolkit** menu, proactive commands | Replace (STK agent + menu) | headless agent in the RIL bridge answers every proactive command (`build/tools/rild-stk.h`); no SIM services screen |
| ImsService, OP08Ims, OP12Ims, TctWFCManager, serviceEntitlement, ImsServiceEntitlement | IMS control, operator IMS rules, Wi-Fi calling, entitlement | Replicate (flip-ims + operator rules) | VoLTE done; Wi-Fi calling not built |
| **OP12ImsPco** | Verizon PCO handling (IMS APN PCO value 3/5 or EMM reject 8 → sign-up portal notification, data and radio dialogs) | none needed | not active on this model: `PCOBootCompletedReceiver.isOp12BrandedDevice()` requires `persist.op12.model=0`, which neither the 4058G build nor the OP12 pack sets, so stock ignores PCO here (PCO URCs 1046/3053 can only be logged) |
| **Gba** | GBA bootstrapping for **XCAP/Ut** (call forwarding, waiting and CLIR settings over VoLTE) | the modem runs XCAP and GBA itself (MD-XCAP); replicate the per-SIM config ([H](../telephony/H-supplementary-services.md)) | per-SIM config not built; the Verizon family uses `*72`/`*73` feature codes (no Ut) |
| VZWAPNLib, VZWAPNService | Verizon APN classes and table maintenance | Replicate | VZWADMIN (class 2) kept in the APN sync |
| CarrierExpress | operator pack switch (SBP) | Replicate | `flip-carrier-pack` and `CXP_SBP` ([A](../telephony/A-registration-sbp.md)) |
| CarrierDefaultApp, CarrierLoginEngine, GcsOtaProvisioning | captive portal and carrier login, carrier provisioning at first boot | Replicate the essentials (detect "not provisioned" PCO or portal; tell the user) | not built |
| **TctOMADMStack** | **OMA-DM device management** (Verizon pushes config, PRL-like settings, FOTA triggers) | Investigate which Verizon requirements need it; likely Ignore for an MVNO, with the risk documented | not investigated |
| **TctSarReducer** | **SAR**: lowers TX power on head, hotspot and headset conditions | Replicate (regulatory) | done ([F](../telephony/F-sar.md)) |
| MtkTelephonyProvider | APN database, SMS/MMS database | Replace | `carriers.json` from the product APN file ([A4](../telephony/A4-stock-apn-merge.md)); `messages.sqlite` |
| MtkTelephonyAssist, MtkCapCtrl, ONS | MTK telephony helpers, capability control, opportunistic network | Ignore (single SIM; no ONS) | |
| LPPeService, LocationEM2, NonFrameworkLbs, FusedLocation | LTE positioning (LPPe), GNSS engineering UI, location | Run `mnld`/`agpsd`; replicate LPP for E911 | GNSS sessions run; no fix yet ([E](../telephony/E-gnss-e911.md)) |
| JrdFota | firmware OTA | Replace with our update system ([I](I-system-services.md)) | releases and deploy ([RELEASES.md](../RELEASES.md)) |
| EngineerMode, MMITest | engineering and factory tests (band lock, RF tests, key and screen tests) | Replace with a minimal engineer menu | not built |

## Everyday apps

| Stock app | This port |
|---|---|
| FPDeskClock (clock and alarm), Calculator, Note, TctSoundRecorder, TclMusic, JrdGallery, TctCamera, FileManager | replaced by our own apps |
| FPCalendar, FPCalendarProvider, CalendarImporter | storage layer built (host); no Calendar app yet |
| KikaIME_TF (T9 keyboard), UserDictionaryProvider | replaced (T9 engine with learned words) |
| PicoTts, Readout | not built (accessibility: reading the screen or the caller's name) |
| Chromium, webview, HTMLViewer, ChromeCustomizations, PartnerBookmarksProvider, QuickSearchBox | ignored (a keypad browser is a separate project) |
| FPEmail | not built |
| MtkBluetooth | replaced (BlueZ and our UI) |
| MtpService | not built (USB file transfer: an MTP gadget or mass storage) |
| TctSettings, MtkSettingsProvider, SettingsIntelligence | replaced |
| SetupWizard, ManagedProvisioning, GDPR, OneTimeInitializerGo | replaced by a short first-boot setup (host-tested) |
| Launcher3, JoySystemUI | replaced (flip-ui) |
| AutoDialer | ignored (factory code dialler); `*#06#`-style codes are MMI codes in the dialler |

## Android plumbing (ignored, with reason)

BackupRestoreConfirmation, SharedStorageBackup, LocalTransport (Android backup; our backup design: [I](I-system-services.md));
CertInstaller, KeyChain (Android certificate store; Debian has ca-certificates); CompanionDeviceManager,
DownloadProvider(Ui), DynamicSystemInstallationService, ExtShared, ExternalStorageProvider, FunctionSys,
InProcessNetworkStack, InputDevices, PackageInstaller, PacProcessor, PlatformCaptivePortalLogin,
PlatformNetworkPermissionConfig, ProxyHandler, Shell, StatementService, TraceurGo, VpnDialogs, ModuleMetadata, network
and tethering resource overlays, mcRegistry (TEE trustlet registry: only if the TEE is used).

No FM radio app ships on this firmware, although `fmradio_drv.ko` exists and stock rc loads it; the FM hardware
(antenna path) is unverified, so FM is not offered.
