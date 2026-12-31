# Rules for work in this repository

The hooks in `tools/hooks` enforce the first two: `git config core.hooksPath tools/hooks`.

- **A change that alters what is drawn ships with its captures.** Add the screen to `tools/ui-previews-all.sh` (invented
  data only), run it, `tools/ui-captures-changed.py --restore`, and commit the changed files in `docs/ui`. Nothing drawn
  changed: `FLIP_UI_UNCHANGED=1`, said in the commit message.
- **A change in `build/` or `tools/` has an entry in STATUS.md**, and the README's "What works" follows it. Nothing to
  report: `FLIP_STATUS_UNCHANGED=1`.
- **"Verified on the phone" and "tested on the computer" are different states** and are named as such everywhere. Test
  every path, the destructive ones too.
- **Shared components, no copies.** `docs/ui/STANDARD.md` is the standard of every screen. `tools/ui-checks.sh` reports 0
  and `tools/dup-lint.py` finds nothing new before a commit.
- **Reproducible.** Nothing is put on the phone by hand unless a tracked script produces it.
- **All carriers.** Behaviour comes from data for every operator, never from the SIM that happens to be inserted.
- **Private data stays out**: numbers, names, SIM and device identifiers, Wi-Fi names, addresses, calibration, traces,
  stock files. Screenshots show invented data or none.
- **Ask the owner before** flashing, installing on the phone, placing a call, or changing a carrier setting. Never call an
  emergency number.
- Kernel changes go to [linux_vortex_v3](https://github.com/MikeDev101/linux_vortex_v3).
