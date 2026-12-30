"""The call settings document of the network (simservs: 3GPP TS 24.604, 24.615, 24.623; rules: RFC 4745).

The carrier's own rules live in the same document: the voicemail is often a forwarding rule, with conditions of its own.
So a change edits the element that was read, touches only the rule of that setting, and leaves everything else as the
network sent it."""
import re
import xml.dom.minidom
from xml.parsers.expat import ExpatError

SS = "http://uri.etsi.org/ngn/params/xml/simservs/xcap"
CP = "urn:ietf:params:xml:ns:common-policy"
XMLNS = "http://www.w3.org/2000/xmlns/"
UNCONDITIONAL, BUSY, NO_ANSWER, UNREACHABLE, ALL, ALL_CONDITIONAL = range(6)      # 27.007 +CCFC <reason>
CONDITIONS = {UNCONDITIONAL: None, BUSY: "busy", NO_ANSWER: "no-answer", UNREACHABLE: "not-reachable"}
NAMES = {UNCONDITIONAL: "CFU", BUSY: "CFB", NO_ANSWER: "CFNRy", UNREACHABLE: "CFNRc"}
GROUPS = {ALL: (0, 1, 2, 3), ALL_CONDITIONAL: (1, 2, 3)}
DISABLE, ENABLE, REGISTER, ERASE = 0, 1, 3, 4             # +CCFC <mode>


class DocumentError(Exception):
    pass


def children(node, name=None):
    return [c for c in node.childNodes if c.nodeType == c.ELEMENT_NODE and name in (None, c.localName)]


def child(node, name):
    return next(iter(children(node, name)), None)


def content(node):
    return "".join(c.data for c in node.childNodes if c.nodeType in (c.TEXT_NODE, c.CDATA_SECTION_NODE)).strip() if node else ""


def number_of(uri):
    """The number in a tel: or sip: name; "" when it holds none (a mailbox's name, say)."""
    match = re.match(r"(?:(?:tel|sips?):)?(\+?[0-9().\-]+)(?=[;@:?]|$)", uri.strip(), re.IGNORECASE | re.ASCII)
    digits = re.sub(r"[().\-]", "", match[1]) if match else ""
    return digits if re.search(r"\d", digits) and len(digits) <= 40 else ""


def same_number(one, other):
    """The network may keep a number with or without its country."""
    one, other = sorted((one.lstrip("+"), other.lstrip("+")), key=len)
    return one == other or len(one) >= 7 and other.endswith(one)


def uri_of(number, domain):
    """As stock names it: a number without its country is the home network's to read."""
    return "tel:" + number if number.startswith("+") else f"tel:{number};phone-context={domain}"


def named(data):
    """T-Mobile US sends a service as it stands in its document, whose first line declared the names: "cp:" is used without
    being declared. RFC 4825 allows that (7.10); a parser does not. The standards' own two are filled in, any other is refused.
    (the text, what was filled in: it is taken out again before a change is sent)"""
    start = re.search(rb"<[A-Za-z_][^\s/>]*", data)
    if not start:
        return data, []
    missing = [b' xmlns:%s="%s"' % (prefix, space.encode()) for prefix, space in ((b"cp", CP), (b"ss", SS))
               if re.search(rb"</?%s:" % prefix, data) and b"xmlns:%s=" % prefix not in data]
    if b":" not in start[0] and not re.search(rb"\sxmlns\s*=", data[start.end():data.find(b">", start.end()) + 1]):
        missing.append(b' xmlns="%s"' % SS.encode())
    return data[:start.end()] + b"".join(missing) + data[start.end():], missing


class Service:
    """One service's element (communication-diversion, communication-waiting, ...) as the network sent it."""
    def __init__(self, data, name):
        if len(data) > 1 << 18 or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            raise DocumentError("settings not understood")
        text, self.filled_in = named(data)
        try:
            root = xml.dom.minidom.parseString(text).documentElement
        except (ExpatError, ValueError) as e:
            raise DocumentError("settings not understood") from e
        self.element = root if root.localName == name else child(root, name)   # asked for alone, or with the others
        if self.element is None:
            raise DocumentError("service not in the settings")
        for node in (root, self.element):          # a node written alone brings the names it uses along
            for key, declared in list(node.attributes.items()):
                if key.startswith("xmlns") and not self.element.hasAttribute(key):
                    self.element.setAttributeNS(XMLNS, key, declared)

    @property
    def active(self):
        return self.element.getAttribute("active").strip().lower() not in ("false", "0")          # the schema's default is true

    def xml(self):
        """As it is sent: with the names the network wrote, no more (stock declares none to T-Mobile US either)."""
        text = self.element.toxml().encode("utf-8")
        for name in self.filled_in:
            text = text.replace(name, b"", 1)
        return text


