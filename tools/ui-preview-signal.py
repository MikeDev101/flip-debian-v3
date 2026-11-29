#!/usr/bin/env python3
"""Control only the synthetic host RIL used by UI previews."""
import json
import socket
import sys
import time

path=sys.argv[1]
def command(text):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(1);s.connect(path);s.sendall(text.encode()+b'\n');s.shutdown(socket.SHUT_WR)
        data=b''
        while block:=s.recv(4096):data+=block
    return data

deadline=time.monotonic()+5
while True:
    try:command('AT+CEREG?');break
    except OSError:
        if time.monotonic()>deadline:raise
        time.sleep(.02)
power=int(sys.argv[2]) if len(sys.argv)>2 else 108
command(f'AT+TESTSIGNAL=7,{power},9,200')
expected=int(sys.argv[3]) if len(sys.argv)>3 else 2
while time.monotonic()<deadline:
    state=json.loads(command('AT+FLIPSIGNALSTATE').splitlines()[0])
    if state['level']==expected:break
    time.sleep(.02)
else:raise RuntimeError('Preview signal fixture did not settle')
