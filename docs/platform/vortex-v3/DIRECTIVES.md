# Project: Vortex V3 Native Linux OS and Motorola RAZR V3 Recreation

## 1. Project mission

Develop a complete, standalone Linux-based operating system for the Vortex V3 flip phone that closely recreates the original Motorola RAZR V3 software experience while providing modern connectivity, applications, security, and hardware functionality.

This is a full hardware enablement and operating system development project, not merely a Linux desktop environment running on Android hardware.

The finished operating system must:

- Boot directly from internal eMMC storage without requiring an external SD card.
- Replace Android as the primary operating system.
- Run a maintained mainline-derived Linux kernel.
- Support all available hardware to the fullest practical extent.
- Provide functional LTE data, SMS, VoLTE, and VoWiFi.
- Provide reliable power management, charging, suspend, and standby.
- Recreate the original Motorola RAZR V3 software appearance and behavior with modern, maintainable implementations.
- Include a modern Firefox/Gecko-based web browser.
- Be fully usable through the physical keypad and navigation controls.
- Be reproducible, maintainable, and open source wherever possible.

Existing proprietary hardware firmware, modem firmware, and bootloader stages may remain where technically necessary.

Android must not be required as the host operating system.

## 2. Development environment and existing work

The existing project resides at:

`/home/user/Documents/VORTEXV3_LINUX/`

Inspect this directory thoroughly before beginning development. Existing scripts, source code, patches, build artifacts, firmware images, documentation, and hardware discoveries should be reused wherever appropriate.

Do not unnecessarily recreate existing functionality.

### Current hardware and software baseline

The physical Vortex V3 currently has:

- An unlocked bootloader.
- Working Fastboot access.
- Working Magisk root access when booted into stock Android.
- Working ADB access under Android and Linux.
- A functional Debian installation booting from an external SD card.
- A vendor-derived Linux 4.14.186 kernel.
- An armv7l running kernel environment.
- Working graphics.
- Working internal LCD.
- Working external LCD.
- Working T9 keypad.
- Working hotkeys.
- Working lid-open and lid-close detection.
- A functional Phosh environment.

The phone can switch between stock Android and Debian by replacing the `boot_a` partition image.

The reported SoC is MediaTek MT6739. Verify its identity and revision from existing firmware and hardware evidence.

The Cortex-A53 architecture is capable of AArch64 execution, but the current kernel operates in a 32-bit environment. Investigate bootloader support, firmware requirements, and compatibility constraints before deciding whether the final mainline kernel and userspace should be ARM32 or ARM64.

### Existing boot images

Current working Linux boot image:

`out/native/linux-boot-backup.img`

- Partition: `boot_a`, previously identified as `/dev/mmcblk0p26`.
- Size: 24 MiB.
- SHA-256: `a5fc21336344f4c05ca2a6bf90b364baac3b9adb3e9177430fedf58d076c5c10`

Working rooted Android rollback image:

`out/native/magisk-rollback.img`

- SHA-256: `f0046a607b188ca9fce04c3ce5bc240ee3a09147bcd8cc28465097c0cf80eb50`

Both images have previously been flashed successfully, and Linux was successfully restored following the Android firmware extraction.

Preserve these known-good images. Do not overwrite them with experimental builds.

### Existing firmware backup

A verified stock firmware dump already exists at:

`firmware/v3-magisk-full-dump/`

The backup occupies approximately 3.2 GiB and includes:

- All 45 GPT partitions other than userdata.
- `super.img`.
- `nvram.img`.
- `nvdata.img`.
- `proinfo.img`.
- `md1img_a.img` and `md1img_b.img`.
- `lk_a.img` and `lk_b.img`.
- `boot_a_magisk.img`.
- `boot_a_stock.img`.
- `flashinfo.img`.
- `preloader_boot0.img`.
- `mmcblk0boot1.img`.
- Primary and backup GPT data.
- Partition sizes and SHA-256 checksums.

Existing runtime metadata includes:

- `props.txt`
- `partitions.txt`
- `block-map.txt`
- `dumpsys-battery.txt`
- `dumpsys-audio.txt`
- `tinymix.txt`
- `vendor-inventory.txt`
- `SHA256SUMS`

All partition image sizes were verified, and several critical partitions were additionally verified against their on-device SHA-256 hashes.

The userdata partition, previously identified as `mmcblk0p45`, was intentionally excluded.

Treat this backup as an existing completed development milestone. Verify its availability and integrity as needed, but do not repeat the entire firmware extraction without a technical reason.

The existing dump is not a complete byte-for-byte eMMC backup because userdata was excluded. Address this before destructive storage migration.

### Last known device state

The device was restored to its Linux boot image and successfully booted into Debian.

Verified state:

- Hostname: `vortex`.
- Kernel: Linux 4.14.186 armv7l.
- Linux ADB connectivity operational.
- `boot_a` matches the known-good Linux image.
- `vortex-phosh.service` is active.

