#ifndef FLIPUI_WEB_H
#define FLIPUI_WEB_H
/* The browser's parts among themselves: web.c (its life and its page), web_notice.c, web_account.c */
#include "flipui.h"
#include "../tools/flip-web-protocol.h"
bool web_say(uint32_t type, int a, int b, int c, const char *text);      /* false: no browser. One at rest goes on */
void web_view(const char *address);     /* the page: on ADDRESS (or words to search for), or as it was (NULL) */
bool web_start(void);                   /* unless it runs; false: it ended by itself and Retry is the person's */
void web_starting(page_t *page, bool so);        /* the pop-up on PAGE while it waits for the browser to start */
void web_sight(void);                   /* what is on top has changed */
bool web_page_seen(void);
void web_notice_told(int number, bool shown, char *text);
void web_notice_ended(void);            /* the browser is gone: what it told stays to be read */
void web_account_told(const struct fweb_message *m);
void web_account_ended(void);
bool web_account_seen(void);            /* one of its pages is on top */
bool web_account_signed_in(void);
void web_account_open(void *unused);
void web_account_send(void *unused);    /* the open page, to a device chosen from a list */
#endif
