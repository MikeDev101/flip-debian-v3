"""T-Mobile US's voicemail service (docs/telephony/visual-voicemail.md), which took the place of its CVVM mailboxes: JSON over
HTTPS, logged in to with the SIM (GBA, as the call settings: flip-ut, whose connection and keys this uses). Written from
https://github.com/chenxiaolong/tmovvm/blob/master/PROTOCOL.md and from the server's answers to this phone.

Mailbox is the server. Kept is what the phone has of it: the sounds, what is shown (the files "state" and "list", as vvmd's
mailbox side writes them, flip-service.c), and what the server has not been told yet. Its files belong to the interface's
user, and are only ever touched with that user's rights."""
import base64
import binascii
import contextlib
from datetime import datetime
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import urllib.parse

HOST = "wsg.t-mobile.com"
BASE = "/phone20/mStoreRelay/oemclient/nms/v1/ums/"
VOICEMAILS = "/folders/27a29814-dd8f-43ee-b768-19af98bf1d07"
SECURITY = bytes.fromhex("010001002F")      # the key is for this whatever cipher the connection has
LARGEST = 8 << 20                           # a voicemail of some minutes is below 1 MiB
MOST = 100                                  # what the interface shows; the service keeps 45


class Offline(RuntimeError):
    """The service was not reached, or could not answer now."""


class Unanswered(Offline):
    """It was reached, but did not give what was asked for."""


class Refused(RuntimeError):
    """The service does not accept this SIM's login."""


class Off(RuntimeError):
    """The service has no visual voicemail for this line (now)."""


def call_settings():
    """flip-ut as a module: the connection, the key server and the login's key are the same here."""
    path = os.environ.get("FLIP_UT", str(Path(__file__).resolve().parents[2] / "sbin/flip-ut"))
    loader = importlib.machinery.SourceFileLoader("flip_ut", path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("flip_ut", loader))
    loader.exec_module(module)
    module.RUN, module.LARGEST = Path(os.environ.get("FLIP_VVM_KEYS", "/run/flip-vvm")), LARGEST
    return module


def own_number():
    """This line's number, which the service's addresses hold: tel:+1..."""
    told = subprocess.run([os.environ.get("FLIP_VVM_MMCLI", "mmcli"), "-m", "any", "-K"], capture_output=True, text=True).stdout
    found = re.search(r"own-numbers\.value\S*\s*:\s*\+?1?(\d{10})\s*$", told, re.M)
    if not found:
        raise Offline("own number not known")
    return "tel:+1" + found[1]


def attributes(thing):
    return {str(a.get("name", "")).lower(): str((a.get("value") or [""])[0]) for a in thing["attributes"]["attribute"]}