Previously identified outstanding issues include:

- `vortex-fb-console --kmsg` overlapping the graphical environment during boot.
- Phosh font scaling.
- Lockscreen automatic slide-up.
- Battery indicator alignment.
- Cursor hiding.
- Battery gauge functionality.
- Audio and vibration.
- DNS and Wi-Fi connectivity.

Phosh-specific cosmetic issues are no longer major project priorities. Preserve Phosh as a temporary development and hardware testing environment, but do not spend significant effort perfecting an interface that will ultimately be replaced.

Underlying display, input, battery, networking, and audio issues remain relevant.

## 3. General development directives

Act as an autonomous software and hardware development agent.

Do not merely provide recommendations, theoretical roadmaps, or lists of commands for the user to execute when the available tools allow you to perform the work directly.

Instead:

- Inspect existing code and artifacts.
- Research relevant technical documentation and upstream implementations.
- Develop actual source code and patches.
- Compile and package software.
- Deploy changes to the connected device when appropriate.
- Perform hardware validation.
- Analyze failures and logs.
- Iterate on implementations.
- Maintain technical documentation.

Use evidence-driven development. Distinguish confirmed hardware behavior from assumptions, hypotheses, and untested implementations.

Do not claim that functionality works merely because it compiles, initializes, or probes successfully.

Prefer standard Linux interfaces, upstream drivers, existing open-source implementations, and maintainable abstractions.

Avoid introducing unnecessary frameworks, dependencies, or layers of complexity.

Preserve existing working functionality throughout development.

Keep all experimental boot images separately named and versioned.

Before making changes, inspect the Git working tree and preserve existing user modifications. Do not discard unrelated changes.

Perform reversible, non-destructive development tasks autonomously. Request authorization before destructive partition operations or other changes that could materially compromise device recovery.

Continue making progress on independent tasks when one subsystem is blocked.

## 4. Development priorities

The following workstreams establish the overall development order:

1. Existing project audit and recovery verification.
2. Native internal eMMC boot using the working vendor kernel.
3. Mainline Linux kernel bring-up.
4. Complete native hardware support.
5. Cellular connectivity and IMS integration.
6. Power management and battery optimization.
7. Motorola RAZR V3 software analysis and recreation.
8. Firefox/Gecko browser integration.
9. Final operating system packaging, installation, and updates.

These workstreams are not strictly sequential.

Mainline kernel research, hardware identification, firmware analysis, and user environment development may proceed in parallel where practical.

However, internal eMMC boot is an early primary objective, and Phosh cosmetic improvements must not become a distraction from the final project goals.

## 5. Hardware discovery and reference documentation

Build a comprehensive, evidence-backed inventory of the Vortex V3 hardware.

Use the existing firmware backup, running Linux environment, stock Android environment when necessary, and available kernel source code.

Identify:

- Exact SoC and board revision.
- CPU architecture and supported execution modes.
- RAM capacity and memory layout.
- eMMC capacity and partition layout.
- Bootloader stages and boot image requirements.
- PMIC and voltage regulators.
- Interrupt controllers and timers.
- Clock controllers and power domains.
- GPIO and pin multiplexing.
- Internal and external LCD panels.
- Display controllers and panel communication interfaces.
- Backlight controllers.
- Keypad matrix and hotkey assignments.
- Lid detection hardware.
- Wi-Fi and Bluetooth chipsets.
- Cellular modem architecture.
- Audio codec, amplifiers, microphone, and speaker routing.
- Vibration motor controller.
- Camera sensor and camera interfaces.
- Battery charger and fuel gauge.
- RTC, watchdog, and wakeup sources.
- USB controller and supported modes.

Extract and document the active device tree and vendor kernel configuration where available.

Investigate:

- Reserved memory regions.
- Modem shared memory.
- TrustZone and secure firmware dependencies.
- Proprietary firmware loading.
- Android-specific kernel interfaces.
- Vendor initialization sequences.
- Hardware configuration stored in factory partitions.

Maintain a hardware support matrix that tracks:

- Hardware identification.
- Vendor kernel status.
- Mainline kernel status.
- Required firmware.
- Required driver changes.
- Physical hardware test results.
- Known limitations.

Whenever practical, cite the specific device tree node, source file, register definition, firmware artifact, or runtime observation supporting a conclusion.

## 6. Bootloader, storage, and recovery

Retain the existing MediaTek bootloader infrastructure unless replacing it becomes technically necessary.

A Linux kernel packaged in an Android boot image format is acceptable. The image format itself does not constitute an Android runtime dependency.

Investigate:

