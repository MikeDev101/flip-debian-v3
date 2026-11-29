#!/usr/bin/env python3
"""A real far end for the phone: Google Voice in a headless Firefox on this host, signed in to a test account.

    voice.py start                         start the headless browser if it is not running
    voice.py status                        signed in? (prints yes/no, never the account)
    voice.py send-text TEXT [--to NUMBER]  send a text
    voice.py send-picture [--to NUMBER]    send a picture message (MMS): a test card made here, no caption
    voice.py last-texts [--from NUMBER] [--count N]   the newest messages of that conversation, oldest first,
                                           one per line: "in|out<TAB>text"
    voice.py call [--to NUMBER] [--hold S] [--ring S]  call the handset from Voice; once Voice's call is up stay S
                                           seconds. "connected" is Voice's own leg (its timer runs from about
                                           3 s after dialling, while the handset has not even rung yet: measured
                                           2026-11-20, the handset rang 13 s after the dial). Whether the handset
                                           answered is told by the handset, or by speech in "heard". A call the
                                           handset must see needs --hold 20 or more.
    voice.py answer [--wait S] [--hold S]  wait up to S seconds for a call (from the handset) and answer it
Both calls print one JSON object: what happened (rang, connected, ended by whom), and what Voice HEARD from the
handset while connected: keypad tones decoded from the received audio ("digits") and the received level per
second. Voice always hangs up when the time is over or on any error. Place calls only when nothing else is using
the handset.
The number defaults to the handset's own number in ~/.local/share/flip-far-end/phone-number (private file,
mode 600, never in git). This tool refuses any other destination unless --to is given explicitly, refuses
anything that looks like an emergency or service number, and never prints a phone number or the account.

Setup (once, by a person): sign in to voice.google.com in Firefox, copy that profile to
~/snap/firefox/common/flip-far-end (see README.md). The browser listens for automation on 127.0.0.1:2829 only."""
import argparse
import json
from pathlib import Path
import os
import re
import socket
import subprocess
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from marionette import Marionette

PROFILE = Path.home() / "snap/firefox/common/flip-far-end"
PRIVATE = Path.home() / ".local/share/flip-far-end"
PORT = 2829
MESSAGES = "https://voice.google.com/u/0/messages"
CALLS = "https://voice.google.com/u/0/calls"
LISTEN = (Path(__file__).resolve().parent / "listen.js").read_text()
MAX_SECONDS = 180


def running():
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
        return True
    except OSError:
        return False


