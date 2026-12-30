#!/usr/bin/env python3
"""Sustained, checksummed Wi-Fi traffic between this computer and the Vortex phone on the same network.

Serves only the phone's address, only while the test runs. wlan0 must already be connected.
"""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import socket
import subprocess
import sys
import threading
import time

ADB = ['adb', '-s', 'VORTEXV3-DIAG']
SIZE = 32 << 20
PAYLOAD = os.urandom(SIZE)
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()
FILE = '/run/vortex-wifi-traffic.bin'


def shell(command, timeout=30):
    return subprocess.run(ADB + ['shell', command], text=True, capture_output=True, timeout=timeout)


def number(command):
    value = shell(command).stdout.strip()
    return int(value) if value.lstrip('-').isdigit() else None


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def allowed(self):
        if self.client_address[0] == self.server.phone:
            return True
        self.send_error(403)
        return False

    def reply(self, body):
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.allowed():
            self.reply(PAYLOAD)

    def do_PUT(self):
        if not self.allowed():
            return
        left, digest = int(self.headers['Content-Length']), hashlib.sha256()
        while left:
            chunk = self.rfile.read(min(left, 1 << 16))
            if not chunk:
                return
            digest.update(chunk)
            left -= len(chunk)
        self.reply(digest.hexdigest().encode())

    def log_message(self, *_):
        pass


def transfer(direction, url, seconds):
    command = {'download': f'set -o pipefail; curl -sSf -m 120 {url} | sha256sum | cut -d" " -f1',
               'upload': f'curl -sSf -m 120 -T {FILE} {url}'}[direction]
    end, count, bad, rates, signal = time.monotonic() + seconds, 0, 0, [], []
    while time.monotonic() < end:
        start = time.monotonic()
        result = shell(f"bash -c '{command}'", timeout=150)
        rates.append(SIZE * 8 / 1e6 / (time.monotonic() - start))
        count += 1
        if result.returncode or result.stdout.strip() != DIGEST:
            bad += 1
            print(f'{direction} {count} FAILED: {result.stderr.strip()[:120] or "checksum differs"}', flush=True)
        signal.append(number("iw dev wlan0 link | awk '/signal/{print $2}'"))
        capacity = number('cat /sys/class/power_supply/battery/capacity')
        if capacity is None or capacity <= 30:
            print(f'Stopped early: battery {capacity}%', flush=True)
            break
    print(f'{direction}: {count} x {SIZE >> 20} MiB, failed {bad}, Mbit/s min {min(rates):.1f} '
          f'avg {sum(rates) / len(rates):.1f}, signal {signal[0]}..{signal[-1]} dBm, battery {capacity}%', flush=True)
    return bad


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--seconds', type=int, default=180, help='time per direction')
parser.add_argument('--direction', choices=['download', 'upload'], help='only this direction')
args = parser.parse_args()
phone, deadline = '', time.monotonic() + 90  # a refused duplicate address makes DHCP start over
while not phone:
    phone = shell("ip -4 -o addr show wlan0 | awk '{split($4,a,\"/\"); print a[1]}'").stdout.strip()
    if not phone and time.monotonic() > deadline:
        sys.exit('wlan0 has no IPv4 address after 90 s: see journalctl -u NetworkManager on the phone')
    time.sleep(0 if phone else 2)
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
    probe.connect((phone, 9))
    here = probe.getsockname()[0]
server = ThreadingHTTPServer((here, 0), Handler)
server.phone = phone
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f'http://{here}:{server.server_port}/x'
try:
    if 'dev wlan0' not in shell(f'ip route get {here}').stdout:
        sys.exit('The phone does not reach this computer through wlan0')
    first = shell(f'curl -sSf -m 120 -o {FILE} {url} && sha256sum {FILE}', timeout=150)
    if first.stdout.split()[:1] != [DIGEST]:
        sys.exit(f'First transfer failed: {first.stderr.strip()[:200]}')
    failed = sum(transfer(direction, url, args.seconds) for direction in ('download', 'upload')
                 if args.direction in (None, direction))
finally:
    shell(f'rm -f {FILE}')
    server.shutdown()
sys.exit(1 if failed else 0)