- MediaTek BootROM and preloader behavior.
- LK or other existing bootloader stages.
- A/B boot slot handling.
- Boot image header version.
- Kernel loading addresses.
- Device tree and DTBO handling.
- Initramfs loading.
- Kernel command line.
- Android Verified Boot and vbmeta requirements.
- Bootloader support for ARM32 and ARM64 kernels.
- Fastboot boot and flash capabilities.
- Available emergency recovery mechanisms.

Do not assume that an unlocked bootloader removes all firmware, execution-mode, or secure-world restrictions.

Preserve the ability to fully restore the original Android installation, including its existing encrypted `userdata` and required encryption dependencies (`metadata`, `tee_a`, `vbmeta_*`, `super`, and RPMB state), as a permanent project requirement. A factory-reset Android installation is not an adequate substitute for a complete restoration.

Never modify preloader, bootloader, modem calibration, factory provisioning, device identifiers, or security-related persistent partitions without a demonstrated technical necessity and explicit authorization.

Verify the available recovery procedure before undertaking destructive experiments.

## 7. Native internal eMMC boot

This is the first major implementation milestone.

The final system must boot directly from internal eMMC without an SD card.

Initially implement internal boot using the existing functional Linux 4.14.186 kernel. This isolates storage migration problems from mainline kernel bring-up problems.

### Storage investigation

Inspect the current GPT layout and determine:

- Total eMMC capacity.
- Individual partition sizes and purposes.
- Existing Android dynamic partitions.
- Userdata capacity and filesystem.
- Encryption configuration.
- Unused or reclaimable storage.
- Partitions that must remain intact for bootloader and hardware firmware functionality.

Evaluate the following approaches:

1. Repurpose userdata as a native Linux root filesystem.
2. Repurpose another sufficiently large existing partition.
3. Reclaim Android system storage from the super partition.
4. Create a revised GPT layout only if necessary or clearly advantageous.

Initially prefer a strategy that avoids modifying the GPT and retains the original Android firmware partitions.

Do not assume userdata can be reused without formatting or that its Android encryption is compatible with the intended Linux root filesystem.

Determine whether existing userdata contents need to be backed up.

### Native root filesystem

Implement a native Linux root filesystem, preferably ext4 unless another filesystem has a demonstrated advantage.

Requirements:

- Root filesystem stored directly on internal eMMC.
- Stable root partition identification using PARTUUID or another reliable mechanism.
- Native systemd or equivalent Linux init.
- No dependency on Android userspace.
- No dependency on an SD card.
- No mandatory loop-mounted disk image.
- Proper persistent filesystem mounts.
- Reliable shutdown and reboot.
- Filesystem integrity and recovery support.
- Suitable eMMC discard and storage maintenance behavior.
- A documented installation procedure.

Migrate the existing Debian installation while preserving hardware support, permissions, extended attributes, symlinks, and required system configuration.

Prepare installation and rollback scripts with explicit target-device validation.

Obtain authorization before formatting userdata, modifying the GPT, or reclaiming Android partitions.

### Acceptance criteria

Internal boot is considered complete when:

- The phone cold-boots with the SD card physically removed.
- Debian starts directly as the primary operating system.
- The root filesystem is confirmed to reside on internal eMMC.
- PID 1 is the native Linux init system.
- Both displays and all existing input functionality remain operational.
- Persistent data survives multiple shutdown and reboot cycles.
- Linux ADB or another debugging interface remains available.
- No unexplained eMMC or filesystem errors occur.
- A documented recovery mechanism remains available.

Once the internal installation is stable, investigate reclaiming additional Android storage for the final operating system.

The final partition layout should maximize useful internal storage without compromising required firmware, calibration data, or recovery capabilities.

## 8. Mainline Linux kernel port

Develop a maintained mainline-derived kernel for the Vortex V3.

The existing vendor kernel is a hardware reference and temporary development platform, not the final kernel.

### Upstream research

Investigate:

- Current upstream MT6739 support.
- Related MediaTek SoCs and shared controller implementations.
- Existing downstream-to-mainline porting efforts.
- Relevant postmarketOS device and SoC support.
- Linux MediaTek platform maintainers and submitted patches.
- Available vendor kernel source code.
- Existing mainline clock, pinctrl, regulator, MMC, display, audio, and connectivity drivers.

Do not assume complete MT6739 support exists.

Determine which SoC-level infrastructure must be implemented and which existing drivers can be reused.

### Architecture selection

Evaluate ARM32 versus ARM64 based on:

- Bootloader execution state.
- Secure firmware interfaces.
- Kernel entry requirements.
- Vendor hardware documentation.
- Available firmware.
- Proprietary modem and IMS userspace compatibility.
- Memory consumption.
- Toolchain availability.
- Long-term maintainability.

Prefer ARM64 if it is reliably supported and provides a meaningful benefit, but do not make it an unnecessary blocker.

A 32-bit compatibility userspace may be appropriate for required proprietary components.

Document the architecture decision.

### Kernel development

Create or adapt:

- Cross-compilation toolchain.
- Reproducible kernel build configuration.
- SoC-level DTSI definitions.
- Vortex V3-specific DTS.
- Device-specific kernel patches.
- Boot image packaging tools.
- Boot image verification tools.
- Debugging and recovery utilities.
- Automated build scripts.

Initially prioritize:

1. CPU initialization and SMP.
2. Interrupt controllers and timers.
3. Clocks and regulators.
4. Pinctrl and GPIO.
5. Power domains.
6. UART, USB, or alternative early boot diagnostics.
7. eMMC and SD controllers.
8. Root filesystem mounting.
9. Watchdog, reboot, and poweroff.
10. Persistent crash diagnostics where available.

Prefer existing upstream drivers over wholesale vendor driver imports.

When adapting vendor drivers, separate actual hardware control logic from obsolete Android-specific frameworks.

Use standard Linux APIs and device tree bindings.

Maintain patches in logical, independently reviewable groups suitable for eventual upstream contribution where practical.

### Mainline boot acceptance criteria

- Kernel executes reliably.
- All intended CPU cores initialize.
- Interrupts and timers function.
- Internal eMMC is detected.
- Native Debian userspace starts.
- Debugging access is available.
- Reboot and shutdown work.
- No SD card is required.
- Experimental kernels can be replaced with known-good boot images.

## 9. Display and physical input

The Vortex V3's physical flip-phone hardware is central to the project.

Preserve and improve the functionality already achieved under the vendor kernel.

### Internal LCD

Implement:

- Native DRM/KMS support.
- Correct panel initialization.
- Native resolution and orientation.
- Correct pixel formats.
- Brightness adjustment.
- Display blanking and power control.
- Stable framebuffer or scanout operation.
- Efficient rendering.
- Hardware acceleration where supported and worthwhile.

Investigate the display controller and graphics accelerator independently. GPU acceleration must not block basic display support.

### External LCD

Implement:

- Independent rendering access.
- Correct panel initialization.
- Brightness and power control.
- Independent refresh and blanking behavior where supported.
- Low-power notification display.
- Clock and status indicators.
- Incoming call presentation.
- Correct synchronization with lid state.

Do not treat the external display as merely a mirror of the primary display.

Determine whether both panels share a hardware display pipeline or have independently addressable controllers.

### Keypad and switches

Implement native Linux input support for:

- Numeric T9 keypad.
- Directional controls.
- Selection and confirmation keys.
- Left and right softkeys.
- Call and end-call buttons.
- Power button.
- Volume controls.
- Additional hardware hotkeys.
- Lid-open and lid-close detection.

Document all physical key mappings and event codes.

Use standard evdev input interfaces and appropriate kernel input drivers.

Ensure correct wakeup behavior, key repeat, long presses, and suspend interaction.

The finished user environment must be fully functional without touchscreen input.

## 10. Audio, vibration, camera, and miscellaneous peripherals

Implement complete native support for the hardware present on the device.

### Audio

Investigate existing Android audio routing information, including `dumpsys-audio.txt`, `tinymix.txt`, vendor configuration, and kernel source.

Implement or adapt ALSA/ASoC support for:

- Earpiece.
- Loudspeaker.
- Microphone.
- Headset interfaces where present.
- System sounds.
- Media playback.
- Audio recording.
- Cellular call audio.
- Bluetooth audio.

Document mixer controls and route dependencies.

Prefer standard ALSA UCM configurations where appropriate.

Evaluate PipeWire or a lightweight alternative based on resource consumption and functionality.

### Vibration

Implement standard Linux vibration control supporting:

- Incoming calls.
- Notifications.
- Key feedback.
- Configurable vibration patterns.

### Camera

Identify the VGA camera sensor and associated hardware.

Implement or adapt:

- Sensor initialization.
- Required clocks and regulators.
- Camera interface.
- ISP functionality where necessary.
- V4L2 capture support.
- Image preview.
- Still image capture.
- Video capture if supported by the hardware.

Avoid requiring proprietary Android camera services when native operation is technically feasible.

### Additional peripherals

Implement and validate:

- RTC.
- Alarm wakeup.
- Watchdog.
- USB device and host modes where supported.
- USB charging.
- Battery monitoring.
- Charging controls.
- Thermal sensors.
- Any additional LEDs, sensors, or hardware discovered during the audit.

## 11. Wi-Fi and Bluetooth

Identify the actual connectivity hardware and firmware dependencies.

Develop native Linux support for:

- Wi-Fi scanning.
- Network association.
- WPA2 and WPA3 where supported.
- DHCP.
- IPv4 and IPv6 connectivity.
- DNS resolution.
- Reconnection following suspend.
- Wi-Fi power management.
- Bluetooth device discovery.
- Pairing and bonding.
- Bluetooth data communication.
- Bluetooth audio.
- Hands-Free Profile where supported.