def start():
    if running():
        return
    if not PROFILE.is_dir():
        sys.exit("no automation profile at %s (see README.md)" % PROFILE)
    env = dict(os.environ, XDG_RUNTIME_DIR="/run/user/%d" % os.getuid())
    subprocess.Popen(["firefox", "--no-remote", "--profile", str(PROFILE), "--headless", "--marionette"], env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(60):
        if running():
            return
        time.sleep(0.5)
    sys.exit("the headless browser did not start")


def session():
    start()
    browser = Marionette(PORT)
    browser.cmd("WebDriver:NewSession", {"capabilities": {}})
    browser.cmd("WebDriver:SetWindowRect", {"width": 1280, "height": 900})
    return browser


def own_number():
    path = PRIVATE / "phone-number"
    try:
        info = path.lstat()
    except OSError:
        sys.exit("no handset number: %s is missing" % path)
    if not path.is_file() or info.st_mode & 0o077:
        sys.exit("%s must be a regular file readable only by you (chmod 600)" % path)
    return path.read_text().strip()


def checked(number):
    digits = re.sub(r"[^0-9+]", "", number)
    plain = digits.lstrip("+")
    if not re.fullmatch(r"\+?[0-9]{10,15}", digits) or len(plain) < 10:
        sys.exit("refused: not a full phone number (emergency and service numbers are never used)")
    return digits


def element(browser, css):
    return browser.cmd("WebDriver:FindElement", {"using": "css selector", "value": css})["value"]


def type_into(browser, css, text):
    target = element(browser, css)
    browser.cmd("WebDriver:ElementClick", {"id": list(target.values())[0]})
    browser.cmd("WebDriver:ElementSendKeys", {"id": list(target.values())[0], "text": text})


def signed_in(browser):
    browser.go(MESSAGES); time.sleep(6)
    return browser.js("return location.host==='voice.google.com' && !!document.querySelector('a[aria-label^=\"Google Account\"]')")


def compose(browser, number):
    """A new message to NUMBER, open with its box empty; None, or why it could not be opened."""
    if not signed_in(browser):
        sys.exit("not signed in to Google Voice")
    browser.js("[...document.querySelectorAll('div')].find(e=>e.getAttribute('aria-label')==='Send new message').click()")
    time.sleep(2)
    type_into(browser, 'input[placeholder="Type a name or phone number"]', number)
    time.sleep(1.5)
    picked = browser.js("""const o=[...document.querySelectorAll('li, [role=option], div')].filter(e=>e.offsetParent && e.children.length<6)
        .find(e=>/^Send to /.test((e.textContent||'').trim())); if(!o) return false; o.click(); return true""")
    if not picked:
        return "failed: Voice offered no 'Send to' for this number"
    time.sleep(1.5)
    return None


def send_text(browser, number, text):
    failed = compose(browser, number)
    if failed:
        return failed
    # Voice renamed the box ("Type a message" until 2026-11; "Text message" seen 2026-11-20): either one
    type_into(browser, 'textarea[placeholder="Text message"], textarea[placeholder="Type a message"]', text)
    time.sleep(0.5)
    browser.js("document.querySelector('button[aria-label=\"Send message\"]').click()")
    # Sent means: the text is now an outgoing message in the open conversation, with no error status on it.
    for _ in range(30):
        time.sleep(1)
        state = browser.js("""const items=[...document.querySelectorAll('gv-message-item')].filter(e=>e.querySelector('.message-row.outgoing'));
            const mine=items.filter(e=>(e.querySelector('.bubble')?.textContent||'').trim()===arguments[0]);
            if(!mine.length) return 'pending';
            const status=(mine[mine.length-1].textContent||'');
            if(/not sent|failed|couldn.t|try again/i.test(status)) return 'failed: '+status.trim().slice(-60);
            return /sending/i.test(status)?'pending':'sent'""", text)
        if state != "pending":
            return state
    return "failed: not shown as sent within 30 s"


# the open conversation's outgoing messages that hold a picture (a JS expression)
OUTGOING_PICTURES = "[...document.querySelectorAll('gv-message-item')].filter(e=>e.querySelector('.message-row.outgoing') && e.querySelector('img'))"


def test_card():
    """A JPEG made here, the same every time: coloured bars and a disc, no text, nothing private."""
    import io
    from PIL import Image, ImageDraw
    picture = Image.new("RGB", (480, 360), (30, 90, 160))
    draw = ImageDraw.Draw(picture)
    for i in range(6):
        draw.rectangle([40 + i * 70, 60, 90 + i * 70, 300], fill=(40 * i, 200 - 30 * i, 90 + 25 * i))
    draw.ellipse([170, 110, 310, 250], fill=(240, 200, 40))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=85)
    return out.getvalue()


DRAFT_IMAGES = "[...document.querySelectorAll('button,[role=button]')].filter(e=>e.offsetParent && /^Remove the .* image$/.test(e.getAttribute('aria-label')||''))"


def clear_images(browser):
    """Remove every image the open draft holds (Voice keeps a draft's attachments): one picture is sent, never more."""
    for _ in range(10):
        if not browser.js("const r=" + DRAFT_IMAGES + "; if(!r.length) return false; r[0].click(); return true"):
            return
        time.sleep(1)


def send_picture(browser, number):
    """A picture message (Voice sends it as MMS): the test card through Voice's own image input ("Add image"), no
    caption. Sent means: one more outgoing picture in the open conversation, with no error status on it."""
    import base64
    failed = compose(browser, number)
    if failed:
        return failed
    clear_images(browser)
    before = browser.js("return " + OUTGOING_PICTURES + ".length")
    added = browser.js("""const input=[...document.querySelectorAll('input[type=file]')].find(e=>/image\\/jpeg/.test(e.accept));
        if(!input) return 'no image input';
        const bytes=Uint8Array.from(atob(arguments[0]),c=>c.charCodeAt(0));
        const files=new DataTransfer(); files.items.add(new File([bytes],'test-card.jpg',{type:'image/jpeg'}));
        input.files=files.files; input.dispatchEvent(new Event('change',{bubbles:true})); return 'added'""",
                       base64.b64encode(test_card()).decode())
    if added != "added":
        return "failed: " + str(added)
    time.sleep(3)
    if browser.js("return " + DRAFT_IMAGES + ".length") != 1:
        clear_images(browser)
        return "failed: the draft does not hold exactly the one picture"
    # with an attachment Voice's send button is another one ("send MMS"), labelled so (2026-11-26)
    if not browser.js("const s=document.querySelector('button[aria-label=\"Send message with an attachment\"]'); if(!s) return false; s.click(); return true"):
        clear_images(browser)
        return "failed: no 'Send message with an attachment' button"
    for _ in range(60):
        time.sleep(1)
        state = browser.js("const mine=" + OUTGOING_PICTURES + """; if(mine.length<=arguments[0]) return 'pending';
            const status=(mine[mine.length-1].textContent||'');
            if(/not sent|failed|couldn.t|try again/i.test(status)) return 'failed: '+status.trim().slice(-60);
            return /sending/i.test(status)?'pending':'sent'""", before)
        if state != "pending":
            return state
    return "failed: not shown as sent within 60 s"


