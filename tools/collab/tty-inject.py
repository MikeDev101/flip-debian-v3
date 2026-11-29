import fcntl, sys, termios, time
tty, msg = sys.argv[1], sys.argv[2]
fd = open(tty, "w")
for ch in msg:
    fcntl.ioctl(fd, termios.TIOCSTI, ch.encode())
time.sleep(0.4)
fcntl.ioctl(fd, termios.TIOCSTI, b"\r")
