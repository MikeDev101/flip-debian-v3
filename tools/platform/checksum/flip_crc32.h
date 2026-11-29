/* IEEE CRC32, compatible with zlib's checksum over byte buffers.
 * Initial seed0; pass the previous returned CRC to continue. Empty input leaves
 * the seed unchanged (bytes may be NULL only when length is0). A nonempty
 * buffer must be valid. No allocation, tables, process or external library.
 * Detects accidental corruption only; this is NOT authentication or a secure
 * signature. A writer who can change bytes can also recompute their checksum. */
#ifndef FLIP_CRC32_H
#define FLIP_CRC32_H
#include <stddef.h>
#include <stdint.h>

static inline uint32_t flip_crc32(uint32_t seed,const void *bytes,size_t length)
{
    const unsigned char *at=bytes;
    uint32_t crc=seed^UINT32_MAX;
    for(size_t i=0;i<length;i++) {
        crc^=at[i];
        for(unsigned bit=0;bit<8;bit++)crc=(crc>>1)^(UINT32_C(0xedb88320)&(0u-(crc&1u)));
    }
    return crc^UINT32_MAX;
}
#endif
