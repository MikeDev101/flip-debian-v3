# UI and interaction reference

The reference is the stock TCL Flip 2 (Android 11) across the whole phone, visual layout and keypad behaviour
included, implemented natively on Debian with low memory use and fast response.

- Status bar as Android places it: clock on the left; cellular signal, Wi-Fi and battery together on the right. It
  shows the real registration state, including No SIM, searching and no service, and never implies cellular service
  from Wi-Fi.
- Home has no operating-system header and no Wi-Fi name. Its softkeys are stock's: the bell for Notifications on the
  left, Menu in the centre, the stock shortcuts icon on the right. The clock is 12-hour by default, with a saved
  24-hour option.
- Keypad focus, menus, softkey actions, Back and End, T9 editing, the dialler, calls, messages and lid transitions
  follow stock.
- Light and Dark appearances, saved; the light, stock-like appearance is the default; no hard-coded surfaces that
  ignore the appearance.
- Native rendering, bounded background work and clear process ownership; checked on the phone for available memory
  and idle activity.
- Long presses: every state a long press reaches is listed in the app's own document; an undocumented long press, or
  a documented one that does nothing, is a defect.
