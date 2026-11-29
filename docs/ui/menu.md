# Menu: pages of nine, and making it your own

A 3x3 Menu with more pages reached by Right, a list view, and Move and Hide. Stock: `/system/priv-app/Launcher3`,
TCL's keypad rework of AOSP Launcher3, read with jadx and apktool in private copies. Verified on the phone (journey
`menu`).

## Stock
- The app menu is a grid of **3 columns** (`config_allapp_columns` 3) in the order of the `allapp_list` array.
- **Grid or List**: `Settings.Global all_app_layout_type` (0 grid, `AllAppsGridAdapter`; otherwise one app a line,
  `AllAppsLineAdapter`); the launcher watches the setting and rebuilds.
- **Pages with dots** exist in its Simple mode (`def_simple_mode`): the apps in pages, three dots at the bottom
  (`page_indicate.xml`, the current one selected), Right or Down past the last tile goes to the next page, Left or
  Up before the first to the previous one, and both **wrap** (after the last page comes the first).
- No reordering and no hiding: "Move item", "Item moved", "Save" are AOSP accessibility strings nothing shows.

## Ours

### Pages of nine
- A page is 3 x 3. More apps make more pages; dots under the grid show how many and which one (no dots for a
  single page).
- **Right** from the last column goes to the next page, **Left** from the first column to the previous one, in the
  same row (or the page's last app when that row is shorter); the last page wraps to the first, as stock.
  Up and Down stay on the page.
- Digits 1-9 are the nine places of the page in view (they move the focus; OK opens).
- The page in view is remembered while the Menu stays open underneath an app; opening the Menu from Home starts on
  the first page.

### Options (left softkey)
| Option | Does |
|---|---|
| Move | Picks the focused app up: the arrows carry it (across pages too), the centre key **Place**s it, Back puts it back where it was. The order is kept. |
| Hide | Takes the focused app off the Menu ("Hidden: NAME"). It stays installed and reachable from Shortcuts and from other apps. |
| Hidden apps | Only when something is hidden: the list of hidden apps; the centre key **Show**s one again. |
| List view / Grid view | Stock's layout choice: one app a line in a scrolling list, or the pages of nine. |
| Reset | Asks "Reset the Menu?": stock order, nothing hidden, grid. Only when something was changed. |

- Settings cannot be hidden (it would take the way back to everything else away from a user who then hides the
  rest); every other app can. With all others hidden the Menu shows Settings alone.
- Stored in `/etc/flip/menu` (the settings folder, written whole and atomically like every setting): a `layout`
  line, an `order` line and a `hidden` line naming apps by their Menu names. A name the file has and the build does
  not is ignored; an app the build has and the file does not (a newly added app) goes after the listed ones. A
  missing or unreadable file is the stock order.
- Shortcuts (Home's right softkey) are not affected: they are the user's own list.

### Components
Shared, not Menu-only: the paged grid (`page_grid_paged`: whole rows on the OS's grid with the page dots under
them, usable by any paged grid); the grid tiles, the list rows, Options, the confirmation and the toast are the
existing ones. The tiles are on the same grid as Speed dial's and Shortcuts' to the pixel (9, 85, 161; rows from
46, 76 apart).

## Acceptance
1. With 12 apps: page 1 shows nine and two dots; Right from the third column shows page 2 (three apps), again wraps
   to page 1; Left from the first column of page 1 shows the last page.
2. Digits open the place on the page in view (7 on page 2 does nothing when it has three apps).
3. Move: an app carried from page 1 to page 2 and placed stays there after leaving and reopening the Menu and after
   a restart of the interface; Back during a move changes nothing.
4. Hide: the app is gone from the pages (the dots follow), listed under Hidden apps, back after Show. Settings offers
   no Hide.
5. List view shows all apps one a line; Grid view returns to pages. Reset restores the stock order and layout.
6. A damaged `/etc/flip/menu` (unknown names, duplicates, binary) gives a working Menu with every app once.
7. Light and dark captures: page 1, page 2, Options, Move, Hidden apps, List view. On the phone: all of the above by
   keypad (`tools/acceptance/phone-journey` journey `menu`), the file checked after each change.
