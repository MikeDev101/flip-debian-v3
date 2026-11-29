# Reverse-engineering notes (stock kernel)

`stock/stock-vmlinux.elf` = stock boot kernel with kallsyms recovered by
vmlinux-to-elf (`.venv/bin/vmlinux-to-elf stock/unpack/boot/kernel ...`).

## SN7326 keypad (CONFIG_KEYBOARD_SN7326, withheld)
- symbols: sn7326_probe c09c5eec, sn7326_interrupt c09c6784, kpd_scan_worker c09c65cc,
  sn7325_key_scan c09c68e4, sn7326_read_reg c09c6578, sn7326_write_reg c09c6528
- scan: write reg 6 = 0xff, write reg 3 (enable), read reg 0 -> key code in
  bits 0-5 (0x3f = none), write reg 3 = 0 at the end; debounced with jiffies.
- DT: `sn7326,keymap-value` entries = (row << 16) | (col << 12) | linux keycode,
  irq gpio 6 (falling), reset gpio 0x16.

## Main LCD (CONFIG_LCD_SPI_SURPPORT + LCM gc9307p_qvga_spi_cmd, withheld)
- lcm_spi_panel_probe c08c7630, lcm_spi_display_init c1249864 (init section)
- 240x320, registered with mtkfb as DSI/SYNC_PULSE_VDO, 1 lane; LK initialises it.

## Outer LCD (CONFIG_FB_TFT_ST7735S, withheld)
- init_lcd_st7735s c0ad6634 ("[fbtft] The source of sub lcd is GC9104P")
- spi@11010000 cs0, 10 MHz, dc gpio 13, reset gpio 122, id gpios 106/107.

## Charger (CONFIG_CHARGER_BQ24158_V1, withheld)
- full bq24158_* driver at c0a308e0..; i2c-1 0x6a.

## Telephony / VoLTE (vendor userspace)
- Modem bring-up: ccci_mdinit / ccci_fsd / ccci_rpcd (libnvram, libccci_util, libsysenv,
  libhardware_legacy; wake locks go through libpropshim). No binder needed.
- IMS: volte_imsm_93, volte_stack, volte_ua, volte_imcb depend only on libc/libcutils/liblog
  + libvolte_core_shr/libvolte_xdmc_shr/libipsec_ims_shr/libverno (vendor): no binder or HIDL.
  "93" = MediaTek Gen93 modem (IMS largely in modem firmware). They run under Debian with the stock RIL
  (mtkfusionrild and libmtk-ril, its HIDL entry replaced by our bridge): [telephony](telephony/debian-stock-ril.md).
- mtkfusionrild sockets: rild-oem, volte_imsvt1, rild-atci, sap_uim_socket1.

## Call audio (speech path)
- HAL: vendor/lib/hw/audio.primary.mt6739.so (ARM/A32, C++ symbols exported).
  SpeechDriverNormal (Gen93) talks to the modem over /dev/ccci_aud
  (SpeechMessengerNormal: 16-byte CCCI header + payload, sync 0x1234, <= 3456 bytes).
  SpeechDriverNormal::SpeechOn @0xbafd4, SpeechOff @0xbb198, sendSpeechMessageToModem
  @0xb48f8, sendMailbox @0xb4700, sendPayload @0xb4754, configSpeechInfo @0xb40c0.
- Kernel side: sound/soc/mediatek/common_int/mtk-soc-pcm-voice-md1.c: opening the
  "voice md1" PCM wires codec <-> modem PCM; routing via the usual mixer controls
  (receiver: Voice_Amp_Switch, mic: Audio_ADC/Preamp).
- The stock HAL drives all of this itself; this port runs it and enters calls the stock way:
  [stock-audio-debian](telephony/stock-audio-debian.md).
