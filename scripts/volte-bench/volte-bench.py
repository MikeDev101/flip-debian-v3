#!/usr/bin/env python3
"""Run the stock Vortex V3 VoLTE daemons on a PC, with no phone and no network.

The 32-bit ARM daemons run under qemu-arm with the stock bionic in a bubblewrap sandbox (own network namespace
with no way out).
shim.c records everything they exchange. The /dev/ccci_* ports are sockets served here: messages are recorded, and
--reply can answer them.

  volte-bench.py --stock artifacts/vortex-v3-volte/stock --out RUN_DIR [--seconds 8] [--reply rules.json] [DAEMON ...]

RUN_DIR gets trace (socket and port traffic, hex), log (the daemons' Android log), sip (what reached the stand-in
P-CSCF at 10.45.0.2 and fd45::2, and its answers), ike (what reached the stand-in ePDG,
epdg.py at 192.168.50.1, and how it answered), network.pcap (what crossed the links to both),
xfrm-phone and xfrm-network (the IPsec state of each side at the end), data (the daemons' /data) and status.json.
Rules: [{"port": "ccci_imsm", "match": "<hex prefix>", "send": ["<hex>", ...]}]; "match": "" fires when the port opens;
"??" in it stands for any byte (the daemons leave some header bytes uninitialised).
"len" (optional) also requires that message length. "wait": ["ccci_woa", "<hex prefix>"] (optional) holds the answer
back until a message like that has come in, as the modem does when one port depends on another.
"""
import argparse, json, os, pathlib, selectors, shutil, socket, subprocess, sys, tempfile, time

DAEMONS = {  # name: control sockets that init creates for it (stock vendor/etc/init/init.volte_*.rc)
    'volte_stack': ['volte_stack'],
    'volte_ua': ['volte_ua'],
    'volte_imcb': ['volte_imsa1', 'volte_imsa2', 'volte_ut'],
    'volte_imsm_93': [],
    # Wi-Fi calling (init.wod.rc, init.wfca.rc); only run when named. epdg_wod starts starter and charon itself.
    'epdg_wod': ['wod_action', 'wod_sim'],
    'wfca': ['wfca', 'wfca_rds'],
    'starter': [],  # starts charon, the IKE daemon, on its own
}
ARGS = {'starter': ['--daemon', 'charon']}  # as epdg_wod runs it
DEFAULT = ['volte_stack', 'volte_ua', 'volte_imcb', 'volte_imsm_93']
HELPERS = ['stroke', 'charon']  # programs epdg_wod runs
PORTS = ['ccci_imsv', 'ccci_imsc', 'ccci_imsa', 'ccci_imsdc', 'ccci_imsem', 'ccci_imsm', 'ccci_woa', 'ccci_mdx_sta']
PROPS = {'ro.vendor.md_prop_ver': '1', 'ro.build.type': 'user', 'ro.crypto.state': 'unencrypted',
         'ro.vendor.num_md_protocol': '2', 'persist.vendor.ims_support': '1', 'persist.vendor.volte_support': '1',
         'persist.vendor.mims_support': '2', 'ro.vendor.md_mims_support': '2', 'persist.vendor.mtk_wfc_support': '1',
         'vendor.service.nvram_init': 'Ready', 'vendor.volte_md_status': 'ready'}
