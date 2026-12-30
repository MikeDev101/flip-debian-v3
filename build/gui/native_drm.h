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

struct drm_mode_rect;
bool native_drm_changed(
	const void *a, unsigned a_stride,
	const void *b, unsigned b_stride,
	unsigned width, unsigned height,
	struct drm_mode_rect *changed);

void native_drm_close(struct native_drm *display);

#endif
