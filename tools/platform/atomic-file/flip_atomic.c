/* One implementation for native callers and foreground Python tools. */
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#define _TIME_BITS 64
#include "flip_write_file.h"
int flip_atomic_write_file(const char *path,const void *bytes,size_t size,unsigned mode)
{
    return flip_write_file(path,bytes,size,(mode_t)mode);
}
int flip_atomic_write_owned_file(const char *path,const void *bytes,size_t size,unsigned mode,unsigned uid,unsigned gid)
{
    return flip_write_file_owned(path,bytes,size,(mode_t)mode,(uid_t)uid,(gid_t)gid);
}
int flip_atomic_rewrite_file(const char *path,const void *bytes,size_t size)
{
    return flip_rewrite_file(path,bytes,size);
}

int flip_atomic_write_limited_file(const char *path,const void *bytes,size_t size,unsigned mode,size_t limit)
{
    return flip_write_file_limited(path,bytes,size,(mode_t)mode,limit);
}
