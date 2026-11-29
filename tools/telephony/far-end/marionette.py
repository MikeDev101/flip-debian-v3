import json, socket, base64, sys, time
class Marionette:
    def __init__(self, port=2829):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=60); self.id = 0; self._read()
    def _read(self):
        n = b""
        while not n.endswith(b":"): n += self.s.recv(1)
        size = int(n[:-1]); data = b""
        while len(data) < size: data += self.s.recv(size - len(data))
        return json.loads(data)
    def cmd(self, name, params=None):
        self.id += 1; body = json.dumps([0, self.id, name, params or {}]).encode()
        self.s.sendall(str(len(body)).encode() + b":" + body)
        while True:
            reply = self._read()
            if reply[0] == 1 and reply[1] == self.id:
                if reply[2]: raise RuntimeError("%s: %s" % (name, reply[2].get("message", reply[2])))
                return reply[3]
    def js(self, script, *args):
        return self.cmd("WebDriver:ExecuteScript", {"script": script, "args": list(args)}).get("value")
    def go(self, url): self.cmd("WebDriver:Navigate", {"url": url})
    def shot(self, path):
        open(path, "wb").write(base64.b64decode(self.cmd("WebDriver:TakeScreenshot", {"full": False})["value"]))
