"""The person's data is the GUI's user's (flip-ui; docs/platform/privileges.md, step 3 (c2)).

A root writer of the person's stores (the radio's hooks: texts, calls, alerts; flip-hookd's flip-message send and
download) gives what it creates to flip-ui, as message_store gives the radio its spool. SQLite gives a journal the
database's owner itself when it runs as root. Nothing happens when not root (the GUI's own helpers create as
flip-ui) or before the user exists (an image without it)."""
import os
import pwd

USER = "flip-ui"


def own(target):
    """Give TARGET (a path, or an open descriptor) to flip-ui when running as root; never follows a link."""
    if os.geteuid() != 0:
        return
    try:
        entry = pwd.getpwnam(USER)
    except KeyError:
        return
    if isinstance(target, int):
        os.fchown(target, entry.pw_uid, entry.pw_gid)
    else:
        os.chown(target, entry.pw_uid, entry.pw_gid, follow_symlinks=False)
