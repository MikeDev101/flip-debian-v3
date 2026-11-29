/* SIM Toolkit, headless stage: every proactive command from the SIM gets a
 * standards-conformant answer so the card never waits on us, the SIM menu is published
 * for a later "SIM services" screen, and nothing is shown or dialled without a UI.
 *   URC 1013 proactive command (hex)  -> policy -> request 70 terminal response
 *   URC 1014 event notify: the modem already handled it; nothing to answer
 *   URC 1015 call set-up confirmation -> request 71 decline (no screen to ask the user)
 *   AT+FLIPSTK=1 -> request 103 "STK service is running" (the RIL then delivers cached commands)
 * Library: tools/telephony/stk (cat.c). Single translation unit build. */
#include "../../tools/telephony/stk/cat.h"
#include "../../tools/telephony/stk/cat.c"
#include "../../tools/platform/atomic-file/flip_write_file.h"   /* the one durable file writer */

static void stk_send(int code, const char *hex, int value)
{
    struct request *r = calloc(1, sizeof *r);
    if (!r) return;
    r->serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    r->kind = STK_REPLY; r->fd = -1;
    if (hex) {
        snprintf(r->command, sizeof r->command, "%s", hex);
        /* Stock dispatchString: the payload is the C string, the length is sizeof(char *). */
        ril->request(code, r->command, sizeof(char *), r, 0);
    } else {
        r->integers[0] = value;
        ril->request(code, r->integers, sizeof(int), r, 0);
    }
}

/* The SIM's menu for a later "SIM services" screen: one record per line, "<id>\t<text>", the title as id 0;
 * text from the SIM has its control characters removed. Written with the shared durable writer. A menu that
 * could not be stored is reported: the card's command was still accepted, only our copy is missing. */
static void stk_menu(const cat_cmd *command)
{
    static char content[(CAT_ITEMS_MAX + 1) * (CAT_TEXT_MAX + 8)];       /* RIL URC thread only */
    const char *path = getenv("FLIP_STK_MENU");
    if (!path) path = "/run/flip/stk-menu";
    if (!command) { if (unlink(path) && errno != ENOENT) event("ERROR SIM menu not removed"); return; }
    size_t used = 0;
    for (int i = -1; i < command->n_items; i++) {
        const char *text = i < 0 ? command->alpha : command->items[i].text;
        int n = snprintf(content + used, sizeof content - used, "%d\t", i < 0 ? 0 : command->items[i].id);
        if (n < 0 || (size_t)n >= sizeof content - used) { event("ERROR SIM menu not stored"); return; }
        used += (size_t)n;
        for (size_t k = 0; text[k] && k < CAT_TEXT_MAX - 1 && used < sizeof content - 2; k++)
            content[used++] = (unsigned char)text[k] < 0x20 ? ' ' : text[k];
        content[used++] = '\n';
    }
    enum flip_write_result stored=flip_write_file(path,content,used,0600);
    if(stored==FLIP_WRITE_FAILED)event("ERROR SIM menu not stored");
    else if(stored==FLIP_WRITE_UNCONFIRMED)event("ERROR SIM menu sync unconfirmed");
}

static void stk_proactive(const void *data, size_t size)
{
    static cat_cmd command;                     /* RIL URC thread only */
    static char text[1024], reply[1300];
    if (!data || !size || size >= sizeof text) { event("ERROR malformed SIM toolkit command"); return; }
    memcpy(text, data, size); text[size] = 0;
    int parsed = cat_parse(text, &command), length;
    if (parsed) {
        if (!command.type) { event("ERROR malformed SIM toolkit command"); return; }
        length = cat_terminal_response(&command, CAT_DATA_NOT_UNDERSTOOD, reply, sizeof reply);
    } else switch (cat_policy(&command)) {
    case CAT_ACT_STORE_MENU: stk_menu(&command); length = cat_terminal_response(&command, CAT_OK, reply, sizeof reply); break;
    case CAT_ACT_REMOVE_MENU: stk_menu(NULL); length = cat_terminal_response(&command, CAT_OK, reply, sizeof reply); break;
    case CAT_ACT_ACK:
        /* "Performed" must be true. Without a screen an idle text was not shown, and without a tone path a
         * tone was not played: say "terminal currently unable" so the card does not believe otherwise.
         * Removing the idle text (empty) and the notifications need nothing from us and are acknowledged. */
        if (command.type == CAT_PLAY_TONE) length = cat_terminal_response_unable(&command, 0x00, reply, sizeof reply);
        else if (command.type == CAT_SET_UP_IDLE_MODE_TEXT && command.text[0]) length = cat_terminal_response_unable(&command, 0x01, reply, sizeof reply);
        else length = cat_terminal_response(&command, CAT_OK, reply, sizeof reply);
        break;
    case CAT_ACT_LOCAL_INFO: {
        time_t now = time(NULL); struct tm local;
        int quarters = localtime_r(&now, &local) ? (int)(local.tm_gmtoff / 900) : 0;
        length = cat_terminal_response_local_info(&command, (int64_t)now, quarters, "en", reply, sizeof reply);
        break;
    }
    case CAT_ACT_UI_DISPLAY: case CAT_ACT_UI_INKEY: case CAT_ACT_UI_INPUT: case CAT_ACT_UI_SELECT:
        /* No toolkit screen yet: "terminal currently unable, screen is busy" lets the SIM retry
         * later instead of believing the user saw or answered something. */
        length = cat_terminal_response_unable(&command, 0x01, reply, sizeof reply); break;
    default: length = cat_terminal_response(&command, CAT_BEYOND_CAPABILITIES, reply, sizeof reply); break;
    }
    char line[64];
    snprintf(line, sizeof line, "+FLIPSTK: command %02X%s", command.type, length > 0 ? "" : " unanswered");
    event(line);
    if (length > 0) stk_send(70, reply, 0);
}

static void unsolicited(int code, const void *data, size_t size, int slot);
static void stk_unsolicited(int code, const void *data, size_t size, int slot)
{
    if (slot == 0 && code == 1013) { stk_proactive(data, size); return; }
    if (slot == 0 && code == 1014) { event("+FLIPSTK: event notify"); return; }
    if (slot == 0 && code == 1015) { event("+FLIPSTK: call set-up declined"); stk_send(71, NULL, 0); return; }
    unsolicited(code, data, size, slot);
}
