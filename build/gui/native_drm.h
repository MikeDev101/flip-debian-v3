#ifndef FLIP_NATIVE_DRM_H
#define FLIP_NATIVE_DRM_H

#include <stdbool.h>
#include <stdint.h>

struct native_drm;

struct native_drm *native_drm_open(
	const char *path, unsigned width,
	unsigned height, unsigned bpp);

int native_drm_present(
	struct native_drm *display,
	const void *pixels, unsigned stride);

int native_drm_power(
	struct native_drm *display, bool on);

void native_drm_close(struct native_drm *display);

#endif
