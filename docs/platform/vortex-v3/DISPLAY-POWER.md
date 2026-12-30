# Vortex V3 display power management

## Status

Validated on physical hardware with Linux 6.18.67,
build #13, December 8, 2026.

## Internal LCD

- Native ST7789P3 panel sleep and wake.
- Display off (0x28), followed by sleep in (0x10).
- Sleep out (0x11), followed by display on (0x29).
- Backlight disabled before entering sleep.
- Backlight enabled after successful framebuffer transfer.
- Requested brightness retained across transitions.
- Panel remains asleep when no KMS client activates it.
- Seven successful sleep/wake cycles.

## External LCD

- Explicit MIPI DCS display-off and sleep-in commands.
- Existing hardware reset and initialization on wake.
- Backlight controlled by the MIPI DBI DRM helper.
- Five sustained sleep/wake cycles.
- Fifty successful sleep-state samples.
- Independent of the internal LCD.

## DRM client ownership

The kernel framebuffer console restores its display
configuration when the last userspace DRM fd closes.

This behavior is intentional and does not indicate a
panel power-management failure.

The drm-panel-cycle diagnostic retains DRM master
ownership and toggles the CRTC ACTIVE property.

Source:
build/targets/vortex-v3/tests/drm-panel-cycle.c

## Limitations

- Internal actual_brightness currently reports requested
  brightness rather than the effective output.
- Physical power consumption has not been measured.
- Display clocks and power domains remain enabled.
- Panel supplies are not fully managed.
- System suspend and hardware context restoration have
  not been validated.

## Recovery

artifacts/vortex-v3/milestones/display-sleep-working/
