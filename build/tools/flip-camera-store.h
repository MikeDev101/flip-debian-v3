#ifndef FLIP_CAMERA_STORE_H
#define FLIP_CAMERA_STORE_H
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
/* Publish an exclusive0600 JPEG atomically. Parent must already exist.
 * 0: durable; -1: not published (errno); 1: published, directory sync failed.
 * A return of1 must never trigger an automatic retry or deletion. */
int fcam_store_jpeg(const char *path,const void *bytes,size_t size);
#ifdef __cplusplus
}
#endif
#endif
