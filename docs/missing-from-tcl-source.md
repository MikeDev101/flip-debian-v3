# Kernel options in the stock config whose source TCL did not release

`make olddefconfig` with the running kernel's `/proc/config.gz` against the
OT_T408DL_20250716 tarball drops exactly these (no Kconfig/source present):

| option | what it is on the phone |
|---|---|
| CONFIG_KEYBOARD_SN7326 | main keypad (Si-En SN7326 I2C keyscan @0x58) |
| CONFIG_LCD_SPI_SURPPORT | main LCD gc9307p_qvga_spi (SPI panel via mtkfb/DBI) |
| CONFIG_FB_TFT_ST7735S | outer 128x128 LCD (fbtft, GC9104P/ST7735S) |
| CONFIG_CHARGER_BQ24158_V1 | TI bq24158 charger (i2c-1 0x6a) |
| CONFIG_TCT_CHARGER | TCL charger policy |
| CONFIG_AW8737_PA_SUPPORT | AW8737 speaker amplifier (GPIO) |
| CONFIG_LEDS_AW2027 | AW2027 LED driver (i2c-3 0x64) |
| CONFIG_MTK_ICP201XX, CONFIG_MTK_LPS22HH, CONFIG_MTK_SPL07 | pressure sensors |
| CONFIG_EXFAT_FS (+ options) | exFAT |
| CONFIG_F2FS_TCT_RESERVED | TCL f2fs change |
| CONFIG_TCT_BSP_FEATURE, CONFIG_TCT_DEVICEINFO | TCL misc |
| CONFIG_ELFCORE | (dropped by dependency) |

Also referenced by the stock config but absent:
- LCM panel drivers `CONFIG_CUSTOM_KERNEL_LCM="st7789v_qvga_spi_demo_helitai_VQ288 gc9307p_qvga_spi_cmd gc9307p_2nd_qvga_spi_cmd"`
- camera sensors `CONFIG_CUSTOM_KERNEL_IMGSENSOR="gc02m1_mipi_raw ov02b10_mipi_raw gc08a3_mipi_raw gc5025a_mipi_raw gc5035_mipi_raw"`

## Module ABI check

Built the tarball with `config-stock` (clang 21, `kernel-patches/`), then compared
`Module.symvers` with the `__versions` CRCs inside the stock vendor modules
(which the running stock kernel accepts): **460 match, 0 differ**; the other 30
are exported by wmt_drv.ko itself. => out-of-tree modules built from this tree
with config-stock load into the stock kernel (CONFIG_MODVERSIONS, no signing).
`tools/modcrc.py compare kbuild/Module.symvers <stock .ko...>` repeats the check.