CCCI_VERSION = '6\n'  # vendor 4.14 kernel: ccci_port_ver in ccci_util_lib_sys.c
# The mobile data interface the modem would bring up, and the stand-in P-CSCF (sip_registrar.py) behind it.
UE, PCSCF = ('10.45.0.3', 'fd45::3'), ('10.45.0.2', 'fd45::2')
# The Wi-Fi interface, and the address the test network's ePDG name resolves to (epdg.py answers there).
WIFI, EPDG = '192.168.50.2', '192.168.50.1'
EPDG_NAME = 'epdg.epc.mnc001.mcc001.pub.3gppnetwork.org'
# Two network namespaces joined by veth pairs: the daemons get the phone's interfaces, the stand-in servers run at the
# other end, so traffic between them crosses a link as it would outside the phone (routes, IPsec and all).
NET_SETUP = r'''
set -e
iface=$1 out=$2 certs=$3 tool=$4 security=$5; shift 5
ip link set lo up
unshare -n sleep infinity & net=$!
while [ "$(readlink /proc/$net/ns/net)" = "$(readlink /proc/self/ns/net)" ]; do sleep 0.05; done
far() { nsenter -t $net -n "$@"; }
ip link add $iface type veth peer name lte netns $net
ip link add wlan0 address 02:00:00:00:00:01 type veth peer name wifi netns $net
for i in lo lte wifi; do far ip link set $i up; done
for i in $iface wlan0; do ip link set $i up; done
''' + '\n'.join(
    [f'ip addr add {a}/{64 if ":" in a else 24} dev $iface {"nodad" if ":" in a else ""}' for a in UE]
    + [f'far ip addr add {a}/{64 if ":" in a else 24} dev lte {"nodad" if ":" in a else ""}' for a in PCSCF]
    + [f'ip addr add {WIFI}/24 dev wlan0', f'far ip addr add {EPDG}/24 dev wifi',
       'far ip route add 10.45.1.0/24 dev wifi', 'far ip route add fd45:1::/64 dev wifi']) + r'''  # the inner addresses of epdg.py
far tcpdump -q -Z root -i any -U -w "$out/network.pcap" 2>/dev/null &
far python3 -I "$tool/sip_registrar.py" "$out/sip" "$security" ''' + ' '.join(PCSCF) + r''' & sip=$!
far python3 -I "$tool/epdg.py" "$out/ike" ''' + EPDG + r''' "$certs" & epdg=$!
"$@" && status=0 || status=$?
for p in $sip $epdg; do kill -0 $p 2>/dev/null || { echo "a stand-in server stopped" >&2; status=1; }; done
far ip -s xfrm state > "$out/xfrm-network"; ip -s xfrm state > "$out/xfrm-phone"; ip xfrm policy >> "$out/xfrm-phone"
exit $status
'''
HERE = pathlib.Path(__file__).resolve().parent


def matches(rule, msg):
    want = [rule[i:i + 2] for i in range(0, len(rule), 2)]
    return not msg if not want else len(msg) >= len(want) and all(w in ('??', f'{b:02x}') for w, b in zip(want, msg))


def build_root(stock, root):
    for d in ('system/bin', 'system/lib', 'vendor/bin', 'vendor/lib'):
        (root / d).mkdir(parents=True)
    apex = stock / 'system/system/apex'
    for src in (stock / 'system/system/lib', apex / 'com.android.vndk.current/lib',
                apex / 'com.android.runtime/lib/bionic'):
        for f in src.glob('*.so'):
            shutil.copy(f, root / 'system/lib')
    for f in (stock / 'vendor/lib').glob('*.so'):
        shutil.copy(f, root / 'vendor/lib')
    shutil.copytree(stock / 'vendor/etc/ipsec', root / 'vendor/etc/ipsec')
    (root / 'certs').mkdir()
    subprocess.run([sys.executable, '-I', HERE / 'epdg.py', '--certificates', root / 'certs',
                    root / 'vendor/etc/ipsec/ipsec.d/cacerts/volte-bench.der'], check=True)
    for name in [*DAEMONS, *HELPERS]:
        shutil.copy(stock / 'vendor/bin' / name, root / 'vendor/bin')
        (root / 'vendor/bin' / name).chmod(0o755)
    (root / 'system/etc').mkdir()
    (root / 'system/etc/hosts').write_text(f'127.0.0.1 localhost\n{EPDG} {EPDG_NAME}\n')
    linker = root / 'system/bin/linker'
    shutil.copy(stock / 'system/system/bin/bootstrap/linker', linker)
    linker.chmod(0o755)
    subprocess.run(['arm-linux-gnueabihf-gcc', '-marm', '-march=armv7-a', '-mfpu=vfpv3-d16', '-mfloat-abi=softfp',
                    '-O2', '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-fPIC', '-shared', '-nostdlib',
                    '-Wl,-soname,libbench.so', '-Wl,--hash-style=both', '-o', root / 'system/lib/libbench.so',
                    HERE / 'shim.c'], check=True)


