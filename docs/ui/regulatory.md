# The regulatory page (`*#07#`) and the E-Label, as stock's

`*#07#` opens stock's E-Label: the phone's regulatory label (model, date of manufacture, CU reference, Bluetooth
declaration, FCC ID, serial number, IMEI, Canada IC where the model has one) and two pictograms. Traced offline from
the stock images; verified on the phone (journey `elabel`).

Two activities of TctSettings answer `android.settings.SHOW_REGULATORY_INFO`. AOSP's `RegulatoryInfoDisplayActivity`
is disabled on this phone (its picture, `regulatory_info.png`, is a 1 x 1 grey pixel); TCL's `TctElabelInfoActivity`,
the E-Label, is what opens.

## Stock

### `*#07#`
- `GcsDialer.apk` (the dialler, `/system/priv-app/GcsDialer`) and `TctGcsTeleService.apk` both hold
  `SpecialCharSequenceMgr.handleRegulatoryInfoDisplay`: the digits exactly `*#07#` (checked on every change of the
  dialler's digits, no Call key) start `new Intent("android.settings.SHOW_REGULATORY_INFO")`
  (`build/logs/smali/TctGcsTeleService/smali/com/android/phone/SpecialCharSequenceMgr.smali` lines 596-621;
  the dialler's dex holds the same strings: `*#06#`, `*#07#`, `handleRegulatoryInfoDisplay`).
- `TctSettings.apk` (`/system/priv-app/TctSettings/TctSettings.apk`, 60 644 651 bytes in UPEJ) declares the action
  twice in its manifest:
  - `com.android.settings.RegulatoryInfoDisplayActivity` (AOSP), `android:enabled="@bool/config_show_regulatory_info"`,
    which is `false` (resource `0x7f050041`; no runtime resource overlay changes it: the product's
    `TctSettings-overlay.apk` holds only the strings and booleans listed below). It would show
    `res/drawable/regulatory_info.png`, which is a 1 x 1 grey pixel (67 bytes).
  - `com.tct.deviceinfo.TctElabelInfoActivity`, enabled: **this is the page `*#07#` opens**.
- About phone's last entry (`res/xml/tct_about_phone.xml`), **E-Label** (`string/about_phone_e_label_title`), opens
  the same activity by class name. The entry before it, **Legal info** (`tct_legal_info.xml`), lists TCL's own texts
  (Terms and conditions, Terms of Service, Privacy Policy, Warranty, RF Exposure, Hearing Aid Compatibility, Part 15
  of the FCC Rules); see "Not built".

### The E-Label page (`TctElabelInfoActivity`, layout `res/layout/tct_elabel_info.xml`)
A title bar "E-label" and a scroll view of label/value pairs, then two pictures. Its one softkey is the centre one,
**OK** (`string/okay`), which closes it; Back closes it too. In stock's order (decompiled with jadx 1.5.0):

| Label (stock string) | Value |
|---|---|
| Model number (`hardware_model_number_title`) | `ro.product.model` |
| Date of Manufacture (`elabel_manufacture_title`) | `ro.tct.trace.datahdt` decoded by `getHDTTime`: day from `123456789ABCDEFGHIJKLMNOPQRSTUV`, month from `EFGHIJKLMNOP`, year from `KLMNOPQRSTUVWXYZABCDEFGHIJKLMNOPQ` (+2001; the first match, so the repeated letters K to Q read as 2001 to 2007), shown as `Date: YYYYMMDD`; a code of another form `Date: ********`; none: "Unknown" (`device_info_default`) |
| CU reference (`cu_reference`) | `ro.tct.curef`, or "NA" |
| Bluetooth Declaration ID (`bt_id_title`) | `D044937` (the layout's text; the code sets `D059821` only for `ro.product.device` `Gflip6_GC`, not a Flip 2 family) |
| FCC ID (`fcc_id_title`) | `string/def_settings_fcc_id` of the product overlay (`2ACCJN064` for `Gflip6_GC`, `2ACCJN060` for `Gflip65_DISH`: neither is a Flip 2 family) |
| Serial number (`status_serial_number`) | `Build.getSerial()` (`ro.serialno`, the stock lk's `androidboot.serialno`); on the TracFone build (`def_settings_operator` = `tf`) the IMEI, or the MEID with a SIM of MCC 311 MNC 480 (`config_show_meid_as_serial_number`) |
| IMEI (`status_imei`) | `TelephonyManager.getImei()` |
| Canada IC | `string/def_settings_canada_ic` of the product overlay; when it is empty, label and value are hidden |

Then `ImageView` `audio_warning_icon` (`drawable/audio_warning`, `res/drawable-mdpi-v4/audio_warning.png`: 48 x 48,
grey + alpha, 899 bytes stored, CRC `7876bd71`; the hearing-damage warning; hidden only on `Gflip65_DISH`) and an
`ImageView` of `drawable/trash_can` (`res/drawable-mdpi-v4/trash_can.png`: 48 x 48, palette with transparency, 830
bytes stored, CRC `cb1df41d`; the crossed-out wheelie bin of the WEEE directive), each `layout_marginTop` 8 dp,
centred. Both are black on transparent. The display density is 160 (`ro.sf.lcd_density`), so they are drawn at 48 x 48.

Where the values come from:
- `ro.tct.trace.datahdt` and `ro.tct.curef` (and `ro.vendor.tct.curef`) are set by stock's own `/system/bin/init`
  from `/dev/block/platform/bootdevice/by-name/proinfo`: a helper called at `0x6fc7a` of init (Thumb) reads
  `ro.tct.trace.datahdt` from offset 163 (`0xa3`), 3 bytes, and `ro.tct.curef` from offset 166 (`0xa6`), 20 bytes.
  The same helper reads `ro.tct.trace.bsn` (offset 12, 15 bytes), `ro.tct.trace.pft` (122, 1),
  `ro.tct.trace.pth` (39, 2) and `ro.tct.trace.bt` (309, 6); the E-Label shows none of those. The CUREF's first
  five bytes are the SKU model prefix `flip-model` already read (docs/audit/variants/flip2-matrix.md section 8).
- Per family (every complete super on the dump server, 19 builds read; `ro.product.device` from the product
  partition's `build.prop`, the strings from `/overlay/TctSettings-overlay.apk`):

| Family | Device | FCC ID | Canada IC | Operator | Serial number shows |
|---|---|---|---|---|---|
| 4058G (UPEJ, UP2H, UPA1, UPBO, UPE1, UPE6) | `Gflip6_NA_OM` | 2ACCJN059 | none | naom | ro.serialno |
| 4058R / 4058C (NH7A, NH62, NH6B) | `Gflip6_ATT` | 2ACCJN060 | none | att | ro.serialno |
| 4058E (QK6V, QK5Q, QK6R) | `Gflip6_CAN` | 2ACCJN063 | 9238A-0112 | can | ro.serialno |
| 4058L1 (PJEP, PJE6, PJEE) | `Gflip6_USCC` | 2ACCJN059 | none | uscc | ro.serialno |
| T408DL (KEFS, KEE7, KEEZ, KEFH) | `Gflip6_TF` | 2ACCJN059 | none | tf | the IMEI |

  The two pictures are byte-identical in all 19 builds (same CRC and size). The layout is the same in every family;
  the 4058R build sets the Bluetooth ID from the layout only (no `initBtId`), with the same value.

## Ours

- `*#07#` as typed opens the **E-Label** page at once and clears the dialler's digits (`build/gui/apps.c`
  `dial_codes_typed`, the same place as `*#06#`); never sent to a network. Settings › About phone has the stock
  entry **E-Label** last (`build/gui/settings.c`, section `ELABEL`).
- The page is a Settings page of the shared information rows, stock's labels in stock's order. Its centre softkey
  is stock's **OK**, which closes it, and Back; Up and Down scroll it (it has nothing to focus).
- The values are asked of `flip-device-identity label` when the page opens, as Status asks for the IMEI: held only
  while the interface runs, in no file and no log, never published from the phone. It answers:
  - `model` from `/run/android-props`; `manufactured` (`YYYYMMDD`) and `cu_reference` from
    `/run/flip-device/trace`, which `flip-model` writes at boot from proinfo under stock init's property names:
    one read of the 23 bytes at `0xa3` (the date code and the CUREF; the SKU prefix is its first five), nothing
    else of proinfo;
  - `fcc_id`, `canada_ic`, `bt_declaration` and the serial number's rule from the row of
    `/usr/share/flip/models/regulatory.tsv` for `ro.product.device` (`flip_device.label()`): public regulatory
    identifiers of each model, the table above;
  - `serial` from `androidboot.serialno` on `/proc/cmdline` (the IMEI on `Gflip6_TF`), `imei` from the modem's
    `AT+CGSN` (the only modem command it sends).
- Stock's words for a value that cannot be read: "Unknown" (date), "NA" (CU reference), "Unavailable" for the rest
  (this OS's word for an About phone value it cannot give); the Canada IC row only where the model has one.
- Differences from stock, on purpose: the date reads `20260105`, not `Date: 20260105` (the row's label already says
  what it is), and a date code of another form reads "Unknown", not `Date: ********`. With a Verizon-network SIM
  (311-480) stock's T408DL shows the MEID as the serial number; this OS does not read an MEID and shows the IMEI.
- The two pictures: `tools/extract-regulatory.py`, run by `build/extract-android-rt.sh`, reads `TctSettings.apk`
  from the user's own system image with debugfs, takes `res/drawable-mdpi-v4/audio_warning.png` and `trash_can.png`,
  decodes each with ffmpeg to the 48 x 48 BGRA square the interface's picture component reads, checks both (size,
  something drawn) and publishes them into `build/android-rt/media/regulatory/`, the phone's
  `/opt/android/media/regulatory/`. `tools/platform/android-rt/android-rt-check.py` refuses a runtime without them,
  as it refuses one without the stock tones. They are never in Git. The page draws them centred under the rows in
  the text colour (`page_mark`: `page_photo`'s band, drawn as a row's stock icon is), so they are black on the light
  page and white on the dark one, as stock's black marks would be on its light page. If the files are not there,
  nothing is drawn in their place.

## The Vortex V3

- **Stock**: its MtkSettings has AOSP's screen only, switched off (`config_show_regulatory_info` false, the 1 x 1 grey
  picture, an empty `regulatory_info_text`), and `*#07#` in MtkDialer asks for that screen. Its label is printed, under
  the battery. So the page here is the same E-Label with the phone's own row of `regulatory.tsv`.
- **Source**: the FCC filing 2ADLJ-V3 (Xwireless LLC, granted 2023-12-01; <https://fccid.io/2ADLJ-V3>). Its label
  exhibit reads "Vortex, Mobile Phone, Model Number: V3, FCC ID: 2ADLJ-V3". From the grant for the cellular
  transmitters: "HAC Rating: M4T3-2011"; the highest reported SAR 0.69 W/kg at the head and 0.79 W/kg worn on the body
  (measured at 1.0 cm). The higher 0.94 W/kg of several transmitters at once is in the grant and is not shown.
- **Rows**: Model number (V3, as stock's `ro.product.model`), FCC ID, Serial number, IMEI, Hearing aid rating, SAR
  head and body, and FCC part 15: the statement of 47 CFR 15.19(a)(3). The date of manufacture, the CU reference and the
  Bluetooth declaration are TCL's: `flip-device-identity label` does not name them for this phone and the page leaves
  their rows out. A tool that fails still shows stock's words. No pictograms: this phone's firmware and label have none.
- **Serial number**: the start of proinfo (MediaTek's barcode), which the stock lk passes to Android as
  `androidboot.serialno`; checked equal on the phone. Our kernel's command line does not carry it. Read only when the
  page asks.

## Not built
- **Legal info** as stock's: its entries open TCL's own texts (terms, privacy policy, warranty, RF exposure, HAC,
  FCC Part 15), which are not copied. In their place it lists this system's licences
  ([about-phone.md](about-phone.md#legal-info)).
- The stock "E-label" blue title bar: the page has the OS's own title bar, as every page.
- `Gflip65_DISH` and `Gflip6_GC` rules (another FCC ID, no hearing warning, another Bluetooth ID): not Flip 2
  families; a phone with an unknown device reads "Unavailable" for the fixed facts.

## Acceptance
- Host: `tests/test_elabel.py` (the real ARM interface: `*#07#` opens it at once and OK returns to the cleared
  dialler; About phone's last entry opens it; every row in stock's order; both pictograms drawn in the text colour,
  light and dark, measured on the framebuffer; the Canada IC row only with a value; without the pictures nothing
  stands in; a failed tool reads "Unavailable", "Unknown", "NA"); `tests/test_device_identity.py` `Label` (every
  family's row, the TracFone serial number, the date code as stock decodes it, nothing guessed, only `AT+CGSN`
  asked); `tests/test_extract_regulatory.py` (synthetic system images: both pictures exactly as decoded, a firmware
  without them or with others changes nothing, `--check`); `tools/platform/multi-model/test_multi_model.py`
  (`flip-model` publishes the date code and the CUREF, nothing around them; the read is the 23 bytes at `0xa3`:
  that test needs strace); `tests/gui_dial_device.c` (`*#07#` opens the page, nothing toward a network);
  `tests/test_about_phone.py` (the list ends with E-Label).
- Captures: 1154 to 1157 (the Vortex V3's label, its start and end, light and dark); 1019 to 1024 (the page, scrolled to the pictograms, nothing readable; light and dark, synthetic
  pictograms drawn by `tools/ui-preview-fixtures.py`), 66 and 917 (About phone with E-Label).
- On the phone: journey `elabel`: `*#07#` from Home opens the page at once; the model, CU reference and FCC ID are
  what `flip-device-identity label` answers on the phone; both pictograms are drawn at its end; OK returns to the
  cleared dialler; About phone › E-Label opens the same page and Back returns. It needs a build whose runtime was
  extracted with `tools/extract-regulatory.py`. The page is never published (it shows the serial number and IMEI).
- The interface asks `flip-device-identity label` through `flip-hookd`, whose verb table
  (`build/tools/flip-ui-hook.h`) must allow `label`; `tests/test_hookd.py` and `tests/test_ui_hook_verbs.py` check
  that every command the interface hands to the broker is one it allows.