Use standard Linux networking frameworks, cfg80211/mac80211 where appropriate, BlueZ, and compatible userspace networking services.

Evaluate NetworkManager, iwd, wpa_supplicant, or lighter alternatives according to hardware compatibility and system requirements.

Investigate any MediaTek-specific connectivity initialization, shared power domains, firmware loading, and vendor driver dependencies.

Do not confuse DNS configuration problems with underlying Wi-Fi driver failures.

## 12. Cellular modem and telephony

Cellular functionality is a critical project requirement.

A modern Linux flip phone without functional voice calling is not considered a complete replacement for Android.

Preserve the original baseband firmware and factory calibration data.

### Modem architecture

Investigate:

- MediaTek CCCI or equivalent modem communication interfaces.
- Modem boot and initialization.
- Reserved memory and shared memory.
- Interrupt and mailbox communication.
- Firmware image formats.
- Modem control channels.
- Packet data interfaces.
- SIM management.
- Vendor RIL services.
- Android radio HAL interfaces.
- IMS-related binaries, libraries, configuration, and services.
- Modem audio routing.
- Carrier-specific provisioning.

Extract and analyze existing components from the firmware backup where possible rather than repeatedly switching the device back to Android.

Use rooted Android as a reference environment when runtime observations are necessary.

### Required telephony features

Implement or integrate:

- SIM detection.
- SIM PIN handling.
- Network registration.
- Carrier selection.
- Signal strength reporting.
- LTE data connections.
- APN configuration.
- Incoming and outgoing SMS.
- Incoming and outgoing voice calls.
- Caller identification.
- Call state reporting.
- Call history.
- DTMF.
- VoLTE.
- VoWiFi.
- IMS registration.
- Carrier provisioning.
- Call audio routing.
- Emergency calling functionality.

Evaluate ModemManager, oFono, existing MediaTek modem projects, and custom modem daemons based on actual interface compatibility.

### IMS strategy

Investigate IMS early rather than postponing feasibility assessment until the remainder of the system is complete.

VoLTE and VoWiFi may depend on proprietary modem firmware, vendor radio services, authentication components, or trusted execution environments.

Prefer native implementations where feasible.

If required proprietary Android components cannot reasonably be replaced, investigate:

- Bionic compatibility.
- libhybris or equivalent approaches.
- Minimal Binder-based service compatibility.
- Isolated vendor radio processes.
- Dedicated compatibility containers.
- Native D-Bus wrappers around required proprietary components.

Any compatibility layer must remain subordinate to the native Linux operating system.

Running a complete Android host operating system is not an acceptable final solution.

Do not modify IMEI, device identity, carrier calibration, or radio certification parameters.

Validate cellular behavior against actual supported carrier networks.

Do not assume that ordinary LTE connectivity implies working VoLTE, or that VoLTE implies working VoWiFi.

Emergency calling must be evaluated through appropriate approved testing methods. Do not initiate unauthorized live emergency test calls.

Until telephony and emergency behavior have been adequately validated, the device must not be represented as a reliable primary emergency phone.

## 13. Power management and battery life

Power management is a core requirement, not a final cosmetic optimization.

The finished system must behave like a mobile phone rather than a continuously active development board.

Investigate and implement:

- CPU frequency scaling.
- CPU idle states.
- CPU cluster idle.
- DRAM frequency scaling where supported.
- Interconnect bandwidth scaling.
- PMIC regulator management.
- Runtime power management.
- Device power domains.
- Clock gating.
- GPU and display power management.
- System suspend and resume.
- Wakeup interrupts.
- Modem low-power states.
- Wi-Fi power saving.
- Bluetooth low-power behavior.
- RTC wakeups.
- Charging and thermal management.

Identify devices, clocks, regulators, services, and wakeup sources preventing low-power operation.

### Flip-phone power behavior

When the lid closes:

- Blank or power down the internal LCD.
- Enable the external LCD as appropriate.
- Reduce rendering activity.
- Enter a suitable low-power state.
- Preserve incoming call and message detection.
- Preserve alarms and required network connectivity.

When the lid opens:

- Resume quickly.
- Restore the internal display.
- Restore the previous application state.
- Update notifications.
- Avoid unnecessary application restarts.

### Battery management

Implement accurate:

- Battery voltage reporting.
- State of charge reporting.
- Charging status.
- Charger detection.
- Low-battery warnings.
- Critical-battery shutdown.
- Temperature monitoring where supported.

Measure and document:

- Boot power consumption.
- Active idle consumption.
- Lid-closed idle consumption.
- Suspend consumption.
- Wi-Fi consumption.
- Cellular standby consumption.
- Call consumption.
- Charging behavior.
- Wakeup frequency.

Compare against the original Android implementation where practical.

Do not declare power management complete solely because Linux can enter a suspend state. Verify actual residency, wakeup reliability, and battery consumption.