def outside(args):
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        sys.exit(f'{out} is not empty')
    (out / 'data/vendor/ipsec/wo').mkdir(parents=True)  # as init.wod.rc does
    (out / 'data/vendor/ipsec/wo_apn.conf').touch()  # epdg_wod creates it; starter needs it
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        build_root(args.stock.resolve(), root)
        # Root of an unprivileged namespace: CAP_NET_ADMIN covers only the sandbox's own network, where volte_imsm_93
        # sets its routes and rules as it does on the phone.
        cmd = ['unshare', '-rnp', '--fork', '--kill-child', '--mount-proc', 'sh', '-c', NET_SETUP, 'sh', args.iface, str(out), str(root / 'certs'),
               str(HERE), args.security,
               'bwrap', '--cap-add', 'CAP_NET_ADMIN', '--cap-add', 'CAP_NET_RAW',
               '--cap-add', 'CAP_NET_BIND_SERVICE', '--unshare-pid', '--unshare-ipc',
               '--unshare-uts', '--die-with-parent', '--new-session', '--ro-bind', '/usr', '/usr',
               '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
               '--ro-bind', str(root / 'system'), '/system', '--ro-bind', str(root / 'vendor'), '/vendor',
               '--dev', '/dev', '--dir', '/dev/socket', '--dir', '/dev/radio', '--proc', '/proc', '--tmpfs', '/tmp',
               '--bind', str(out), '/bench', '--bind', str(out / 'data'), '/data', '--ro-bind', str(HERE), '/tool']
        if args.reply:
            cmd += ['--ro-bind', str(args.reply.resolve()), '/reply.json']
        cmd += ['python3', '-I', '/tool/' + pathlib.Path(__file__).name, '--inside', '--seconds', str(args.seconds)]
        cmd += [f'--prop={p}' for p in args.prop]
        return subprocess.run(cmd + args.daemon).returncode


