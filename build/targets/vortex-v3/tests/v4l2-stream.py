#!/usr/bin/env python3
"""MMAP streaming check for the Vortex V3 camera (vortex-camsv), runnable on the phone with plain python3.

Usage: v4l2-stream.py VIDEO_NODE SUBDEV_NODE OUT_DIR
Runs, in one open: gain 8x on the sensor subdev; 60 frames streamed with 4 buffers (frame rate from the driver
timestamps, sequence gaps); starvation (all buffers held 0.5 s, then requeued: streaming must resume);
STREAMOFF with buffers queued and a second STREAMON (power cycle of the capture block); saves the last frame.
Exit status 0 only if every step passed.
"""
import fcntl, mmap, os, select, struct, sys, time

REQBUFS, QUERYBUF, QBUF, DQBUF = 0xc0145608, 0xc0585609, 0xc058560f, 0xc0585611
STREAMON, STREAMOFF, S_CTRL = 0x40045612, 0x40045613, 0xc008561c
CAPTURE, MMAP = 1, 1
CID_ANALOGUE_GAIN = 0x009e0903
NBUF, FRAME = 4, 1600 * 1200
BUF = struct.Struct('<IIIII4xqq16sII Q II I4x')  # struct v4l2_buffer, 64-bit: 88 bytes
assert BUF.size == 88

def buf(index=0):
    return bytearray(BUF.pack(index, CAPTURE, 0, 0, 0, 0, 0, b'', 0, MMAP, 0, 0, 0, 0))

def dqbuf(fd, timeout=2.0):
    r, _, _ = select.select([fd], [], [], timeout)
    if not r:
        raise TimeoutError('no frame in %.1f s' % timeout)
    b = buf()
    fcntl.ioctl(fd, DQBUF, b)
    f = BUF.unpack(b)
    return {'index': f[0], 'bytes': f[2], 'flags': f[3], 'ts': f[5] + f[6] / 1e6, 'seq': f[8]}

def qbuf(fd, i):
    fcntl.ioctl(fd, QBUF, buf(i))

def stream(fd, n):
    frames = []
    for _ in range(n):
        f = dqbuf(fd)
        frames.append(f)
        qbuf(fd, f['index'])
    return frames

def main():
    video, subdev, out = sys.argv[1:4]
    ok = True
    def check(name, cond, detail=''):
        nonlocal ok
        ok &= bool(cond)
        print('%s: %s %s' % ('PASS' if cond else 'FAIL', name, detail), flush=True)

    sfd = os.open(subdev, os.O_RDWR)
    fcntl.ioctl(sfd, S_CTRL, struct.pack('Ii', CID_ANALOGUE_GAIN, 512))
    os.close(sfd)

    fd = os.open(video, os.O_RDWR | os.O_NONBLOCK)
    req = bytearray(struct.pack('<IIIIB3x', NBUF, CAPTURE, MMAP, 0, 0))
    fcntl.ioctl(fd, REQBUFS, req)
    check('4 MMAP buffers', struct.unpack('<I', req[:4])[0] == NBUF)
    maps = []
    for i in range(NBUF):
        b = buf(i)
        fcntl.ioctl(fd, QUERYBUF, b)
        f = BUF.unpack(b)
        maps.append(mmap.mmap(fd, f[11], mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=f[10]))
    for i in range(NBUF):
        qbuf(fd, i)
    t0 = time.monotonic()
    fcntl.ioctl(fd, STREAMON, struct.pack('i', CAPTURE))
    first = dqbuf(fd)
    qbuf(fd, first['index'])
    check('first frame', first['bytes'] == FRAME, 'after %.0f ms' % ((time.monotonic() - t0) * 1000))
    frames = stream(fd, 60)
    dt = frames[-1]['ts'] - frames[0]['ts']
    fps = (len(frames) - 1) / dt if dt > 0 else 0
    gaps = [b['seq'] - a['seq'] for a, b in zip(frames, frames[1:]) if b['seq'] - a['seq'] != 1]
    check('60 frames streamed', len(frames) == 60, '%.2f fps, sequence gaps %s' % (fps, gaps or 'none'))
    check('payload size', all(f['bytes'] == FRAME for f in frames))

    held = [dqbuf(fd) for _ in range(NBUF)]   # all four: the hardware has no buffer and must drop frames
    marker = b'\x5a' * FRAME
    for f in held:
        maps[f['index']][:FRAME] = marker
    time.sleep(0.5)
    check('starved hardware leaves held buffers alone',
          all(maps[f['index']][:FRAME] == marker for f in held))
    for f in held:
        qbuf(fd, f['index'])
    try:
        after = stream(fd, 10)
        jump = after[0]['seq'] - held[-1]['seq']
        # 0.5 s held at 30 fps drops about 15 frames, which must show as a sequence gap
        check('streaming resumes after starvation, drops counted', len(after) == 10 and 10 <= jump <= 25,
              'sequence jumped %d' % jump)
    except TimeoutError as e:
        check('streaming resumes after starvation', False, str(e))

    fcntl.ioctl(fd, STREAMOFF, struct.pack('i', CAPTURE))
    for i in range(NBUF):
        qbuf(fd, i)
    fcntl.ioctl(fd, STREAMON, struct.pack('i', CAPTURE))
    try:
        again = stream(fd, 10)
        check('second STREAMON', again[0]['seq'] <= 1 and len(again) == 10, 'first sequence %d' % again[0]['seq'])
    except TimeoutError as e:
        check('second STREAMON', False, str(e))
    last = dqbuf(fd)
    data = maps[last['index']][:FRAME]
    fcntl.ioctl(fd, STREAMOFF, struct.pack('i', CAPTURE))
    with open(os.path.join(out, 'last.raw'), 'wb') as fh:
        fh.write(data)
    check('frame is not blank', len(set(data[::997])) > 16)
    for m in maps:
        m.close()
    os.close(fd)
    print('RESULT', 'PASS' if ok else 'FAIL')
    return 0 if ok else 1

sys.exit(main())