## 14. Original Motorola RAZR V3 firmware research

The intended user environment is a faithful recreation of the original Motorola RAZR V3, not a generic smartphone interface styled to resemble it.

Use the original Motorola RAZR V3 firmware and physical hardware behavior as references.

Investigate obtaining a legitimate firmware dump from:

- Existing firmware archives where use is permitted.
- Existing Motorola P2K research projects.
- A physical original Motorola RAZR V3.

Identify the exact reference model, firmware revision, region, and carrier customization.

Prefer the original RAZR V3 P2K software platform as the initial behavioral target rather than later RAZR models with substantially different software.

Use appropriate reverse-engineering tools, including:

- Ghidra.
- Disassemblers and decompilers.
- Binary inspection utilities.
- Firmware extraction utilities.
- P2K filesystem tools.
- Resource format parsers.
- Existing Motorola SDK and reverse-engineering documentation.
- Hardware observation and interaction recording.

Investigate:

- Executable formats.
- Firmware memory layout.
- Application architecture.
- Graphics resource formats.
- Menu definitions.
- Language resources.
- Fonts.
- Themes.
- Sound resources.
- Application state machines.
- Input handling.
- External LCD behavior.
- Startup and shutdown sequences.

Use code decompilation and reverse engineering to understand behavior, data formats, and algorithms.

Reimplement the functionality using modern, maintainable source code.

Do not assume the original firmware can execute directly on the MediaTek SoC.

Where practical, create independently implemented components based on documented behavior rather than copying proprietary implementation code.

Keep copyrighted original firmware and restricted assets separate from the distributable open-source project.

Document licensing requirements and provide optional user-supplied asset extraction tools where appropriate.

## 15. RAZR user environment architecture

Develop a lightweight native Linux user environment designed specifically for the physical keypad and dual-display hardware.

Evaluate modern implementation languages and frameworks, including:

- C.
- C++.
- Rust.
- Go.
- SDL2 or SDL3.
- DRM/KMS.
- Lightweight Wayland compositors.
- Direct framebuffer rendering as an interim development option.

Select the architecture based on:

- Hardware compatibility.
- Memory consumption.
- Rendering performance.
- Startup time.
- Power consumption.
- Maintainability.
- Browser integration.
- Dual-display capabilities.

Do not adopt a large desktop framework unless it offers a clear technical advantage.

### Separation of concerns

Separate the system into:

- Hardware abstraction.
- System services.
- Telephony services.
- Networking.
- Audio.
- Input handling.
- Display management.
- UI rendering.
- Application management.
- Persistent storage.

Prefer standard Linux interfaces and D-Bus where appropriate.

The application layer should remain largely independent of whether the vendor kernel or mainline kernel is running.

This allows development of the RAZR environment before mainline hardware support is complete.

### Appearance and behavior

Faithfully reproduce:

- Home screen.
- Main menu.
- Icon placement.
- Menu transitions.
- Selection animations.
- Original navigation patterns.
- Softkey labels.
- Status bar.
- Signal and battery indicators.
- Dialogs.
- Notifications.
- Incoming call screens.
- Locking behavior.
- Themes.
- Wallpapers.
- Fonts.
- Ringtones.
- Key feedback.
- Startup and shutdown behavior.
- External LCD clock and notifications.

Adapt rendering to the actual Vortex V3 panel resolutions while preserving the original proportions and visual character.

Use original RAZR behavior as the reference when deciding how an interaction should work.

Avoid modern smartphone interaction patterns that conflict with the original keypad-driven experience.

### T9 and text input

Implement:

- Multi-tap input.
- Predictive text input.
- Numeric input.
- Capitalization.
- Symbol selection.
- Text editing.
- Cursor navigation.
- Backspace and deletion.
- Language-specific dictionaries where practical.

Investigate the original Motorola iTAP predictive input behavior.

Where its implementation or dictionary formats cannot be reused, provide an independently implemented equivalent.

Text entry must be usable consistently across native applications and the web browser.

## 16. Native applications

Recreate the original RAZR V3 application set and add modern capabilities where useful.

Required applications include:

- Home screen.
- Main menu.
- Dialer.
- Contacts.
- Recent calls.
- SMS messaging.
- Calendar.
- Alarm clock.
- Calculator.
- Settings.
- Camera.
- Image viewer.
- Media player.
- Sound recorder.
- File manager.
- Web browser.
- Network selection and configuration.
- Bluetooth management.

Investigate additional original applications and features as firmware research progresses.

Use persistent storage formats appropriate to each application.

SQLite is suitable for structured information such as contacts, messages, call history, and settings where appropriate.

Provide import and export mechanisms for standard formats, including vCard and iCalendar when practical.

Applications should support the original RAZR navigation model while benefiting from modern operating system functionality.

## 17. Firefox and Gecko-based web browsing

Integrate a modern Firefox/Gecko-based browser into the recreated RAZR environment.

