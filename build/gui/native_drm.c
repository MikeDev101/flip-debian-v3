#define _GNU_SOURCE

#include "native_drm.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/mman.h>

#include <xf86drm.h>
#include <xf86drmMode.h>
#include <drm_fourcc.h>

struct native_buffer {
	uint32_t handle;
	uint32_t fb;
	uint32_t pitch;
	uint64_t size;
	void *map;
};

struct native_drm {
	int fd;
	unsigned width;
	unsigned height;
	unsigned bpp;

	uint32_t connector;
	uint32_t crtc;
	uint32_t plane;
	uint32_t mode_blob;

	drmModeModeInfo mode;

	struct native_buffer buffers[2];

	int front;
	bool configured;
	bool active;
};

static uint32_t property_id(
	int fd, uint32_t object,
	uint32_t type, const char *name)
{
	drmModeObjectProperties *props;
	uint32_t id = 0;

	props = drmModeObjectGetProperties(fd, object, type);
	if (!props)
		return 0;

	for (uint32_t i = 0; i < props->count_props; i++) {
		drmModePropertyRes *p;

		p = drmModeGetProperty(fd, props->props[i]);
		if (!p)
			continue;

		if (!strcmp(p->name, name))
			id = p->prop_id;

		drmModeFreeProperty(p);

		if (id)
			break;
	}

	drmModeFreeObjectProperties(props);
	return id;
}

static int add_property(
	struct native_drm *d, drmModeAtomicReq *req,
	uint32_t object, uint32_t type,
	const char *name, uint64_t value)
{
	uint32_t id = property_id(d->fd, object, type, name);

	if (!id) {
		fprintf(stderr, "DRM: missing property %s\n", name);
		return -1;
	}

	return drmModeAtomicAddProperty(
		req, object, id, value) < 0 ? -1 : 0;
}

static int create_buffer(
	struct native_drm *d, struct native_buffer *b)
{
	struct drm_mode_create_dumb create = {
		.width = d->width,
		.height = d->height,
		.bpp = d->bpp
	};

	struct drm_mode_map_dumb map = {0};

	if (drmIoctl(d->fd, DRM_IOCTL_MODE_CREATE_DUMB, &create))
		return -1;

	b->handle = create.handle;
	b->pitch = create.pitch;
	b->size = create.size;

	uint32_t handles[4] = {b->handle};
	uint32_t pitches[4] = {b->pitch};
	uint32_t offsets[4] = {0};

	uint32_t format = d->bpp == 16 ?
		DRM_FORMAT_RGB565 : DRM_FORMAT_XRGB8888;

	if (drmModeAddFB2(d->fd, d->width, d->height,
			format, handles, pitches, offsets,
			&b->fb, 0))
		return -1;

	map.handle = b->handle;

	if (drmIoctl(d->fd, DRM_IOCTL_MODE_MAP_DUMB, &map))
		return -1;

	b->map = mmap(NULL, b->size,
		PROT_READ | PROT_WRITE, MAP_SHARED,
		d->fd, map.offset);

	if (b->map == MAP_FAILED) {
		b->map = NULL;
		return -1;
	}

	memset(b->map, 0, b->size);
	return 0;
}

static void destroy_buffer(
	struct native_drm *d, struct native_buffer *b)
{
	if (b->map)
		munmap(b->map, b->size);

	if (b->fb)
		drmModeRmFB(d->fd, b->fb);

	if (b->handle) {
		struct drm_mode_destroy_dumb destroy = {
			.handle = b->handle
		};

		drmIoctl(d->fd,
			DRM_IOCTL_MODE_DESTROY_DUMB, &destroy);
	}
}

static int commit_frame(struct native_drm *d, int index)
{
	drmModeAtomicReq *req = drmModeAtomicAlloc();
	int ret = -1;

	if (!req)
		return -1;

#define ADD(obj, type, name, val) \
	do { \
		if (add_property(d, req, obj, type, name, val)) \
			goto out; \
	} while (0)

	ADD(d->connector, DRM_MODE_OBJECT_CONNECTOR,
		"CRTC_ID", d->crtc);

	ADD(d->crtc, DRM_MODE_OBJECT_CRTC,
		"MODE_ID", d->mode_blob);

	ADD(d->crtc, DRM_MODE_OBJECT_CRTC,
		"ACTIVE", 1);

	ADD(d->plane, DRM_MODE_OBJECT_PLANE,
		"FB_ID", d->buffers[index].fb);

	ADD(d->plane, DRM_MODE_OBJECT_PLANE,
		"CRTC_ID", d->crtc);

	ADD(d->plane, DRM_MODE_OBJECT_PLANE, "CRTC_X", 0);
	ADD(d->plane, DRM_MODE_OBJECT_PLANE, "CRTC_Y", 0);
	ADD(d->plane, DRM_MODE_OBJECT_PLANE, "CRTC_W", d->width);
	ADD(d->plane, DRM_MODE_OBJECT_PLANE, "CRTC_H", d->height);

	ADD(d->plane, DRM_MODE_OBJECT_PLANE, "SRC_X", 0);
	ADD(d->plane, DRM_MODE_OBJECT_PLANE, "SRC_Y", 0);
	ADD(d->plane, DRM_MODE_OBJECT_PLANE,
		"SRC_W", (uint64_t)d->width << 16);
	ADD(d->plane, DRM_MODE_OBJECT_PLANE,
		"SRC_H", (uint64_t)d->height << 16);

	ret = drmModeAtomicCommit(d->fd, req,
		DRM_MODE_ATOMIC_ALLOW_MODESET, NULL);

	if (!ret) {
		d->front = index;
		d->configured = true;
		d->active = true;
	}

out:
	drmModeAtomicFree(req);
	return ret;

#undef ADD
}

