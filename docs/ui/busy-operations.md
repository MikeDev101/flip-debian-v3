# Busy operations

Progress belongs to the page that started it: `page_busy(page, text, cancel)` in `build/gui/shell.c`. The overlay
is drawn exactly when the top page is busy. Covering the page (a call, a notice, another page) hides it, returning
shows it again, and destroying the page ends it. Only the owning page ends its busy state; a completion for a page
that no longer exists leaves every other page alone.

## Keys while a page is busy

- **Back and the right softkey**: if the operation can be cancelled, its page cancels its own job (and only that
  job), and the job's callback ends the busy state and decides what to say. Otherwise the toast says "In progress"
  and nothing else happens. "Cancelled" is said only by an operation that knows it stopped before it took effect.
- **Softkeys**: the right key reads "Cancel" when the operation can be cancelled; the other keys are empty. The
  covered page's labels (such as "Erase" over a text field) are never shown.
- **End**: Home. Cancellable jobs end with their pages; jobs that must finish continue and report by toast.
- **Call and Messages** stay available: they cover the busy page without cancelling anything, and returning shows
  the progress again. An incoming call covers and reveals the same way.
- Left, OK and digits do nothing.

## Operations

| Operation | Shows | Cancel | Why |
|---|---|---|---|
| Send a message | "Sending" | no | it may complete after any key |
| Delete messages | "Deleting..." | no | a killed delete is in an unknown state |
| Wi-Fi connect, Wi-Fi off | "Connecting...", "Turning off..." | no | |
| Bluetooth discovery | "Scanning..." | yes: "Scan stopped", Scan on the centre key | stopping a scan changes nothing |
| Bluetooth on or off | "Turning off..." | no | |
| Bluetooth pairing | "Pairing..." | yes: the pairing is asked to stop ("Cancelling..."), and the result says what happened ("Pairing cancelled", or the pairing's own outcome if it completed first) | half a pairing is a state, so the cancel goes to the pairing agent, not to a process kill |
| Browser starting | "Starting browser..." | yes: the page is left | nothing is lost |
| Browser closing | "Closing browser..." | no; End goes Home at once | it ends either way |
| Restart, Power off | | no | a non-zero exit or timeout ends the busy state and says "Could not reboot" / "Could not power off"; on success the page stays until the system stops, and the request cannot be submitted twice |

Restart and Power off first ask with the shared confirmation: the left key names the action, the centre is empty,
the right key cancels; Back and End also leave without a command.

## Tests

The ARM interface fixture controls when each command completes, to cover simultaneous work, pages that are covered
or gone, the scope of a cancel, Bluetooth startup and discovery, a delete completing after Home or under another
page, and power failures and timeouts; it also checks both power commands' arguments and that neither runs before
the confirmation. Fixture commands never reach the phone.

On the phone: the dialler opened during Bluetooth discovery and Back restored the scan with Cancel; the right
softkey stopped it; End returned Home. Both power confirmations opened and cancelled; the confirmed path ran with
mocked commands only. Pairing with a real accessory is verified on the phone ([FEATURES](../FEATURES.md)). Not run
on the phone: a power command that fails.

Captures: [sending](170-busy-composer.png), [sending, dark](171-busy-composer-dark.png),
[power failure](172-busy-power-failed.png), [power failure, dark](173-busy-power-failed-dark.png).
Phone frames: scan after returning,
scan stopped.
