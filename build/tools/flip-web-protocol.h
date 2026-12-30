#ifndef FLIP_WEB_PROTOCOL_H
#define FLIP_WEB_PROTOCOL_H
#include <stdint.h>
/* flip-ui <-> flip-web: a local SOCK_SEQPACKET pair and a sealed memfd of WIDTH x HEIGHT XRGB8888 pixels. flip-web
 * does not write a new picture before the last one's ACK, and draws none while an ACK is missing (the page is covered,
 * the display dark), so the browser rests too. */
#define FWEB_MAGIC 0x46574231u
#define FWEB_TEXT 2048
#define FWEB_WIDTH 240                    /* the panel between the status bar and the softkeys */
#define FWEB_HEIGHT 272
#define FWEB_BYTES (FWEB_WIDTH * FWEB_HEIGHT * 4)
enum fweb_type {
	/* flip-web to flip-ui */
	FWEB_READY = 1,         /* the browser takes commands */
	FWEB_FRAME,             /* a picture lies in the memfd */
	FWEB_TITLE, FWEB_ADDRESS,       /* text */
	FWEB_LOADING,           /* a: 0 done, 1 to 100 per cent */
	FWEB_FIELD,             /* a: 1 a text field has the focus, 0 none; b: enum fweb_field; c: 1 by a click; text: what it holds */
	FWEB_STATE,             /* a: Back leads somewhere; b: Forward does; c: number of tabs; */
	FWEB_ENDED,             /* a: exit status; flip-web ends after it */
	FWEB_EXTENSION,         /* a: which, from 0; b: how many (0: none); c: enum fweb_extension_is; text: id TAB name */
	FWEB_ASK,               /* a: the question's number; b: enum fweb_asks; text: what it is about TAB the yes key's word TAB line TAB line... */
	FWEB_NOTICE,            /* text: to be shown for a moment */
	FWEB_SOUND,             /* a: 0 it is quiet again; 1 something begins to sound; 2 it still does, with no speaker */
	FWEB_MEDIA,             /* what a page plays, a: enum fweb_media; b: enum fweb_media_can; text: title TAB by whom */
	FWEB_NOTIFICATION,      /* a: its number; b: 1 shown, 0 taken back; text: title TAB text TAB from where */
	FWEB_ACCOUNT,           /* a: enum fweb_account; text: whose */
	FWEB_DEVICE,            /* the account's other devices, a: which, from 0; b: how many (0: none); c: 1 it takes pages; text: id TAB name */
	FWEB_THEIRS,            /* pages open there, a, b: as above; text: address TAB title TAB device */
	/* flip-ui to flip-web */
	FWEB_ACK = 64,
	FWEB_OPEN,              /* text: an address, or words to search for */
	FWEB_GO,                /* a: enum fweb_go */
	FWEB_POINT,             /* a, b: the pointer's place in the picture; c: 1 show it, 0 hide it */
	FWEB_CLICK,
	FWEB_SCROLL,            /* a, b: pixels to the right and down */
	FWEB_KEY,               /* a: Linux key code, pressed and released */
	FWEB_FILL,              /* text: replaces what the field holds; a: 1 then Enter */
	FWEB_ZOOM,              /* a: per cent */
	FWEB_REST,              /* a: 1 nobody sees it: the browser stands still; 0 it goes on */
	FWEB_CLOSE,
	FWEB_EXTENSION_DO,      /* a: enum fweb_extension_do; text: its id */
	FWEB_ANSWER,            /* a: 1 yes, 0 no; b: the question's number */
	FWEB_SPEAKER,           /* a: 1 with a stream of flip-audiod just asked for (SCM_RIGHTS); 0: it is given back */
	FWEB_MEDIA_DO,          /* a: enum fweb_media_do */
	FWEB_NOTIFIED,          /* a: the notification's number; b: 1 opened, 0 dismissed */
	FWEB_ACCOUNT_DO,        /* a: enum fweb_account_do; text: the device's id */
	FWEB_OPEN_FILE,         /* a file of the person's, open for reading (SCM_RIGHTS); text: its name. flip-web copies it for the browser, which reads nothing else of theirs */
};
enum fweb_go { FWEB_BACK, FWEB_FORWARD, FWEB_RELOAD, FWEB_STOP, FWEB_NEW_TAB, FWEB_NEXT_TAB, FWEB_CLOSE_TAB };
enum fweb_extension_is { FWEB_IS_ON = 1, FWEB_HAS_BUTTON = 2, FWEB_HAS_SETTINGS = 4 };
enum fweb_extension_do { FWEB_LIST, FWEB_PRESS, FWEB_TURN_ON, FWEB_TURN_OFF, FWEB_SETTINGS, FWEB_REMOVE };
enum fweb_asks { FWEB_ASKS_EXTENSION, FWEB_ASKS_NOTIFICATIONS };
enum fweb_media { FWEB_NO_MEDIA, FWEB_MEDIA_PLAYS, FWEB_MEDIA_PAUSED };
enum fweb_media_can { FWEB_CAN_NEXT = 1, FWEB_CAN_PREVIOUS = 2 };
enum fweb_media_do { FWEB_MEDIA_PLAY, FWEB_MEDIA_PAUSE, FWEB_MEDIA_NEXT, FWEB_MEDIA_PREVIOUS };
enum fweb_account { FWEB_SIGNED_OUT, FWEB_SIGNED_IN, FWEB_SIGN_IN_AGAIN };
enum fweb_account_do { FWEB_ACCOUNT_TELL, FWEB_SIGN_IN, FWEB_SIGN_OUT, FWEB_SEND_PAGE };
enum fweb_field { FWEB_ANY, FWEB_PASSWORD, FWEB_NUMBER, FWEB_MAIL, FWEB_URL };
struct fweb_message { uint32_t magic, type; int32_t a, b, c; char text[FWEB_TEXT]; };
#endif
