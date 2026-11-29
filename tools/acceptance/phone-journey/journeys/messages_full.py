"""Messages with the storage exhausted (2026-11-29: the list said "Messages unavailable" until space came back; the
conversation index is now brought up to date in memory when it cannot be written). The storage is filled as
storage_full fills it (its ballast, grown by an unprivileged user until the kernel refuses a block; root's reserve
kept). A message the index does not have is then put in the store as root, as a text received at full would be (root
may write into its reserve, the interface may not): synthetic, from the fictional 212-555-0142. Checked: Messages lists
it first and focused, its conversation opens and shows it, marking it read cannot be stored and the screen says
"Storage full", and the stored index is still without it. Then the ballast goes, the conversation is deleted through
Messages' Select and Delete, and the store holds neither the message nor its index row. Silent; needs no far end."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import secrets
import shlex
import time

import journey as j

SF = j.load("storage_full")
PEER = "+12125550142"                              # fictional (555-01xx)


def store(phone, sql):
    """One statement on the message store as root; its rows as text."""
    script = ("import sqlite3,sys;d=sqlite3.connect('/var/lib/flip/messages.sqlite');r=d.execute(sys.argv[1]).fetchall();"
              "d.commit();print(r)")
    return phone.ssh(f"python3 -c \"{script}\" {shlex.quote(sql)}").strip()


def run(phone):
    facts = SF.call(phone, "facts", SF.SPOOL, SF.BALLAST_DIR, SF.KEEPERS)
    reasons = SF.refusals(facts) + [f"store failing its integrity check: {s}" for s in SF.integrity(phone)]
    if reasons:
        raise j.JourneyError("not started, nothing changed: " + "; ".join(reasons))
    word = secrets.token_hex(3)
    text, mid = f"full stand-in {word}", secrets.token_hex(16)
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    try:
        with phone.silent():
            with SF.ballast(phone, stamp, SF.free(facts["space"]) + SF.CAP_SLACK) as held:
                now = held.fill(0, exhaust=True)
                if SF.free(now):
                    raise j.JourneyError(f"the fill left {SF.free(now)} bytes free for unprivileged users")
                phone.steps.append("full: 0 blocks free for unprivileged users; root's reserve kept")
                store(phone, f"INSERT INTO messages VALUES('{mid}','incoming','{PEER}',{time.time():.0f},'{text}',"
                             "'Unread','message')")
                if store(phone, f"SELECT count(*) FROM message_conversations WHERE message='{mid}'") != "[(0,)]":
                    raise j.JourneyError("the stand-in message is indexed already: nothing would be shown here")
                phone.home()
                phone.keys(f"{phone.MESSAGES_KEY}:3000")
                phone.expect("Messages", "Open", text, absent=("unavailable",), timeout=15)
                phone.expect_focus(text)
                phone.steps.append("full: Messages lists the message the index did not have, first and focused")
                phone.keys(f"{j.OK}:300")
                phone.expect_brief("Storage full", 8)
                phone.expect(text, absent=("unavailable",))
                phone.steps.append('full: its conversation shows it; marking it read cannot be stored: "Storage full"')
                if store(phone, f"SELECT count(*) FROM main.message_conversations WHERE message='{mid}'") != "[(0,)]":
                    raise j.JourneyError("the index was written although the storage is full")
                phone.home()
            phone.messages_select(text)
            phone.delete_ticked(1, "Delete conversations?", "1 conversation")
            left = store(phone, f"SELECT (SELECT count(*) FROM messages WHERE id='{mid}'),"
                                f"(SELECT count(*) FROM message_conversations WHERE message='{mid}')")
            if left != "[(0, 0)]":
                raise j.JourneyError("after Delete the store still holds the stand-in message or its index row")
            phone.steps.append("space back: the conversation deleted through Messages; the store holds none of it")
    finally:
        store(phone, f"DELETE FROM messages WHERE id='{mid}'")            # never left behind, whatever happened
        store(phone, f"DELETE FROM message_conversations WHERE message='{mid}'")
        phone.home()