def inside(args):
    bench = pathlib.Path('/bench')
    (bench / 'prop').mkdir(); (bench / 'ccci').mkdir(); (bench / 'sys-ccci').mkdir()
    (bench / 'sys-ccci/version').write_text(CCCI_VERSION)
    for k, v in (PROPS | dict(p.split('=', 1) for p in args.prop)).items():
        (bench / 'prop' / k).write_text(v)
    rules = json.loads(pathlib.Path('/reply.json').read_text()) if os.path.exists('/reply.json') else []
    sel = selectors.DefaultSelector()
    for port in [*PORTS, 'xfrm', 'mark']:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        s.bind(str(bench / 'ccci' / port)); s.listen(8)
        sel.register(s, selectors.EVENT_READ, (port, True))
    logd = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); logd.bind('/dev/socket/logdw')
    sel.register(logd, selectors.EVENT_READ, ('logd', False))
    procs, status = {}, {}
    with open(bench / 'log', 'ab', buffering=0) as log:
        for name in args.daemon or DEFAULT:
            env = {'PATH': '/vendor/bin:/system/bin', 'ANDROID_ROOT': '/system',
                   'ANDROID_DNS_MODE': 'local'}  # names come from /system/etc/hosts, not from netd
            held = []
            for c in DAEMONS[name]:
                s = socket.socket(socket.AF_UNIX); s.bind(f'/dev/socket/{c}')
                env[f'ANDROID_SOCKET_{c}'] = str(s.fileno()); held.append(s)
            procs[name] = subprocess.Popen(
                ['/usr/bin/qemu-arm-static', '-E', 'LD_LIBRARY_PATH=/vendor/lib:/system/lib', '-E',
                 'LD_PRELOAD=/system/lib/libbench.so', f'/vendor/bin/{name}', *ARGS.get(name, [])],
                env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, pass_fds=[s.fileno() for s in held])
            for s in held:
                s.close()
        end = time.monotonic() + args.seconds
        while time.monotonic() < end:
            for key, _ in sel.select(0.2):
                port, listening = key.data
                if key.fileobj.fileno() < 0:  # closed earlier in this round, with the other side of its relay
                    continue
                if isinstance(port, socket.socket):  # one side of an XFRM relay
                    data = key.fileobj.recv(65536)
                    try:
                        if data:
                            port.send(data)
                    except BrokenPipeError:  # volte_stack closes its side without reading the kernel's answer
                        data = b''
                    if not data:
                        for one in (key.fileobj, port):
                            sel.unregister(one); one.close()
                    continue
                if port == 'logd':  # 11 bytes (buffer, thread, time), priority, then tag and text, each with a final zero
                    tag, _, text = key.fileobj.recv(65536)[12:].partition(b'\0')
                    log.write(tag + b': ' + text.rstrip(b'\0\n') + b'\n')
                    continue
                if listening:
                    conn, _ = key.fileobj.accept()
                    if port == 'mark':  # SO_MARK for a socket of a daemon, see shim.c
                        with conn:
                            mark, fds, _, _ = socket.recv_fds(conn, 4, 1)
                            with socket.socket(fileno=fds[0]) as s:
                                s.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, mark)
                            conn.send(b'\1')
                        continue
                    if port == 'xfrm':  # relayed to the sandbox's own kernel, see shim.c
                        kernel = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 6)
                        kernel.bind((0, 0))
                        for one, other in ((conn, kernel), (kernel, conn)):
                            sel.register(one, selectors.EVENT_READ, (other, False))
                        continue
                    sel.register(conn, selectors.EVENT_READ, (port, False))
                    msg = b''
                else:
                    conn, msg = key.fileobj, key.fileobj.recv(65536)
                    if not msg:
                        sel.unregister(conn); conn.close(); continue
                for r in rules:
                    if 'wait' in r and r['wait'][0] == port and matches(r['wait'][1].lower(), msg):
                        r['waited'] = True
                    if r['port'] == port and r.get('len', len(msg)) == len(msg) and matches(r['match'].lower(), msg):
                        r['due'] = conn
                for r in rules:
                    if 'due' in r and ('wait' not in r or 'waited' in r):
                        conn = r.pop('due')
                        for m in r['send']:
                            conn.send(bytes.fromhex(m))
            for name, p in procs.items():
                if p.poll() is not None and name not in status:
                    status[name] = {'exited': p.returncode, 'after': round(args.seconds - (end - time.monotonic()), 1)}
        for name, p in procs.items():
            if p.poll() is None:
                status[name] = 'running'
                p.kill(); p.wait()
    (bench / 'status.json').write_text(json.dumps(status, indent=1) + '\n')
    print(json.dumps(status))


ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('--stock', type=pathlib.Path); ap.add_argument('--out', type=pathlib.Path)
ap.add_argument('--seconds', type=float, default=8); ap.add_argument('--reply', type=pathlib.Path)
ap.add_argument('--iface', default='ccmni1', choices=[f'ccmni{i}' for i in range(8)],
                help='name of the data interface (default ccmni1)')
ap.add_argument('--prop', action='append', default=[], metavar='KEY=VALUE',
                help='set or override an Android property, e.g. ro.build.type=eng for the unmasked log')
ap.add_argument('--security', default='hmac-sha-1-96/aes-cbc', metavar='ALG/EALG',
                help='IPsec algorithms the P-CSCF picks if the client offers sec-agree (default hmac-sha-1-96/aes-cbc)')
ap.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
ap.add_argument('daemon', nargs='*', help=f"{' '.join(DAEMONS)} (default: {' '.join(DEFAULT)})")
a = ap.parse_args()
bad = set(a.daemon) - set(DAEMONS)
if bad: ap.error(f'unknown daemon {bad}')
if any('=' not in p for p in a.prop): ap.error('--prop needs KEY=VALUE')
if a.inside: inside(a)
elif not (a.stock and a.out): ap.error('--stock and --out are required')
else: sys.exit(outside(a))
