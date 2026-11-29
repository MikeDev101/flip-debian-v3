# Gallery thumbnail grid

## Stock reference

The phone's own `/system/app/JrdGallery/JrdGallery.apk` defines portrait `album_cols_port` (resource 0x7f0a0003) as
3, with 3 dp album and timeline gaps (read with aapt from the stock system image). The grid follows that structure:
square photos, a blue focus border, D-pad movement.

## Thumbnails

The one-shot media helper decodes 70 x 70 centre-cropped BGRA thumbnails, with EXIF rotation, in batches of at most
12; finished thumbnails stream back as they complete. Cache keys include the source's identity, size, mtime and
ctime; partial caches are regenerated. Cache files are private, published atomically and bounded to 64 per session
(about 1.2 MiB). A broken image does not discard the rest of its batch. No resident decoder or interpreter is added.

The grid pages 48 entries at a time (a multiple of 3), with the collection's exact count in the metadata; Files keeps
its own page size and order.

## The grid

- Three whole rows fit between the title and the one-line photo date and count.
- D-pad movement stays on the expected row and column; crossing a 48-entry page boundary keeps the column.
- Opening a photo and returning keeps both the selection and the scroll position.
- A tile whose thumbnail is unavailable keeps an Open action for the original.
- While scrolling, tiles are clipped above the date and counter and below the title bar.
- The grid refreshes through an inotify watch on the folder; closing Gallery leaves no thumbnail worker or cache.

## Tests

- Ten real-codec tests: landscape and portrait cropping, rotation, cache hits, source changes, partial caches,
  symlinks, batch and page limits, eviction, two pages of a 60-photo collection. The phone's static codec passes the
  same 70 x 70 pixel and colour check under the production resource limits.
- `tests/gallery_gui_device.c` drives the real ARM interface under qemu and on the phone: displayed pixels, whole-row
  geometry, edge movement, return from the viewer, inotify refresh, 60-photo paging, real lid events, cancellation,
  original photos untouched, private cache cleanup, descriptor counts.
- On the phone with 60 synthetic JPEGs in an isolated media root: the grid, a scrolled selection, a photo and the
  restored selection; and 55 frames of a scroll in each appearance, all with clear margins and caption.

[Phone frames](film/gallery-scroll-clip-handset.png) · [Gallery](41-gallery.png) ·
[Scrolled Gallery](45-gallery-scroll.png).
