#!/usr/bin/env python3
"""Stands in for flip-hfp towards the interface (tests and docs/ui captures).
  headset.py SOCKET [STEP...]     a headset connects; each STEP is SECONDS:MESSAGE (from the connection on), its fields
                                  separated by "|": "do|answer", "volume|9", "audio|off"; "leave" closes the connection
The audio link follows what the interface asks for (REFUSE_AUDIO=1: it fails). Prints every message of the interface."""
import os
import select
import socket
import sys
import time

path, *steps = sys.argv[1:]
ui = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
for _ in range(200):
    try:
        ui.connect(path)
        break
    except OSError:
        time.sleep(0.05)


def say(message):
    ui.send(message.replace("|", "\t").encode())


start = time.monotonic()
say("headset|80|headset|02:00:00:00:00:01|Example Headset")
todo = sorted((float(at), message) for at, message in (step.split(":", 1) for step in steps))
while True:
    wait = max(0, todo[0][0] - (time.monotonic() - start)) if todo else None
    if select.select([ui], [], [], wait)[0]:
        try:
            text = ui.recv(4096).decode()
        except OSError:
            text = ""
        if not text:
            break
        print(repr(text), flush=True)
        if text == "audio\ton":
            say("audio|failed" if os.environ.get("REFUSE_AUDIO") else "audio|on")
        elif text == "audio\toff":
            say("audio|off")
    elif todo:
        message = todo.pop(0)[1]
        if message == "leave":
            break
        say(message)
