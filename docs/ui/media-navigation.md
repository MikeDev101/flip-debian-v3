# Previous and next in image collections

Left and Right in the photo viewer move to the previous and next picture of the collection it was opened from:
Gallery, a Files folder, or the photos of one message. A zoomed photo keeps D-pad panning. Verified on the phone.

## The window

`flip-media neighbors PATH gallery|files` returns six escaped fields: the current path, `neighbors`, its one-based
index, the total, the previous path and the next path. An empty previous or next is an end; there is no wrap. The
window crosses Gallery's 48-entry page boundary without the interface holding a whole album.

The picker, Gallery and `neighbors` share one root-checked directory scan. Gallery is newest first; Files uses its own
bytewise C-locale name order, with deterministic case ties. Aliases inside storage keep their chosen path and
position; aliases that escape a storage root are refused. Folders and non-images are not in the sequence. The
8192-entry folder bound applies, and a missing or unsupported current image is an explicit error.

## The viewer

- It keeps the current picture visible under the shared loader while it prepares the next, then releases the
  previous decode. The title shows "Photo 1/N".
- Left and Right stop at the ends. Zoom and Fit keep D-pad panning.
- With a slow decoder, repeated presses coalesce to one final direction instead of replaying a long key queue.
- Errors, Back and Home release the image, its jobs and the animation; Options always gets the current photo's path.
- A message's photos use the same cursor over at most 100 owned paths and names, in attachment order. Opening an
  inline photo fetches that message's parts, so the viewer cannot browse other message storage. Audio parts stay
  playable on their own.

## Tests

- Twelve media-file tests: 65 photos across a page boundary, both ends, case and non-ASCII ordering, escaped names,
  missing, outside and non-image paths, an internal alias.
- ARM interface fixtures, run under qemu and on the phone with mocked decoder and collection commands: different
  decoded pixels per image, zoom versus navigation, ends, rapid-key coalescing, failure recovery, owned MMS lists,
  Home during decoding.
- On the phone: the installed backend over 65 synthetic JPEGs crossed index 48 to 49, checked both ends and Files'
  order, and decoded a real JPEG through the installed FFmpeg; the installed interface's framebuffer showed distinct
  first and next photos and the counter in light and dark. Journey `picture_bubble` covers a message's two photos
  ("Photo 1/2", Right, "Photo 2/2").

![Next photo](130-gallery-next.png)
![Dark appearance](131-gallery-next-dark.png)
![Unavailable image](133-gallery-image-unavailable.png)