def last_texts(browser, number, count):
    if not signed_in(browser):
        sys.exit("not signed in to Google Voice")
    tail = number[-10:]
    opened = browser.js("""const row=[...document.querySelectorAll('gv-message-thread-list-item')]
        .find(r=>r.textContent.replace(/[^0-9]/g,'').includes(arguments[0]));
        if(!row) return false; row.querySelector('[role=button]').click(); return true""", tail)
    if not opened:
        return []
    time.sleep(4)
    # A message with only attachments has no text bubble: Voice names it in the item's label ("Attachment: Contact
    # card", or "2 attachments" for several); list it as "[Contact card]" / "[2 attachments]" instead of dropping
    # it (the several-attachments form was dropped until 2026-11-20: three received picture messages went unseen).
    rows = browser.js("""return [...document.querySelectorAll('gv-message-item')].map(e=>{
        const body=e.querySelector('.bubble gv-annotation, .bubble');
        const label=e.textContent||'';
        const kind=(label.match(/Attachment: ([A-Za-z ]+?),/)||[])[1] || (label.match(/, ([0-9]+ attachments),/)||[])[1];
        const text=(body?body.textContent.trim().replace(/\\s+/g,' '):'')||(kind?'['+kind+']':'');
        if(!text) return null;
        const out=!!e.querySelector('.message-row.outgoing') || e.querySelector('.full-container')?.classList.contains('outgoing');
        return (out?'out':'in')+'\\t'+text}).filter(Boolean)""") or []
    return rows[-count:]


def buttons(browser):
    """Visible buttons as (aria-label or text), digits masked (numbers are never printed)."""
    return browser.js("""return [...document.querySelectorAll('button,[role=button]')].filter(e=>e.offsetParent)
        .map(e=>(e.getAttribute('aria-label')||e.textContent||'').trim().replace(/\\s+/g,' ').replace(/[0-9]/g,'#').slice(0,40))""")


def press(browser, pattern):
    """Click the first visible button whose label matches the regular expression. True if one was clicked."""
    return browser.js("""const re=new RegExp(arguments[0],'i');
        const b=[...document.querySelectorAll('button,[role=button]')].filter(e=>e.offsetParent)
          .find(e=>re.test((e.getAttribute('aria-label')||e.textContent||'').trim())); if(!b) return false; b.click(); return true""", pattern)


def dial_button(browser):
    """The dial button of the Calls page: the icon button reading exactly "call" in the same form as the number
    field (not "Call Availability settings", which also starts with "Call")."""
    return browser.js("""const field=document.querySelector('input[placeholder="Enter a name or number"]'); if(!field) return false;
        let box=field; for(let i=0;i<6&&box;i++){ const b=[...box.querySelectorAll('button')].find(e=>e.offsetParent&&e.textContent.trim()==='call');
          if(b){ if(b.disabled) return false; b.click(); return true } box=box.parentElement }
        return false""")


def in_call(browser):
    return any(re.search(r"^(end call|hang ?up)", label, re.I) for label in buttons(browser))


def prepare(browser):
    """The Calls page, signed in, with the listener installed before any call starts."""
    try:
        ready = browser.js("return location.href").startswith(CALLS) and browser.js("return !!window.__farEnd")
    except RuntimeError:                  # a freshly started browser is on a privileged start page
        ready = False
    if not ready:
        browser.go(CALLS); time.sleep(7)
    if not browser.js("return location.host==='voice.google.com' && !!document.querySelector('a[aria-label^=\"Google Account\"]')"):
        sys.exit("not signed in to Google Voice")
    browser.js(LISTEN)
    # Voice's tips ("Get ready for the call") float over the number field: close them with a real click.
    for _ in range(3):
        try:
            close = browser.cmd("WebDriver:FindElements", {"using": "css selector",
                                "value": "gv-callout-window button[aria-label='Close notification']"})
        except RuntimeError:
            break
        close = close if isinstance(close, list) else close.get("value", [])
        if not close:
            break
        try:
            browser.cmd("WebDriver:ElementClick", {"id": list(close[0].values())[0]})
        except RuntimeError:
            break
        time.sleep(0.8)