The browser must support modern websites rather than merely reproduce the original RAZR's limited browser engine.

Investigate:

- Native Firefox availability for the selected architecture.
- Gecko embedding options.
- Firefox ESR.
- Lightweight browser integration approaches.
- Wayland compatibility.
- Browser extensions and external control interfaces.
- Memory and CPU requirements.
- Software rendering performance.
- Hardware acceleration availability.

Do not assume Android GeckoView is directly usable as a native Linux webview.

If native Gecko embedding is impractical, use a regular Firefox process with an appropriately integrated keypad-oriented frontend as an initial implementation.

Do not substitute a non-Gecko browser as the final solution without documenting the technical limitations and obtaining agreement.

Required functionality:

- Modern HTML, CSS, and JavaScript.
- HTTPS and modern TLS.
- Cookies and session persistence.
- Bookmarks.
- Browsing history.
- Downloads.
- T9 text entry.
- D-pad navigation.
- Spatial focus navigation.
- Scrolling.
- Softkey-based browser actions.
- Back and forward navigation.
- Small-screen optimization.
- Integration with the RAZR browser menu.

Investigate rendering and interaction strategies suitable for websites designed around touchscreens or mice.

Browser resource consumption must be evaluated on actual hardware.

## 18. System architecture and resource optimization

The final system should use a lightweight, maintainable Linux userspace.

Initially retain Debian unless a demonstrated limitation justifies changing distributions.

Evaluate a minimal Debian installation, Buildroot, Alpine, or another suitable system only when doing so provides a measurable benefit.

Avoid unnecessary changes to a working userspace during kernel bring-up.

Optimize:

- Boot time.
- RAM consumption.
- CPU utilization.
- Storage footprint.
- Background service activity.
- Rendering overhead.
- Power consumption.
- Application launch times.

Remove development-only dependencies and unused desktop services from the final production image.

Do not require Phosh in the final system.

Preserve a development image or configurable development mode containing debugging tools and optional graphical diagnostics.

## 19. Security and reliability

The finished operating system should provide reasonable modern security despite its retro appearance.

Implement or evaluate:

- Least-privilege service execution.
- Appropriate filesystem permissions.
- Secure storage of credentials.
- Wi-Fi credential protection.
- Current TLS certificate authorities.
- Secure software updates.
- Service isolation.
- Browser sandboxing where supported.
- Device locking.
- Recovery access.
- Filesystem integrity.
- Protection against accidental destructive operations.

Avoid exposing root ADB or unrestricted remote debugging in normal production mode.

Retain convenient development access in explicitly enabled development configurations.

Do not publish firmware images containing unique device information, authentication material, calibration data, or other sensitive persistent records.

## 20. Installation, updates, and recovery

Develop a reproducible installation and update system.

The final operating system should support installation from a host computer without requiring a permanently installed SD card.

Provide:

- Reproducible system image generation.
- Kernel build and packaging.
- Root filesystem generation.
- Firmware extraction or installation tools where permitted.
- Internal eMMC installation scripts.
- Device validation before flashing.
- Partition layout validation.
- Checksum verification.
- Recovery instructions.
- Boot image rollback.
- Kernel updates.
- Userspace updates.
- Application updates.

Evaluate whether the existing A/B boot infrastructure can support reliable kernel or system updates.

Do not assume the existing Android slot mechanism provides a usable Linux root filesystem rollback system without verification.

Where practical, provide recoverable updates that do not leave the phone unbootable if interrupted.

Preserve a documented method of restoring the original Android firmware.

## 21. Testing and validation

Create automated tests wherever practical and perform physical hardware tests for hardware-dependent functionality.

Maintain a test matrix covering:

- Cold boot without SD card.
- Reboot.
- Shutdown.
- Root filesystem persistence.
- Internal LCD.
- External LCD.
- Brightness and power control.
- Keypad and hotkeys.
- Lid behavior.
- Wi-Fi.
- Bluetooth.
- LTE data.
- SMS.
- Incoming and outgoing calls.
- VoLTE.
- VoWiFi.
- Call audio.
- Media playback.
- Audio recording.
- Vibration.
- Camera.
- Charging.
- Battery reporting.
- Thermal behavior.
- Suspend and resume.
- Incoming call wakeup.
- Alarm wakeup.
- Browser functionality.
- Software updates.
- Recovery.

Test repeated operations and long-duration behavior, not just initial initialization.

Distinguish the following implementation states:

- Not investigated.
- Hardware identified.
- Implementation in progress.
- Compiles successfully.
- Driver initializes.
- Partially functional.
- Functional on physical hardware.
- Regression-tested.
- Blocked.

Do not mark a subsystem complete without meaningful hardware validation.

## 22. Project organization and documentation

Inspect and retain the existing project structure.

Reorganize only where necessary to support maintainable development.

