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

enum { CONNECTOR_CRTC, CRTC_MODE, CRTC_ACTIVE, PLANE_FB, PLANE_CRTC, PLANE_X, PLANE_Y, PLANE_W, PLANE_H,
	SOURCE_X, SOURCE_Y, SOURCE_W, SOURCE_H, PLANE_DAMAGE, PROPERTIES };

struct native_drm {
	int fd;
	unsigned width;
	unsigned height;
	unsigned bpp;

	uint32_t connector;
	uint32_t crtc;
	uint32_t plane;
	uint32_t mode_blob;
	uint32_t property[PROPERTIES];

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

/* The properties of a frame, looked up once: each lookup is an ioctl for every property of the object. */
static const struct { const char *name; uint32_t type; } property[] = {
	[CONNECTOR_CRTC] = {"CRTC_ID", DRM_MODE_OBJECT_CONNECTOR},
	[CRTC_MODE] = {"MODE_ID", DRM_MODE_OBJECT_CRTC}, [CRTC_ACTIVE] = {"ACTIVE", DRM_MODE_OBJECT_CRTC},
	[PLANE_FB] = {"FB_ID", DRM_MODE_OBJECT_PLANE}, [PLANE_CRTC] = {"CRTC_ID", DRM_MODE_OBJECT_PLANE},
	[PLANE_X] = {"CRTC_X", DRM_MODE_OBJECT_PLANE}, [PLANE_Y] = {"CRTC_Y", DRM_MODE_OBJECT_PLANE},
	[PLANE_W] = {"CRTC_W", DRM_MODE_OBJECT_PLANE}, [PLANE_H] = {"CRTC_H", DRM_MODE_OBJECT_PLANE},
	[SOURCE_X] = {"SRC_X", DRM_MODE_OBJECT_PLANE}, [SOURCE_Y] = {"SRC_Y", DRM_MODE_OBJECT_PLANE},
	[SOURCE_W] = {"SRC_W", DRM_MODE_OBJECT_PLANE}, [SOURCE_H] = {"SRC_H", DRM_MODE_OBJECT_PLANE},
	[PLANE_DAMAGE] = {"FB_DAMAGE_CLIPS", DRM_MODE_OBJECT_PLANE},      /* the last one: a driver may not have it */
};

static uint32_t object_of(const struct native_drm *d, unsigned which)
{
	return property[which].type == DRM_MODE_OBJECT_CONNECTOR ? d->connector :
		property[which].type == DRM_MODE_OBJECT_CRTC ? d->crtc : d->plane;
}

static int find_properties(struct native_drm *d)
{
	for (unsigned i = 0; i < PROPERTIES; i++) {
		d->property[i] = property_id(d->fd, object_of(d, i), property[i].type, property[i].name);
		if (!d->property[i] && i != PLANE_DAMAGE) {
			fprintf(stderr, "DRM: missing property %s\n", property[i].name);
			return -1;
		}
	}
	return 0;
}

static int add_property(struct native_drm *d, drmModeAtomicReq *req, unsigned which, uint64_t value)
{
	return drmModeAtomicAddProperty(req, object_of(d, which), d->property[which], value) < 0 ? -1 : 0;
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

/* CHANGED: what of the frame differs from the one shown, for a driver that sends only that (the outer panel, over
 * SPI: a whole frame there is 32 KB); NULL: all of it. */
static int commit_frame(struct native_drm *d, int index, const struct drm_mode_rect *changed)
{
	const uint64_t value[PLANE_DAMAGE] = {
		[CONNECTOR_CRTC] = d->crtc, [CRTC_MODE] = d->mode_blob, [CRTC_ACTIVE] = 1,
		[PLANE_FB] = d->buffers[index].fb, [PLANE_CRTC] = d->crtc,
		[PLANE_W] = d->width, [PLANE_H] = d->height,
		[SOURCE_W] = (uint64_t)d->width << 16, [SOURCE_H] = (uint64_t)d->height << 16,
	};
	drmModeAtomicReq *req = drmModeAtomicAlloc();
	uint32_t damage = 0;
	int ret = req ? 0 : -1;

	for (unsigned i = 0; !ret && i < PLANE_DAMAGE; i++)
		ret = add_property(d, req, i, value[i]);

	/* without the blob the whole frame is sent: slower, as right */
	if (!ret && changed && d->property[PLANE_DAMAGE] &&
	    !drmModeCreatePropertyBlob(d->fd, changed, sizeof *changed, &damage))
		ret = add_property(d, req, PLANE_DAMAGE, damage);

	if (!ret)
		ret = drmModeAtomicCommit(d->fd, req,
			DRM_MODE_ATOMIC_ALLOW_MODESET, NULL);

	if (!ret) {
		d->front = index;
		d->configured = true;
		d->active = true;
	}

	if (damage)
		drmModeDestroyPropertyBlob(d->fd, damage);
	drmModeAtomicFree(req);
	return ret;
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

	if (find_properties(d))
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

/* The smallest rectangle that holds every pixel of B that differs from A (16 bits each); false: none does. */
bool native_drm_changed(const void *a, unsigned a_stride, const void *b, unsigned b_stride,
	unsigned width, unsigned height, struct drm_mode_rect *out)
{
	int left = (int)width, right = 0, top = -1, bottom = 0;

	for (unsigned y = 0; y < height; y++) {
		const uint16_t *x1 = (const uint16_t *)((const char *)a + y * a_stride);
		const uint16_t *x2 = (const uint16_t *)((const char *)b + y * b_stride);
		int from = 0, to = (int)width;

		if (!memcmp(x1, x2, width * sizeof *x1))
			continue;
		while (x1[from] == x2[from])
			from++;
		while (x1[to - 1] == x2[to - 1])
			to--;
		if (from < left)
			left = from;
		if (to > right)
			right = to;
		if (top < 0)
			top = (int)y;
		bottom = (int)y + 1;
	}

	*out = (struct drm_mode_rect){.x1 = left, .y1 = top, .x2 = right, .y2 = bottom};
	return top >= 0;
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

	struct drm_mode_rect changed;
	bool part = d->bpp == 16 && d->configured;
	if (part) {
		const struct native_buffer *shown = &d->buffers[d->front];
		if (!native_drm_changed(shown->map, shown->pitch, pixels, stride, d->width, d->height, &changed))
			return 0;
	}

	for (unsigned y = 0; y < d->height; y++) {
		memcpy((char *)b->map + y * b->pitch,
			(const char *)pixels + y * stride,
			row_bytes);
	}

	return commit_frame(d, index, part ? &changed : NULL);
}

int native_drm_power(struct native_drm *d, bool on)
{
	if (!d)
		return -EINVAL;

	if (!d->configured) {
		int ret = commit_frame(d, 0, NULL);

		if (ret || on)
			return ret;
	}

	if (d->active == on)
		return 0;

	drmModeAtomicReq *req = drmModeAtomicAlloc();
	if (!req)
		return -ENOMEM;

	int ret = add_property(d, req, CRTC_ACTIVE, on);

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