def stay(browser, hold, events, start):
    """Connected: listen for hold seconds or until the other side hangs up; then hang up ourselves."""
    browser.js("window.__farEnd.reset()")
    end = time.monotonic() + hold
    while time.monotonic() < end:
        time.sleep(0.5)
        if not in_call(browser):
            events.append(("ended by the handset", round(time.monotonic() - start, 1))); break
    heard = browser.js("return window.__farEnd.report()")
    if in_call(browser):
        press(browser, r"^(end call|hang ?up)"); events.append(("hung up by Voice", round(time.monotonic() - start, 1)))
    levels = heard.get("level_dbfs") or []
    per_second = [max((v for v in levels[i:i + 10] if v is not None), default=None) for i in range(0, len(levels), 10)]
    return {"digits": heard.get("digits", ""), "streams": heard.get("streams", 0), "level_dbfs_per_second": per_second,
            "error": heard.get("error")}


def call(browser, number, ring, hold):
    prepare(browser)
    events = []; start = time.monotonic(); heard = None
    try:
        type_into(browser, 'input[placeholder="Enter a name or number"]', number); time.sleep(1.5)
        browser.js("window.__farEnd.reset()")          # this call's levels and digits only, not an earlier call's on the page
        if not dial_button(browser):
            return {"result": "failed: no call button", "buttons": buttons(browser)}
        events.append(("dialled", 0.0))
        deadline = time.monotonic() + ring; connected = False
        while time.monotonic() < deadline:
            time.sleep(0.5)
            if browser.js("return window.__farEnd.report().streams") and in_call(browser):
                timer = browser.js("return /\\b\\d+:\\d\\d\\b/.test(document.body.innerText)")
                if timer:
                    connected = True; events.append(("connected", round(time.monotonic() - start, 1))); break
            if events[-1][0] == "dialled" and not in_call(browser) and time.monotonic() - start > 5:
                events.append(("call screen gone before an answer", round(time.monotonic() - start, 1))); break
        if not connected:
            return {"result": "not answered", "events": events}
        heard = stay(browser, hold, events, start)
        return {"result": "connected", "events": events, "heard": heard}
    finally:
        if in_call(browser):
            press(browser, r"^(end call|hang ?up)")


ANSWER = r"^(answer|accept|pick up)\b"


def incoming(browser):
    """Click an answer control anywhere on the page (buttons, role=button, and elements labelled Answer inside a
    dialog or notification). Returns the label it clicked, or None."""
    return browser.js("""const re=new RegExp(arguments[0],'i');
        const all=[...document.querySelectorAll('button,[role=button],[aria-label],[title]')].filter(e=>e.offsetParent!==null||e.getClientRects().length);
        const label=e=>(e.getAttribute('aria-label')||e.getAttribute('title')||e.textContent||'').trim();
        const hit=all.find(e=>re.test(label(e)));
        if(!hit) return null; hit.click(); return label(hit).replace(/[0-9]/g,'#').slice(0,40)""", ANSWER)


def page_picture(browser):
    """What a person would see that is new: dialogs, alerts, notifications and visible buttons (digits masked)."""
    return browser.js("""const t=e=>(e.getAttribute('aria-label')||e.textContent||'').trim().replace(/\\s+/g,' ').replace(/[0-9]/g,'#').slice(0,60);
        const vis=e=>e.offsetParent!==null||e.getClientRects().length;
        return {dialogs:[...document.querySelectorAll('[role=dialog],[role=alertdialog],[role=alert],mat-dialog-container,.cdk-overlay-pane')].filter(vis).map(t),
                buttons:[...document.querySelectorAll('button,[role=button]')].filter(vis).map(t)}""")


def debug_log(record):
    """Private diagnostics (mode 600, never in git): what the page showed while waiting for a call."""
    path = PRIVATE / "answer-debug.log"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as out:
        out.write(json.dumps(record) + "\n")