struct native_drm *native_drm_open(
	const char *path, unsigned width,
	unsigned height, unsigned bpp)
{
	struct native_drm *d = calloc(1, sizeof(*d));
	drmModeRes *res = NULL;
	drmModePlaneRes *planes = NULL;

	if (!d)
		return NULL;

	d->fd = -1;
	d->front = -1;
	d->width = width;
	d->height = height;
	d->bpp = bpp;

	if (bpp != 16 && bpp != 32)
		goto fail;

	d->fd = open(path, O_RDWR | O_CLOEXEC);
	if (d->fd < 0)
		goto fail;

	if (!drmIsMaster(d->fd) && drmSetMaster(d->fd))
		goto fail;

	if (drmSetClientCap(d->fd, DRM_CLIENT_CAP_ATOMIC, 1))
		goto fail;

	res = drmModeGetResources(d->fd);

	/* Both Vortex display controllers have one CRTC. */
	if (!res || res->count_crtcs != 1)
		goto fail;

	d->crtc = res->crtcs[0];

	for (int i = 0; i < res->count_connectors; i++) {
		drmModeConnector *c;

		c = drmModeGetConnector(d->fd, res->connectors[i]);
		if (!c)
			continue;

		if (c->connection == DRM_MODE_CONNECTED) {
			for (int j = 0; j < c->count_modes; j++) {
				if (c->modes[j].hdisplay == width &&
				    c->modes[j].vdisplay == height) {
					d->connector = c->connector_id;
					d->mode = c->modes[j];
					break;
				}
			}
		}

		drmModeFreeConnector(c);

		if (d->connector)
			break;
	}

	if (!d->connector)
		goto fail;

	planes = drmModeGetPlaneResources(d->fd);
	if (!planes)
		goto fail;

	uint32_t format = bpp == 16 ?
		DRM_FORMAT_RGB565 : DRM_FORMAT_XRGB8888;

	for (uint32_t i = 0; i < planes->count_planes; i++) {
		drmModePlane *p;
		p = drmModeGetPlane(d->fd, planes->planes[i]);

		if (!p)
			continue;

		if (p->possible_crtcs & 1) {
			for (uint32_t j = 0; j < p->count_formats; j++) {
				if (p->formats[j] == format) {
					d->plane = p->plane_id;
					break;
				}
			}
		}

		drmModeFreePlane(p);

		if (d->plane)
			break;
	}

	if (!d->plane)
		goto fail;

	if (drmModeCreatePropertyBlob(d->fd, &d->mode,
			sizeof(d->mode), &d->mode_blob))
		goto fail;

	if (create_buffer(d, &d->buffers[0]) ||
	    create_buffer(d, &d->buffers[1]))
		goto fail;

	drmModeFreeResources(res);
	drmModeFreePlaneResources(planes);

	fprintf(stderr, "DRM: %s %ux%u %ubpp ready\n",
		path, width, height, bpp);

	return d;

fail:
	if (res)
		drmModeFreeResources(res);
	if (planes)
		drmModeFreePlaneResources(planes);

	native_drm_close(d);
	return NULL;
}

int native_drm_present(
	struct native_drm *d, const void *pixels,
	unsigned stride)
{
	if (!d || !pixels)
		return -EINVAL;

	if (d->configured && !d->active)
		return 0;

	int index = d->front == 0 ? 1 : 0;
	struct native_buffer *b = &d->buffers[index];
	unsigned row_bytes = d->width * (d->bpp / 8);

	if (stride < row_bytes || b->pitch < row_bytes)
		return -EINVAL;

	for (unsigned y = 0; y < d->height; y++) {
		memcpy((char *)b->map + y * b->pitch,
			(const char *)pixels + y * stride,
			row_bytes);
	}

	return commit_frame(d, index);
}

int native_drm_power(struct native_drm *d, bool on)
{
	if (!d)
		return -EINVAL;

	if (!d->configured) {
		int ret = commit_frame(d, 0);

		if (ret || on)
			return ret;
	}

	if (d->active == on)
		return 0;

	drmModeAtomicReq *req = drmModeAtomicAlloc();
	if (!req)
		return -ENOMEM;

	int ret = add_property(d, req, d->crtc,
		DRM_MODE_OBJECT_CRTC, "ACTIVE", on);

	if (!ret)
		ret = drmModeAtomicCommit(d->fd, req,
			DRM_MODE_ATOMIC_ALLOW_MODESET, NULL);

	drmModeAtomicFree(req);

	if (!ret)
		d->active = on;

	return ret;
}

void native_drm_close(struct native_drm *d)
{
	if (!d)
		return;

	if (d->fd >= 0) {
		if (d->configured)
			native_drm_power(d, false);

		destroy_buffer(d, &d->buffers[0]);
		destroy_buffer(d, &d->buffers[1]);

		if (d->mode_blob)
			drmModeDestroyPropertyBlob(d->fd, d->mode_blob);

		close(d->fd);
	}

	free(d);
}