class Mailbox:
    def __init__(self):
        self.ut = call_settings()
        self.line = own_number()
        try:
            self.net = self.ut.guarded(lambda: self.ut.Network({**self.ut.settings(), "root": f"https://{HOST}/"}))
        except self.ut.Refused as error:
            raise Offline(str(error)) from error

    def login(self, header, method, uri, anew):
        gba, held = self.ut.ut_gba, self.net.keys(anew)
        key = gba.ks_naf(bytes.fromhex(held["ks"]), bytes.fromhex(held["rand"]), self.net.identity.impi, HOST, SECURITY)
        return gba.digest(gba.challenge(header), held["btid"], base64.b64encode(key), method, uri)[0]

    def ask(self, method, what, document=None):
        """(headers, body) of a good answer. The address is sent quoted, but logged in for as it reads."""
        wire = BASE + urllib.parse.quote(self.line, safe="") + what
        body = b"" if document is None else json.dumps(document, separators=(",", ":")).encode()
        headers = {"User-Agent": "3gpp-gba", "Accept": "*/*", **({"Content-Type": "application/json"} if body else {})}

        def exchange():
            for attempt in range(3):                # asked, with the key held, with a new key
                status, given, data = self.net.once(method, wire, body, headers)
                if status != 401 or attempt == 2:
                    return status, given, data
                headers["Authorization"] = self.login(given.get("WWW-Authenticate"), method, urllib.parse.unquote(wire), attempt == 1)
        try:
            status, given, data = self.ut.guarded(exchange)
        except (self.ut.Refused, KeyError, ValueError) as error:
            raise Offline(f"{type(error).__name__}: {error}") from error
        if status in (401, 403):
            raise Refused(f"{method}: {status}")
        if status // 100 != 2:
            raise Unanswered(f"{method}: {status}")
        if len(data) > LARGEST:
            raise Unanswered("answer too large")
        return given, data

    def url(self, what):
        return f"https://{HOST}{BASE}{urllib.parse.quote(self.line, safe='')}{what}"

    def is_on(self):
        try:
            return attributes(json.loads(self.ask("GET", "/vvmserviceProfile")[1])["vvmserviceProfile"]).get("vvmon", "").lower() == "true"
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise Offline("profile not understood") from error

    def turn_on(self):
        if not self.is_on():
            self.ask("PUT", "/vvmserviceProfile", {"vvmserviceProfile": {"attributes": {"attribute": [{"name": "vvmon", "value": ["true"]}]}}})
            if not self.is_on():
                raise Off()

    def voicemails(self):
        """{path: voicemail}, all pages. An empty folder is answered with nothing at all."""
        criteria = {"maxEntries": 50, "searchScope": {"resourceURL": self.url(VOICEMAILS)},
                    "searchCriteria": {"operator": "Not", "criterion": [{"type": "PurgedObject", "value": ""}]},
                    "sortCriteria": {"criterion": [{"type": "Date", "order": "Descending"}]}}
        found = {}
        for _ in range(20):
            data = self.ask("POST", "/objects/operations/search", {"selectionCriteria": criteria})[1]
            try:
                page = json.loads(data)["objectList"] if data.strip() else {}
                for thing in page.get("object") or []:
                    voicemail = self.voicemail(thing)
                    if voicemail:
                        found[voicemail["path"]] = voicemail
                cursor = page.get("cursor")
            except (KeyError, TypeError, ValueError, AttributeError) as error:
                raise Offline("list not understood") from error
            if not cursor or cursor == criteria.get("fromCursor"):
                return found
            criteria["fromCursor"] = cursor
        raise Offline("list does not end")

    @staticmethod
    def voicemail(thing):
        """None: not a voicemail (a fax)."""
        path = lambda url: re.fullmatch(r".*/objects/([^?#]+)", url)[1]
        about = attributes(thing)
        sounds = [part for part in thing.get("payloadPart") or [] if str(part.get("contentType", "")).lower().startswith("audio/")]
        if not sounds:
            return None
        caller = re.sub(r"^tel:|[@;].*$", "", about.get("from") or about.get("return-number") or "")
        if re.fullmatch(r"1\d{10}", caller):
            caller = "+" + caller
        return {"path": path(thing["resourceURL"]), "sound": path(sounds[0]["href"]),
                "when": int(datetime.fromisoformat(about["date"].replace("Z", "+00:00")).timestamp()),
                "caller": caller if re.fullmatch(r"\+?[0-9*#]{2,20}", caller) else "",
                "seconds": int(float(about.get("content-duration") or 0)),
                "heard": "\\Seen" in ((thing.get("flags") or {}).get("flag") or [])}

    def sound(self, voicemail):
        headers, data = self.ask("GET", "/objects/" + voicemail["sound"])
        if (headers.get("Content-Transfer-Encoding") or "").lower() == "base64" or not data.startswith((b"#!AMR", b"RIFF")):
            try:
                data = base64.b64decode(b"".join(data.split()), validate=True)
            except binascii.Error as error:
                raise Unanswered("sound not understood") from error
        if not data.startswith((b"#!AMR", b"RIFF")):
            raise Unanswered("sound not understood")
        return data

    def tell(self, paths, delete):
        """Deletes them, or marks them heard. What the service did not do shows in the next list."""
        objects = {"objectReference": [{"resourceURL": self.url("/objects/" + path)} for path in paths]}
        if delete:
            self.ask("DELETE", "/objects/operations/bulkDelete", {"bulkDelete": {"objects": objects}})
        else:
            self.ask("POST", "/objects/operations/bulkUpdate",
                     {"bulkUpdate": {"objects": objects, "operation": "AddFlag", "flags": {"flag": ["\\Seen"]}}})


def identifier(path):
    return hashlib.sha1(path.encode()).hexdigest()


