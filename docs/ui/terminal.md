# Terminal

Shells in the interface, laid out for the small screen, several at once. Verified on the phone (journeys `terminal`,
`terminal_text_setting`, `terminal_fallback`).

## The app

`build/gui/terminal.c`: up to eight terminals, each a shell on its own pty (`build/flipterm/vt_core.h`, libvterm),
drawn with the Terminus fonts into one canvas under the interface's own status bar, title and softkeys. The shells'
output wakes the interface through its event loop and their ends through its child watch: no timer.

- **Options** (the left softkey, as everywhere) lists the terminals by number and running command (`2  vim notes`),
  then Keys, New terminal, Close terminal (with the shared confirmation), Zoom in, Zoom out. OK switches.
- **Back** (the right softkey) leaves; the terminals live on until their shells end or the interface does. `exit` in
  a shell closes that terminal.
- **Keys**, as in every text field: digits multi-tap (abc, Abc, ABC, 123), `#` the input mode, `0` a space, `*` and
  the Messages key the shared Symbols table (stock's), Call is Esc, OK is Enter, the Clear key is Backspace; the
  volume keys scroll back.
- **Keys page** (Options › Keys), what a shell needs and the keypad lacks: Tab, Esc, Ctrl and Alt (applied to the
  next key), Ctrl-C, Ctrl-D, Ctrl-Z, Ctrl-L, Home, End, Page up, Page down, Insert, Delete, F1-F12.
- **Text size**: Small 6x12 (40 x 24), Medium 8x16 (30 x 18, the default), Large 10x20 (24 x 14), all Terminus from
  the root filesystem's console-setup (no new font files). Zoom in and out in Options; the default is Settings ›
  Display › Terminal text, one setting for both. The shell is told the new size (TIOCSWINSZ, SIGWINCH). Reflow is off:
  lines on the screen keep their wrapping and programs redraw on SIGWINCH (libvterm 0.3.3's reflow drew stray
  cells after a size change), and a taller screen gets blank lines below.
- **Prompt**: the working directory's last part and `#` (`media# `), set in the terminal's login profile only.

## Recovery console

`flipterm` (`build/flipterm/flipterm.c`) is the recovery console on the same core when the interface cannot run
(`/etc/flip/no-gui`, or an interface that keeps crashing): it runs in the foreground with the terminals and sizes; a
failing shell is restarted at most once a second; every ended child is reaped.

## Tests and captures

- Host: `tests/test_gui_terminal.py` and `tests/test_flipterm_terminals.py` (ARM under qemu): each size's columns and
  rows reach the shell (`stty size`), Options, a second terminal keeps its own screen and scrollback, `exit` closes
  one, leaving and coming back finds them, the recovery console.
- On the phone: journey `terminal` (open, run a command, New terminal, run another, switch back and read the first,
  leave and find both, Text size, Close with its Cancel, `exit`, the interface returns when the last closes);
  `terminal_text_setting`; `terminal_fallback` (with `/etc/flip/no-gui`: the first terminal is the text menu, a new
  terminal is a shell, the interface returns when no-gui is removed).
- Captures 960-979: each size, Options, Keys, Close terminal, two terminals, Settings › Display › Terminal text, the
  recovery console, Symbols; light and dark where they differ (the terminal itself is always dark).
