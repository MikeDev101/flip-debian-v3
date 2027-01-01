# About phone, as stock's

Settings › About phone shows what a carrier or a repair shop asks for (the phone's number, IMEI, model, software,
regulatory label, licences), each on the page where stock has it. Pages that show an identity are never published
from the phone: journeys compare them with the phone's own answer without printing them, and captures use
fictional values.

## Stock (TctSettings, `res/xml/tct_about_phone.xml` and the pages it opens)

About phone is a list; each entry opens a page.

| Entry | Its page (`res/xml`) | Rows |
|---|---|---|
| My phone number | (a value) | the SIM's number |
| Status | `tct_device_info_status.xml` | IMEI, IMEI SV, IMS registration state, ICCID |
| Network | `tct_network_info.xml` | (the carrier and signal facts) |
| Battery | (the battery page) | |
| Hardware information | `tct_hardware_info.xml` | Model number, Hardware version, Up time, Lifetime calls, Warranty date code, Wi-Fi MAC address, Bluetooth address |
| Software information | `tct_software_info.xml` | Baseband version, Kernel version, Software version, SVN, App version, AOSP Version, Software status |
| Legal info | `tct_legal_info.xml` | Terms and conditions, Terms of Service, Privacy Policy, Warranty, RF Exposure, Hearing Aid Compatibility (HAC), Part 15 of the FCC Rules |
| E-Label | `TctElabelInfoActivity` (`tct_elabel_info.xml`; `*#07#` opens it too) | Model number, Date of Manufacture, CU reference, Bluetooth Declaration ID, FCC ID, Serial number, IMEI, Canada IC; two pictograms ([regulatory.md](regulatory.md)) |

(Developer options and Kids mode are in the same file; neither is part of this.)

## Ours

Settings › About phone is a list: My phone number, Status, Hardware information, Software information, Legal info,
E-Label. A value the phone cannot give reads "Unavailable" (stock's word), never a guess.

- **My phone number**: the SIM's own number (EF_MSISDN, the first record that holds one), read by
  `flip-device-identity` through the radio adapter's SIM read when the page opens: not with the general facts, not
  kept in a file, not logged. A SIM that holds none, no SIM, or no adapter reads "Unknown" (stock's word). The SIM
  reader and the adapter socket helpers are in `/usr/local/lib/flip/sim_reader.py`, shared with the voicemail-number
  tool.
- **Status**: IMEI, ICCID and IMS registration state, asked of `flip-device-identity status` when the page opens. The
  radio adapter passes the modem's `AT+CGSN` (IMEI), `AT+ICCID?` and `AT+CIREG?`, and the dial guard's list of
  harmless commands holds all three. Each fact comes from its own answer: one that fails reads "Unavailable" and
  leaves the others. The IMSI is not asked for. The values are held in the interface's memory while it runs, shown on
  this page only, and are in no file and no log.
  - IMEI SV (stock's fourth row) is not shown: the modem refuses `AT+CGSN=2` ("ERROR") and MediaTek's own query for it
    is not among the commands the guard lets through.
- **Hardware information**: Model number (the vendor property `ro.product.model`: 4058G on the test phone; each
  variant shows its own), Up time (hours:minutes:seconds, as stock), Wi-Fi MAC address, Bluetooth address (while
  Bluetooth is on; stock reads it from the running stack too).
- **Software information**: Kernel version, Software version (the system, "Debian 13.x"), Release (this
  system's own: the tag it was released under, such as v1.2.0, or "Unreleased" with the commit; `tools/install/release.py`
  writes it when the image is built), Stock firmware (the stock
  build the vendor parts and modem firmware come from, `ro.build.version.incremental`, for example UPEJ).
- **Baseband version** (Software information, first, as stock): the modem's `AT+CGMR` without its date, asked with
  Status's facts; without an answer the row is left out. On the TCL phones it has not been tried.
- **The Vortex V3** uses the same tools: its ModemManager plugin answers the same commands on the same socket.
  `vortex-identity` (a service at boot) writes the model and the build number of the stock system on the phone
  (`ro.build.display.id`, shown as Stock firmware) to `/run/android-props`, where flip-model writes them on a TCL phone.
- Hardware and Software values come from `flip-settings-info` (a test stands a directory in for `/`); nothing of the
  subscriber is read there.
- **E-Label**: the last entry, as stock; `*#07#` opens the same page ([regulatory.md](regulatory.md)).
- **Legal info**: before E-Label, as stock (below).

Not shown, and why:
- Hardware version and Warranty date code: stock reads them from NV items whose location is not traced.
- Lifetime calls: could be summed from the call log; not built.

### Legal info

Stock (TctSettings of UPEJ, decompiled with jadx 1.5.0): About phone's entry `about_phone_legal_title` "Legal info",
between Software information and E-Label, opens `TctLegalInfoFragment`, a plain `DashboardFragment` of
`res/xml/tct_legal_info.xml`: Terms and conditions, Warranty, RF Exposure and Hearing Aid Compatibility (HAC)
(fragments of TctSettings' `com.android.settings.legalinfo`), Terms of Service and Privacy Policy (intents
`com.tct.gdpr.TERMSODSERVICE` and `com.tct.gdpr.PRIVACYPOLICY`) and Part 15 of the FCC Rules
(`com.tct.deviceinfo.FCCRuleActivity`). It has no open-source licence entry: AOSP's `about_legal.xml` ("Licence",
"Open source code licences") is in the APK, but neither `tct_about_phone.xml` nor `tct_legal_info.xml` links to it.
Those seven texts are TCL's and are not copied. In their place this system lists the licences of what it is made of:

- **The list**: a row for each directory of `/usr/share/doc` that holds a `copyright` file, by name. That is Debian's
  record of every installed package (policy 12.5; a directory that is a link to another package's, as `libgcc-s1` to
  `gcc-14-base`, is its own row) and LVGL's licence (`/usr/share/doc/lvgl/copyright`, the pinned release's
  `LICENCE.txt`). This system's own entry, **flipian**, comes first; the others are sorted. 40 rows a page with
  Previous and More; the keypad searches every row (the shared type-to-search). Nothing to list reads "Licences
  unavailable" (the shared empty state).
- **This system's text** is `/usr/share/doc/flipian/copyright`, made at build time by
  `tools/open-source/phone-notice.py` (a `gen` line of `tools/install/manifest.txt`): `NOTICE`,
  the project's `LICENSE` (GPL version 3), then every licence file NOTICE names (libvterm, Roboto's Apache 2.0, the boot art, the
  keypad dictionary, the carrier data, libphonenumber, the ringtones' and wallpapers' credits, FFmpeg's LGPL,
  zlib, and those in `tools/open-source/licences/`), each once under the path NOTICE gives. Only files Git tracks are taken; a named licence file that is missing
  stops the build. `/usr/share/doc/flip-media/` has no `copyright` file, so it is not a second row.
