#!/usr/bin/env bash
# Host test of ims-run's name lookups (dnsproxyd, netd's protocol as bionic's android_getaddrinfo_proxy speaks it): a
# root of its own in a user namespace, a daemon that only sleeps, and a client that sends what bionic sends and reads
# the answer as bionic does. Names that need no network (localhost, numeric addresses), a name that cannot exist
# (.invalid: no address, whichever error the resolver gives), a request it does not know, and a client that sends
# nothing (dropped, the next one still answered).
# Not covered: stock bionic itself (on the phone: epdg_wod finds the carrier's gateway), lookups through Wi-Fi only.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d); trap 'kill %1 2>/dev/null || true; rm -rf "${work:?}"' EXIT
fails=0
cc -O2 -Wall -Wextra -Werror -o "$work/ims-run" "$here/../ims/ims-run.c" "$here/../ims/ipsec-join.c"
printf '#include <unistd.h>\nint main(void) { for (;;) pause(); }\n' | cc -O2 -static -o "$work/sleeper" -x c -
root=$work/root
mkdir -p "$root/dev/socket" "$root/bench" "$root/bin"
cp "$work/sleeper" "$root/bin/sleeper"
unshare -r "$work/ims-run" "$root" /bin/sleeper >"$work/out" 2>&1 &
for _ in $(seq 50); do [ -S "$root/dev/socket/dnsproxyd" ] && break; sleep 0.1; done

python3 - "$root/dev/socket/dnsproxyd" <<'E' || fails=$((fails + 1))
import socket, struct, sys, time
path = sys.argv[1]
fails = 0
def check(name, ok, detail=""):
    global fails
    print(("ok    " if ok else "FAIL  ") + name + ("" if ok else ": " + detail))
    fails += 0 if ok else 1

def ask(req):  # bionic: the request with its NUL, then the code (3 digits and NUL)
    s = socket.socket(socket.AF_UNIX); s.settimeout(10); s.connect(path); s.sendall(req.encode() + b"\0")
    f = s.makefile("rb")
    code = f.read(4)
    if code != b"222\0":
        return code, struct.unpack("<i", f.read(4))[0]
    out = []
    while True:
        more, = struct.unpack(">I", f.read(4))
        if not more:
            return code, out
        flags, fam, st, proto, alen = struct.unpack(">5I", f.read(20))
        addr = f.read(alen)
        clen, = struct.unpack(">I", f.read(4))
        f.read(clen)
        out.append((fam, st, addr))

def addrs(res):
    r = set()
    for fam, st, a in res:
        if fam == socket.AF_INET: r.add(socket.inet_ntop(fam, a[4:8]))
        elif fam == socket.AF_INET6: r.add(socket.inet_ntop(fam, a[8:24]))
    return r

# getaddrinfo HOST SERVICE FLAGS FAMILY SOCKTYPE PROTOCOL NETID, "^" for none, -1 without hints (bionic's format)
code, res = ask("getaddrinfo 192.0.2.7 ^ 4 2 1 0 0")              # AI_NUMERICHOST, AF_INET, SOCK_STREAM
check("numeric IPv4", code == b"222\0" and addrs(res) == {"192.0.2.7"}, repr((code, res)))
check("numeric IPv4: one entry, stream", code == b"222\0" and len(res) == 1 and res[0][1] == 1, repr(res))
code, res = ask("getaddrinfo 2001:db8::7 500 12 10 2 17 0")       # NUMERICHOST|NUMERICSERV, AF_INET6, DGRAM, UDP
check("numeric IPv6 with a port", code == b"222\0" and addrs(res) == {"2001:db8::7"}
      and struct.unpack(">H", res[0][2][2:4])[0] == 500, repr((code, res)))
code, res = ask("getaddrinfo localhost ^ -1 -1 -1 -1 0")
check("localhost without hints", code == b"222\0" and addrs(res) & {"127.0.0.1", "::1"}, repr((code, res)))
code, err = ask("getaddrinfo 192.0.2.7 ^ 4 99 0 0 0")              # unknown family
check("unknown family: bionic's EAI_FAMILY", code == b"401\0" and err == 5, repr((code, err)))
code, err = ask("getaddrinfo no-such-host.invalid ^ 0 0 1 0 0")
check("a name that cannot exist: no address", code == b"401\0" and err in (2, 7, 8), repr((code, err)))
code, err = ask("gethostbyname 0 localhost 2")
check("another request: refused", code == b"500\0", repr((code, err)))
silent = socket.socket(socket.AF_UNIX); silent.connect(path)      # sends nothing: dropped after 5 s
t = time.monotonic()
code, res = ask("getaddrinfo 192.0.2.8 ^ 4 2 1 0 0")
check("answered after a silent client", code == b"222\0" and addrs(res) == {"192.0.2.8"}, repr((code, res)))
check("the silent client held it at most 6 s", time.monotonic() - t < 6.5, str(time.monotonic() - t))
silent.close()
sys.exit(1 if fails else 0)
E
grep -q "dnsproxyd" "$work/out" && { echo "FAIL  ims-run reported: $(cat "$work/out")"; fails=$((fails + 1)); }
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
