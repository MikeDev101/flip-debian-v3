#ifndef FLIP_CAMERA_PROTOCOL_H
#define FLIP_CAMERA_PROTOCOL_H
#include <stdint.h>
#define FCAM_MAGIC 0x46434131u
#define FCAM_WIDTH 240u
#define FCAM_HEIGHT 320u
#define FCAM_BYTES (FCAM_WIDTH*FCAM_HEIGHT*4u)
enum fcam_type {FCAM_READY=1,FCAM_FRAME,FCAM_ACK,FCAM_SHUTTER,FCAM_SAVED,FCAM_CLOSE,FCAM_ERROR};
/* Local SOCK_SEQPACKET control. Pixels are in a fixed-size sealed memfd.
 * The producer cannot rewrite the frame until its matching ACK arrives.
 * SAVED status: 0 = durable publication, EINPROGRESS = published but final sync
 * unconfirmed (never retry automatically), ENOSPC = not published/storage full.
 * SHUTTER status: FCAM_TURNED, the photo is saved upside down to the preview: with the lid closed the lens is.
 * Other failures do not claim a saved photo. A path is supplied for status0. */
#define FCAM_TURNED 180
struct fcam_message {uint32_t magic,type,sequence;int32_t status;char path[256];};
#endif
