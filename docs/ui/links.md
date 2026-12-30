# Links, received files and parts of a text

Owner, 2026-12-30.

| In a message | One chosen | What can be done | Select text |
|---|---|---|---|
| ![Links](1298-conversation-links.png) | ![Chosen](1300-conversation-link-chosen.png) | ![Options](1302-link-options.png) | ![A part](1308-select-text-begun.png) |

## A link in a conversation

Links are underlined. Down and Up go through the links of the message in focus before they move to the next one; the chosen link is marked, and OK opens its Options, titled with the address:

- **Open in Browser**, **Play in Radio** (a station's address), **Copy link**, **Share**. Browser and Radio are there only where the phone has them, so not in [Minimal mode](minimal-mode.md).
- OK on a message without a link chosen does what it did. The choice of a link stays when a new message arrives.

What is a link: `http://`, `https://`, `www.`, or a name with a known ending and a path or nothing after it; not an e-mail address, a number or a file name. A full stop or bracket after it is not part of it.
`tools/ux/links/links.c`, a pure parser with its own tests.

## A part of a message

Options > Select text shows the message alone. The arrows go by word and by line, OK (Select) begins, the arrows extend, OK (Copy) copies. Back lets go of the beginning first, then
closes. The copied text goes into any field with its Options > Paste.

## Files that came over Bluetooth, or are in Files or a message

- **A file that is only a link** (what Android and others send when a link is shared: `.html` with a single link, `.url`, `.webloc`) opens the same Options as a link.
- **What Firefox can show** (web pages, PDF, SVG, XML, JSON, AVIF) opens in the Browser. Pictures, music, video and contacts open where they did.
- Firefox runs as a user that can read nothing of the owner's. The interface hands it the one file, already open; flip-web keeps a copy in `/var/lib/flip-web/received/` until
  another file is opened or the browser ends. 200 MB at most. Such a page has no Bookmark, Share or Send to device.
- Seen with the real Firefox on the PC: a page and a PDF both drew, and a script in the page could not read `/etc/passwd`.

## Tests

`tests/test_links_ui.py` (the whole interface), `tools/ux/links/test_links.c` (the parser). Received files on the phone, 2026-12-30: STATUS; messages verified there by the owner.