class Kept:
    """What the phone has of one SIM's mailbox. Use within changing(), which holds the lock and saves."""
    def __init__(self, root, sim, lock):
        self.folder, self.home, self.lock = root, root / "mstore" / sim, lock

    @contextlib.contextmanager
    def person(self):
        """The interface's user's rights: a link it could place here leads root nowhere."""
        if os.geteuid():
            yield
            return
        user = pwd.getpwnam("flip-ui")
        os.setegid(user.pw_gid)
        os.seteuid(user.pw_uid)
        try:
            yield
        finally:
            os.seteuid(0)
            os.setegid(0)

    def write(self, path, data):
        temporary = path.with_name(f".{path.name}.new")
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)

    def is_on(self):
        with self.person():
            return (self.home / "mailbox.json").exists()

    @contextlib.contextmanager
    def changing(self, busy=False, create=False):
        """The kept mailbox, saved and shown after the block; None when it is not on (any more)."""
        with self.lock(), self.person():
            try:
                box = json.loads((self.home / "mailbox.json").read_text())
            except FileNotFoundError:
                box = {"state": "waiting", "announced": False, "tries": 0, "items": {}, "heard": [], "deleted": []} if create else None
            except ValueError:                      # damaged: the service still has it all
                box = {"state": "offline", "announced": False, "tries": 0, "items": {}, "heard": [], "deleted": []}
            yield box
            if box is None:
                return
            self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.write(self.home / "mailbox.json", json.dumps(box).encode())
            wanted = {item["file"] for item in box["items"].values()} | {"mailbox.json"}
            for file in self.home.iterdir():
                if file.name not in wanted:
                    file.unlink()
            newest = sorted(box["items"].items(), key=lambda pair: (-pair[1]["when"], pair[0]))[:MOST]
            self.write(self.folder / "list", "".join(
                f"{identifier(path)}\t{v['when']}\t{int(v['heard'])}\t{v['seconds']}\t{v['caller']}\t{self.home / v['file'] if v['file'] else ''}\n"
                for path, v in newest).encode())
            self.write(self.folder / "state", (box["state"] + (" new" if box["announced"] else "") + (" busy" if busy else "") + "\n").encode())

    def forget(self):
        with self.lock(), self.person():
            for file in self.home.iterdir() if self.home.exists() else ():
                file.unlink()
            if self.home.exists():
                self.home.rmdir()
            hide(self.folder)

    def mark(self, wanted, delete):
        """The person deleted or heard one: here at once, there by the next sync. False: there is none such."""
        with self.changing() as box:
            path = next((path for path in box["items"] if identifier(path) == wanted), None) if box else None
            if path is None:
                return False
            if delete:
                del box["items"][path]
                box["deleted"].append(path)
            elif not box["items"][path]["heard"]:
                box["items"][path]["heard"] = True
                box["heard"].append(path)
            return True

    def sync(self, connect=Mailbox):
        """Tells the service what is waiting, then takes over what it has. False: to be tried again later."""
        with self.changing(busy=True) as box:
            if box is None:
                return True
            deleted, heard = list(box["deleted"]), list(box["heard"])
        state, failure, complete = "ready", None, True
        try:
            mailbox = connect()
            if deleted:
                mailbox.tell(deleted, True)
            if heard:
                mailbox.tell(heard, False)
            there = mailbox.voicemails()
            with self.changing(busy=True) as box:
                if box is None:
                    return True
                box["deleted"] = [p for p in box["deleted"] if p not in deleted or p in there]
                box["heard"] = [p for p in box["heard"] if p in there and not there[p]["heard"]]
                box["items"] = {p: {**v, **there[p], "heard": there[p]["heard"] or p in box["heard"]}
                                for p, v in box["items"].items() if p in there}
                missing = [p for p in there if p not in box["deleted"] and not box["items"].get(p, {}).get("file")]
            for path in missing:
                try:
                    data = mailbox.sound(there[path])
                except Unanswered as error:             # this one only: listed without its sound, asked for again later
                    data, failure, complete = b"", error, False
                with self.changing(busy=True) as box:
                    if box is None:
                        return True
                    if path in box["deleted"]:
                        continue
                    name = identifier(path) + (".wav" if data.startswith(b"RIFF") else ".amr") if data else ""
                    if name:
                        self.write(self.home / name, data)
                    box["items"][path] = {**there[path], "heard": there[path]["heard"] or path in box["heard"], "file": name}
        except Offline as error:
            state, failure, complete = "offline", error, False
        except Refused as error:
            state, failure = "refused", error
            with contextlib.suppress(Offline, Refused):
                if not mailbox.is_on():
                    state = "unavailable"
        with self.changing() as box:
            if box is None:
                return True
            box["state"] = state
            box["tries"] = 0 if complete else box["tries"] + 1
            box["announced"] = box["announced"] and state != "ready"
            self.tries = box["tries"]
        if failure:
            print(f"Visual voicemail {state}: {failure}", flush=True)       # the step and a status, never a number
        return complete


def hide(folder):
    for name in ("state", "list"):
        (folder / name).unlink(missing_ok=True)