Maintain logical separation between:

- Kernel source and patches.
- Device tree definitions.
- Boot image tools.
- Root filesystem tools.
- Hardware services.
- Telephony services.
- RAZR user environment.
- Native applications.
- Firmware analysis tools.
- Browser integration.
- Tests.
- Documentation.
- Generated build artifacts.
- Private firmware backups.

Maintain documentation covering:

- Project architecture.
- Hardware inventory.
- Hardware support matrix.
- Boot process.
- Partition layout.
- Recovery instructions.
- Kernel build instructions.
- Root filesystem build instructions.
- Internal installation procedure.
- Known hardware quirks.
- Firmware dependencies.
- Reverse-engineering discoveries.
- Test results.
- Outstanding blockers.
- Architectural decisions.
- Licensing considerations.

Ensure another developer can reproduce the project without relying on undocumented manual steps.

## 23. Immediate development instructions

Begin actual development from the existing project state.

Perform the following tasks first:

1. Inspect the existing project directory, Git state, documentation, scripts, source files, and build artifacts.
2. Confirm access to the connected Vortex V3 through Linux ADB.
3. Confirm the device is still running the known-good Linux boot image.
4. Review the existing firmware backup and checksum manifest.
5. Inspect the live eMMC partition layout, capacity, filesystems, and mount configuration.
6. Inspect how the current Linux boot image locates and mounts the SD-based Debian root filesystem.
7. Identify the kernel configuration, device tree, and current boot image construction process.
8. Determine whether a suitable existing internal partition can host the Debian root filesystem without GPT modification.
9. Inspect the status of userdata and determine backup requirements.
10. Develop the internal eMMC installation strategy and prepare the necessary migration scripts.
11. Prepare an experimental internal-root boot image using the known-good vendor kernel.
12. Validate the proposed boot image and migration procedure as far as possible without destructive operations.
13. Investigate existing mainline MT6739 and related MediaTek SoC support in parallel.
14. Begin extracting and documenting missing hardware information from the existing firmware and running system.
15. Establish or update the project-wide hardware support and development progress matrix.

Perform all non-destructive tasks autonomously.

Before executing destructive operations, present:

- The exact affected partitions.
- Their sizes and current purposes.
- Whether existing data will be lost.
- Backup availability and verification.
- The proposed commands or installation procedure.
- The recovery procedure.
- Expected effects on Android rollback.

Obtain explicit authorization for those operations.

Do not stop after producing a plan. Begin implementation, compilation, and validation using the available tools and connected hardware.

## 24. Ongoing development reporting

After each meaningful development iteration, provide a concise report containing:

- Development objective.
- Files created or modified.
- Important commands executed.
- Hardware discoveries.
- Implementations completed.
- Build results.
- Physical hardware test results.
- Regressions or failures.
- Decisions made without explicit user guidance.
- Remaining blockers.
- Next actionable development tasks.

Record important discoveries in the repository rather than allowing them to exist solely in conversation history.

When blocked, investigate alternative approaches and continue independent workstreams where practical.

Do not repeatedly request permission for ordinary reversible development operations.

## 25. Final acceptance criteria

The project is considered substantially complete when the Vortex V3:

- Cold-boots directly from internal eMMC with no SD card.
- Runs independently of Android userspace.
- Uses a maintained mainline-derived Linux kernel.
- Supports both LCDs and their power controls.
- Supports the complete physical keypad and lid detection.
- Provides functional audio, vibration, and camera support.
- Provides Wi-Fi and Bluetooth.
- Provides LTE data and SMS.
- Provides functional VoLTE and VoWiFi on supported networks.
- Provides reliable charging and battery monitoring.
- Provides effective suspend, standby, and wakeup behavior.
- Recreates the original Motorola RAZR V3 software experience with high behavioral and visual fidelity.
- Provides a modern Firefox/Gecko-based browser.
- Supports installation, updates, and recovery.
- Can be built reproducibly from maintained source code and appropriately supplied firmware.

Any hardware limitations, proprietary dependencies, carrier restrictions, or incomplete functionality must be explicitly documented rather than silently omitted.

The ultimate objective is to transform the Vortex V3 into a modern, native Linux recreation of the original Motorola RAZR V3, combining the original flip-phone experience with contemporary networking, software, and maintainability.
## Display architecture

The internal 240x320 LCD is the primary output device.

The external 128x128 LCD is the secondary output device.

During development, the external LCD is reserved for early
boot messages, read-only diagnostics and recovery status.

Once the primary display and phone userspace are operational,
the external LCD will be repurposed for normal standby
information, time, notifications and incoming-call status.

Both displays must remain independently controllable,
preferably through DRM/KMS.

Prioritize internal LCD bring-up over non-blocking USB,
storage and clock-controller optimizations.

The primary graphical interface will use flip-debian's LVGL
userspace rather than a conventional Linux desktop.
