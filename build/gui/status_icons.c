/* The status bar's pictures that change (owner's design, 2026-12-24 and 25), white and dark grey only:
 *   voice   what carries calls: a handset with an HD badge (VoLTE), or with Wi-Fi waves (VoWiFi): the dot and the two waves
 *           light up one by one with the quality of the Wi-Fi link its tunnel runs over. Neither: calls cannot be made over IMS now.
 *   signal  the cellular signal, four bars; "!" over the tallest one while mobile data is on but refused. The network's
 *           name, "R" while roaming, the "x" and the words for no service are text beside it (shell.c).
 *   wifi    LVGL's symbol, its dot and two arcs lit by the link's quality.
 * Drawn pixel by pixel, because at 14 rows a scaled picture blurs. Shapes are rows of hex opacity, '.' clear. */
#include "flipui.h"
#include <string.h>

enum { WHITE = STATUS_LIT_HEX, GREY = STATUS_UNLIT_HEX, ICON_H = STATUS_ICON_H, VOICE_W = 16, VOWIFI_W = 14, SIGNAL_W = 15, SIGNAL_CROSS_W = 18, WIFI_W = 15, WIFI_H = 12 };

static const char *const handset[] = {
	"............", "............", ".bd1........", "bff6........", "fff9........", "effa........", "bfa.........",
	"6f9.........", "1ff4........", ".7ff4..784..", "..aff88fffe.", "...afffffff.", "....6ffffff.", ".....16befb.", NULL };
static const char *const hd_badge[] = {
	"fffffffff", "f.f.f..ff", "f.f.f.f.f", "f...f.f.f", "f.f.f.f.f", "f.f.f..ff", "fffffffff", NULL };
/* by the quality that lights it: 1 the dot, 2 the inner wave, 3 the outer one */
static const char *const waves[] = {
	"..33333..", ".3.....3.", "3..222..3", "..2...2..", ".........", "...111...", "....1....", NULL };
/* LVGL's own Wi-Fi symbol at 12 px (lv_font_montserrat_12): the outer arc, the inner one from row 5, the dot from row 9 */
static const char *const wifi_symbol[] = {
	"...............", "....59bcb95....", "..8fffffffff8..", "3effa53235affe3", "dfa1.......1afd", "26..5befeb5..52",
	"..1cfffefffc1..", "..2ec4...4ce2..", "...1...1...1...", "......afa......", "......fff......", "......6d6......", NULL };

struct icon { lv_image_dsc_t image; uint32_t pixels[ICON_H * SIGNAL_CROSS_W]; int state; };
static struct icon voice, signal_bars, wifi;

static void put(struct icon *icon, int x, int y, uint32_t rgb, unsigned opacity)
{
	if (x >= 0 && y >= 0 && x < (int)icon->image.header.w && y < (int)icon->image.header.h)
		icon->pixels[y * icon->image.header.w + x] = opacity << 24 | rgb;
}
static unsigned opacity(char c) { return c == '.' ? 0 : 17u * (unsigned)(c <= '9' ? c - '0' : c - 'a' + 10); }
static void shape(struct icon *icon, const char *const rows[], int x, int y)
{
	for (; *rows; rows++, y++)
		for (int i = 0; (*rows)[i]; i++) if ((*rows)[i] != '.') put(icon, x + i, y, WHITE, opacity((*rows)[i]));
}
static void block(struct icon *icon, int x, int width, int top, int bottom, uint32_t rgb)
{
	for (int y = top; y <= bottom; y++) for (int i = 0; i < width; i++) put(icon, x + i, y, rgb, 255);
}
/* Whether the picture must be drawn again; then it is cleared. */
static bool begin(struct icon *icon, int width, int height, int state)
{
	if (icon->image.data && icon->state == state) return false;
	icon->state = state;
	memset(icon->pixels, 0, sizeof icon->pixels);
	icon->image = (lv_image_dsc_t){
		.header = { .magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_ARGB8888, .w = (uint32_t)width, .h = (uint32_t)height, .stride = (uint32_t)width * 4 },
		.data_size = (uint32_t)width * (uint32_t)height * 4, .data = (const uint8_t *)icon->pixels };
	return true;
}
static void show(lv_obj_t *object, struct icon *icon)
{
	lv_image_cache_drop(&icon->image);
	lv_image_set_src(object, &icon->image);
	lv_obj_invalidate(object);
}

void status_icon_voice(lv_obj_t *object, bool wifi, int quality)
{
	if (!begin(&voice, wifi ? VOWIFI_W : VOICE_W, ICON_H, wifi ? 1 + quality : 0)) return;
	shape(&voice, handset, 0, 0);
	if (wifi) {
		for (int y = 0; waves[y]; y++)
			for (int x = 0; waves[y][x]; x++)
				if (waves[y][x] != '.') put(&voice, 5 + x, y, waves[y][x] - '0' <= quality ? WHITE : GREY, 255);
	} else shape(&voice, hd_badge, 7, 0);
	show(object, &voice);
}

void status_icon_signal(lv_obj_t *object, int bars, bool connected, bool data_problem)
{
	if (!begin(&signal_bars, connected ? SIGNAL_W : SIGNAL_CROSS_W, ICON_H, bars << 2 | connected << 1 | data_problem)) return;
	for (int i = 0; i < 4; i++) block(&signal_bars, 4 * i, 3, 13 - 3 * (i + 1), 12, i < bars ? WHITE : GREY);
	if (data_problem) {                     /* the top of the tallest bar stays; under it, clear of both bars, the mark */
		for (int y = 3; y <= 12; y++) for (int x = 12; x < 15; x++) put(&signal_bars, x, y, 0, 0);
		block(&signal_bars, 13, 2, 4, 9, WHITE);
		block(&signal_bars, 13, 2, 11, 12, WHITE);
	}
	show(object, &signal_bars);
}

void status_icon_wifi(lv_obj_t *object, int quality)
{
	if (!begin(&wifi, WIFI_W, WIFI_H, quality)) return;
	for (int y = 0; wifi_symbol[y]; y++)
		for (int x = 0; wifi_symbol[y][x]; x++) {
			int part = y >= 9 ? 1 : y > 5 || (y == 5 && x > 2 && x < 12) ? 2 : 3;
			put(&wifi, x, y, part <= quality ? WHITE : GREY, opacity(wifi_symbol[y][x]));
		}
	show(object, &wifi);
}
