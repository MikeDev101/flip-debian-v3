#ifndef FLIP_CAMERA_PIXELS_H
#define FLIP_CAMERA_PIXELS_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
struct fcam_plane {const uint8_t *data;size_t size,row_stride,pixel_stride;};
/* BT.601 full-range YUV420 -> XRGB8888, clockwise90. Output is h by w.
 * Reject invalid dimensions/strides/capacities before touching any buffer. */
int fcam_yuv420_rotate90(const struct fcam_plane planes[3],unsigned width,unsigned height,
                        uint32_t *output,size_t output_pixels);
#ifdef __cplusplus
}
#endif
#endif
