# First boot: stock's setup wizard and ours

Built and host-tested (`build/gui/first_boot.c`, `tools/ux/first-boot/test_first_boot_ui.py`, captures 480-485, 1130-1131); not
yet run on the phone (journey `first_boot` is written).

## Stock (`/system/priv-app/SetupWizard`, `com.hoperun.setupwizard`, versionName 11)
Screens (activities) and what they say (default-language strings of the APK):
- **Initialization** (`HomeActivity`): "Please wait while we prepare your phone."
- **Choose a Language** (`LanguageActivity2`).
- **Terms & Conditions** (`TermsActivity`, `WebViewActivity`): Agree.
- **SIM** (`UiccActivity`): "Your phone needs a SIM card to work…", "this SIM card is not readable", "not supported".
- **Phone Activation** (Verizon only: `setupguide_vzw_*`, "Activating now…", "Your phone number is %s").
- **Use Wi-Fi** (`WifiTipsActivity`): "A network connection is required to continue with setup", and "Data usage
  limited… Set up Wi-Fi".
- **Current residence** and the **age screens** (`CurrentResidenceActivity`, `Age18ConfirmActivity`,
  `AgeConfirmationRequireActivity`, `AgeRememberPasscodeActivity`, `AgeBaseRestrictionsActivity`): Utah / US law on
  minors' internet access; "Are you over 18 years old?"; a 4-digit Kids-profile passcode; under 18 the Browser is
  restricted.
- **Verizon Cloud** (`VerizonCloudActivity`, Verizon only).
- **Ready to go!** (`SummaryActivity`): "Setup complete", Got it!
Buttons: Next, Back, Skip, Agree, Got it!

## Ours
The wizard runs only while `/etc/flip/setup_pending` holds 1: `flip-firstboot` writes it on the phone's first boot
(a phone already in use never has it; on the Vortex V3 the image itself has it), and the wizard writes 0 at its end. At most five pages, in stock's order (Minimal mode is ours), from
the shared components and with no instruction text:

| Page | Shown | Keys |
|---|---|---|
| SIM card | only without a SIM: "No SIM card" (a locked SIM gets the SIM lock page by itself) | Next |
| Minimal mode | always: what it does, or "On" ([minimal-mode.md](minimal-mode.md)) | Turn on, which asks first (Turn off when on), then the next page; Next goes on as it is |
| Wi-Fi | always: whether it is connected | Set up (the Wi-Fi networks page), Next |
| Date & time | only when the network has not set the clock: the clock now | Set (the Date & time page), Next |
| Ready to go! | always: "Setup complete" | Got it! |

Back returns to the page before; on the first page it does nothing, so setup is never dropped by accident.

Not carried over: Verizon activation and Verizon Cloud (carrier services, not the phone's), Terms (stock's are TCL's
and Verizon's), the residence and age screens (they restrict a browser; this system has none), language (there is
one).
