#!/usr/bin/env python3
"""Stands in for flip-bt-receive towards the interface (tests and docs/ui captures).
  sender.py SOCKET MESSAGE [AFTER-YES...]     fields of a message separated by "|"; "leave" closes the connection
  sender.py SOCKET "send|..." [MESSAGE...]    files sent from the phone: nothing is asked
Waits for the interface, sends MESSAGE, prints the answer ("yes", or "closed"), sends the rest, prints "closed" when the
interface leaves."""
import socket
import sys
import time

path, first, *rest = sys.argv[1:]
ui = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
for _ in range(100):
    try:
        ui.connect(path)
        break
    except OSError:
        time.sleep(0.05)
time.sleep(1.4)      # the first page is up, and the capture's first key (a pause: any key takes a notice away) is over
ui.send(first.replace("|", "\t").encode())
if rest[:1] != ["leave"]:
    try:
        answer = "sending" if first.startswith("send|") else ui.recv(64).decode()
    except OSError:
        answer = ""
    print(answer or "closed", flush=True)
    if answer:
        for message in rest:
            if message == "leave":
                sys.exit()
            ui.send(message.replace("|", "\t").encode())
            time.sleep(0.1)
        try:
            ui.recv(64)
        except OSError:
            pass
        print("closed", flush=True)
else:
    time.sleep(2.2)
