# Shared CRC32

`flip_crc32.h` is the header-only IEEE CRC32 primitive for native bounded-file
protocols. It has no runtime library dependency, allocation, table, process,
interpreter, or global state.

```c
uint32_t crc = flip_crc32(0, header, header_length);
crc = flip_crc32(crc, payload, payload_length);
```

The checksum and incremental update values match zlib for byte buffers.
Zero length leaves the seed unchanged; a zero-length buffer may be NULL.
A nonzero length requires a valid buffer. This deliberately does not copy
zlib's C NULL-as-reset sentinel: `flip_crc32(nonzero, NULL, 0)` is a no-op.
Initial seed is zero.

**CRC32 detects accidental corruption; it is not authentication or a secure
signature.** Collisions exist, and anyone permitted to change a file can also
recompute its checksum. A containing protocol must validate lengths, versions,
ownership and bounds independently and checksum every field it trusts.

## Evidence (2026-11-23, host only)

```sh
python3 -I tools/platform/checksum/test_crc32.py
```

Three groups pass: native ASan/UBSan, static ARM/QEMU, and three native mutated
algorithms rejected by real checksum assertions. The positive runs each report
57 independent zlib-generated vectors and 32,730 assertion executions. Vectors
include the standard `123456789` value `cbf43926`, empty input, all octets,
all-zero/all-one buffers and deterministic random byte buffers up to1MiB, with
three initial seeds. Whole-buffer, arbitrary chunk and bytewise updates agree
with Python's independent `zlib.crc32`; empty updates preserve the current seed.
A compiler failure, sanitizer error or accidental crash is not an accepted
mutation catch. No handset or production deployment was used in this proof.

## Physical handset evidence

`python3 tools/platform/checksum/phone_check.py --run --output
result.json` passed on the physical handset
as flip-ui (uid 10100), in the measured ext4 disposable fixture directory:
57 independent vectors and 32,730 assertions. The shared tracked fixture wrapper
confirmed cleanup. Source, vector, wrapper and static ARM binary hashes are in
the report. This validates the arithmetic primitive, not authentication or a
complete ledger/transaction recovery system.