class Diversion(Service):
    def __init__(self, data, domain=""):
        super().__init__(data, "communication-diversion")
        self.domain = domain
        self.ruleset = child(self.element, "ruleset")

    def make(self, parent, name, space, value=None, before=None):
        """A new element, named with the prefix its namespace has where it goes."""
        prefix = self.prefix(parent, space)
        node = self.element.ownerDocument.createElementNS(space, f"{prefix}:{name}" if prefix else name)
        if value is not None:
            node.appendChild(self.element.ownerDocument.createTextNode(value))
        parent.insertBefore(node, before)
        return node

    def prefix(self, node, space):
        nearer = set()                              # a name declared again nearer hides the outer one
        while node is not None and node.nodeType == node.ELEMENT_NODE:
            for key, declared in node.attributes.items():
                if key == "xmlns" or key.startswith("xmlns:"):
                    if declared == space and key not in nearer:
                        return key[6:]
                    nearer.add(key)
            node = node.parentNode
        prefix = "cp" if space == CP else "ss"
        self.element.setAttributeNS(XMLNS, "xmlns:" + prefix, space)
        return prefix

    def reason(self, rule):
        """Which of the four settings this rule is, or None: it has conditions of its own and is the carrier's."""
        conditions = child(rule, "conditions")
        kinds = [c.localName for c in (children(conditions) if conditions else ())
                 if c.localName != "rule-deactivated" and not (c.localName == "media" and content(c) == "audio")]
        return next((reason for reason, name in CONDITIONS.items() if kinds == ([name] if name else [])), None)

    def rules(self):
        return children(self.ruleset, "rule") if self.ruleset else []

    @staticmethod
    def deactivated(rule):
        conditions = child(rule, "conditions")
        return bool(conditions and child(conditions, "rule-deactivated"))

    @staticmethod
    def target(rule):
        actions = child(rule, "actions")
        forward = child(actions, "forward-to") if actions else None
        return child(forward, "target") if forward else None

    def rule(self, reason):
        """Its rule; one that is on, when there are several."""
        found = [r for r in self.rules() if self.reason(r) == reason and self.target(r)]
        return next((r for r in found if not self.deactivated(r)), found[0] if found else None)

    def timers(self):
        """Where this carrier keeps how long to let it ring: beside the rules, or within one."""
        holders = [self.element, *filter(None, (child(r, "actions") for r in self.rules()))]
        return [timer for holder in holders for timer in children(holder, "NoReplyTimer")]

    def seconds(self):
        text = next(filter(None, map(content, self.timers())), "")
        return int(text) if re.fullmatch(r"\d{1,3}", text, re.ASCII) else 0

    def status(self, reason):
        """(on, number, seconds)"""
        rule = self.rule(reason)
        if rule is None:
            return False, "", 0
        target = content(self.target(rule))
        return (self.active and not self.deactivated(rule) and bool(target), number_of(target),
                self.seconds() if reason == NO_ANSWER else 0)

    def switch(self, rule, on):
        conditions = child(rule, "conditions")
        if conditions is None:
            conditions = self.make(rule, "conditions", CP, before=next(iter(children(rule)), None))
        for off in children(conditions, "rule-deactivated"):
            conditions.removeChild(off)
        if not on:
            self.make(conditions, "rule-deactivated", SS, before=next(iter(children(conditions)), None))

    def change(self, action, reason, number="", seconds=0):
        """As +CCFC. False: nothing had to change. DocumentError: it cannot be done."""
        before = self.xml()
        for one in GROUPS.get(reason, (reason,)):
            self.change_one(action, one, number, seconds)
        return self.xml() != before

    def change_one(self, action, reason, number, seconds):
        rule = self.rule(reason)
        same = [r for r in self.rules() if self.reason(r) == reason]
        if action in (DISABLE, ERASE):
            for r in same:
                if not self.deactivated(r):
                    self.switch(r, False)
                if action == ERASE and self.target(r):  # as stock: the rule stays, without its number
                    self.fill(self.target(r), "")
            return
        if action == ENABLE and not number and (rule is None or not content(self.target(rule))):
            raise DocumentError("no number to forward to")
        if not self.active:                         # turning the service on must not bring other rules back with it
            for r in self.rules():
                if r not in same and not self.deactivated(r):
                    self.switch(r, False)
        self.element.setAttribute("active", "true")
        if self.ruleset is None:
            self.ruleset = self.make(self.element, "ruleset", CP)
        if rule is None:
            rule = self.make(self.ruleset, "rule", CP)
            rule.setAttribute("id", self.free_id(NAMES[reason]))
            conditions = self.make(rule, "conditions", CP)
            if CONDITIONS[reason]:
                self.make(conditions, CONDITIONS[reason], SS)
            forward = self.make(self.make(rule, "actions", CP), "forward-to", SS)
            self.make(forward, "target", SS)
        for r in same:
            if r is not rule and not self.deactivated(r):
                self.switch(r, False)
        if self.deactivated(rule):
            self.switch(rule, True)
        target = self.target(rule)
        if number and number_of(content(target)) != number:
            self.fill(target, uri_of(number, self.domain))
        if seconds and reason == NO_ANSWER:         # as stock: only a carrier that has one is told (T-Mobile US has none)
            for timer in self.timers():
                if content(timer) != str(seconds):
                    self.fill(timer, str(seconds))

    def fill(self, node, text):
        while node.firstChild:
            node.removeChild(node.firstChild)
        if text:
            node.appendChild(self.element.ownerDocument.createTextNode(text))

    def free_id(self, name):
        taken = {r.getAttribute("id") for r in self.rules()}
        return next(i for i in [name] + [f"{name}{n}" for n in range(2, 100)] if i not in taken)