- **A row opens its text** in the shared page of text, `page_text_file` (`build/gui/ui_components.c`), also used by
  Files' text viewer: the file is read PAGE_TEXT_WINDOW (16 384 bytes) at a time, cut at a line's end; Up and Down
  scroll 48 pixels, and past the end of a window Down turns to the next one (from its top), past the top Up to the
  one before (at its bottom). Memory is one window plus the start of each window passed, whatever the file's size.
  Control characters other than the line break show as spaces. An unreadable file reads "Text unavailable", an
  empty one "No text". Debian's largest on this image is 109 644 bytes (`perl`, `perl-base`, `libperl5.40`), seven
  windows.
- The files are world-readable: the interface reads them itself, with no helper.

Not covered: the OFL texts of the Terminus font (in `font_terminus.h`) and of LVGL's built-in Montserrat and Font
Awesome are named in NOTICE but not held in the repository, so the phone shows the names, not the texts. The stock
firmware's own components (the vendor daemons) are not listed: they come from the user's own firmware and are never
distributed.

## Tests and captures

- Host: `tests/test_about_phone.py` on the real ARM interface (the list, each page, "Unavailable", "Unknown");
  `tests/test_wifi_hotspot.py` `SettingsFacts` (the facts under a stand-in root, empty when a source is absent);
  `tests/test_device_identity.py` (the phone number: the first record that holds one, international numbers, none,
  no SIM, no adapter, a SIM changed between two reads; Status: the three facts, the forms the modem answers in, one
  failing answer leaving the others, nothing but the three commands asked); `tests/test_legal_info.py` (the real ARM
  interface on synthetic copyright files: order, paging, search, opening a text, "Text unavailable", "No text",
  "Licences unavailable", a 3.7 MB file held a window at a time); `tools/open-source/test_phone_notice.py` (the
  notice's text, the same bytes every time, only tracked licence files, a missing one stops it).
- On the phone: journeys `about` (each row's value compared with what the phone itself answers; only the Software
  page is published) and `legal` (the phone's notice is exactly what `phone-notice.py` makes from the checkout; order,
  windows, More and Previous, search; the list is published).
- `build/targets/vortex-v3/tests/test-vortex-identity.sh` (the stock build from an ext4 image, absent, malformed).
- Captures: 66 and 917 (About phone), 911 to 914 (Hardware and Software information), 915 and 916 (Status), 1025 to
  1036 (Legal info: the list, this system's text, a package's text, the second page, "Text unavailable", "Licences
  unavailable"), light and dark, with synthetic values.