def answer(browser, wait, hold):
    prepare(browser)
    events = []; start = time.monotonic()
    try:
        deadline = time.monotonic() + wait
        before = page_picture(browser); seen = set(before["buttons"]) | set(before["dialogs"])
        debug_log({"t": 0, "baseline": before})
        while time.monotonic() < deadline:
            time.sleep(0.5)
            picture = page_picture(browser)
            new = [x for x in picture["dialogs"] + picture["buttons"] if x not in seen]
            if new:
                debug_log({"t": round(time.monotonic() - start, 1), "new": new}); seen.update(new)
            clicked = incoming(browser)
            if clicked:
                events.append(("answered via " + clicked, round(time.monotonic() - start, 1))); break
        else:
            try:
                browser.shot(str(PRIVATE / "answer-timeout.png")); os.chmod(PRIVATE / "answer-timeout.png", 0o600)
            except (OSError, RuntimeError):
                pass
            return {"result": "no call arrived", "waited": wait, "see": "~/.local/share/flip-far-end/answer-debug.log"}
        for _ in range(20):
            time.sleep(0.5)
            if in_call(browser):
                break
        else:
            return {"result": "failed: not in a call after answering", "events": events, "buttons": buttons(browser)}
        return {"result": "connected", "events": events, "heard": stay(browser, hold, events, start)}
    finally:
        if in_call(browser):
            press(browser, r"^(end call|hang ?up)")


FLIP = Path(__file__).resolve().parents[2] / "flip"


def phone_quiet(kind):
    """Whether a call (KIND "call") or a text ("text") to the handset would make no sound: its ringer mode is Silent,
    or the sound for KIND is off. Read over the cable; anything unreadable counts as not quiet: the phone must not ring for a test."""
    sound = "call_sound" if kind == "call" else "message_tone"
    try:
        out = subprocess.run([str(FLIP), "ssh", f"cat /etc/flip/ringer_mode; echo '|'; cat /etc/flip/{sound}"],
                             capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    # Split on the marker, not on lines: each file ends with its own newline (split on lines, the sound read as ""
    # whenever the ringer mode was not Silent, so every call was refused then; found 2026-11-25).
    mode, _, value = out.partition("|")
    return mode.strip() == "0" or value.strip() in ("0", "none")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("start"); sub.add_parser("status")
    send = sub.add_parser("send-text"); send.add_argument("text"); send.add_argument("--to")
    picture = sub.add_parser("send-picture"); picture.add_argument("--to")
    last = sub.add_parser("last-texts"); last.add_argument("--from", dest="source"); last.add_argument("--count", type=int, default=5)
    dial = sub.add_parser("call"); dial.add_argument("--to"); dial.add_argument("--ring", type=float, default=45); dial.add_argument("--hold", type=float, default=15)
    take = sub.add_parser("answer"); take.add_argument("--wait", type=float, default=60); take.add_argument("--hold", type=float, default=15)
    for command in (send, picture, dial):
        command.add_argument("--audible", action="store_true", help="allow the handset to sound")
    dial.add_argument("--handset-off", action="store_true",
                      help="the caller has just switched the handset off (it cannot sound, nor be read over the cable) after "
                           "checking it Silent itself (journey poweroff_unreachable)")
    options = parser.parse_args()
    # Nothing that reaches the handset is sent while it would sound, unless --audible allows it.
    if options.command in ("call", "send-text", "send-picture") and not options.audible and not getattr(options, "handset_off", False):
        if not phone_quiet("call" if options.command == "call" else "text"):
            sys.exit("refused: the handset would sound (ringer mode not Silent and its sound on); silence it first")
    if options.command == "start":
        start(); print("running"); return 0
    browser = session()
    if options.command == "status":
        print("signed in" if signed_in(browser) else "NOT signed in"); return 0
    if options.command == "send-text":
        if len(options.text) > 300 or "\n" in options.text:
            sys.exit("refused: one short line only")
        print(send_text(browser, checked(options.to or own_number()), options.text)); return 0
    if options.command == "send-picture":
        print(send_picture(browser, checked(options.to or own_number()))); return 0
    if options.command == "last-texts":
        for line in last_texts(browser, checked(options.source or own_number()), options.count):
            print(line)
        return 0
    for name in ("ring", "hold", "wait"):
        if not 0 < getattr(options, name, 1) <= MAX_SECONDS:
            sys.exit("refused: --%s must be 1..%d seconds" % (name, MAX_SECONDS))
    if options.command == "call":
        result = call(browser, checked(options.to or own_number()), options.ring, options.hold)
    else:
        result = answer(browser, options.wait, options.hold)
    print(json.dumps(result)); return 0 if result.get("result") == "connected" else 1


if __name__ == "__main__":
    sys.exit(main())
