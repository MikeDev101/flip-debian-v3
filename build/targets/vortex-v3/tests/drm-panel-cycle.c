#define _GNU_SOURCE

#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>

#include <xf86drm.h>
#include <xf86drmMode.h>

static uint32_t find_property(int fd, uint32_t object,
	uint32_t type, const char *name, uint64_t *value)
{
	drmModeObjectProperties *props;
	uint32_t result = 0;

	props = drmModeObjectGetProperties(fd, object, type);
	if (!props)
		return 0;

	for (uint32_t i = 0; i < props->count_props; i++) {
		drmModePropertyRes *prop;

		prop = drmModeGetProperty(fd, props->props[i]);
		if (!prop)
			continue;

		if (!strcmp(prop->name, name)) {
			result = prop->prop_id;

			if (value)
				*value = props->prop_values[i];

			drmModeFreeProperty(prop);
			break;
		}

		drmModeFreeProperty(prop);
	}

	drmModeFreeObjectProperties(props);

	return result;
}

static int set_active(int fd, uint32_t crtc,
	uint32_t property, int active)
{
	drmModeAtomicReq *req;
	int ret;

	req = drmModeAtomicAlloc();
	if (!req)
		return -ENOMEM;

	ret = drmModeAtomicAddProperty(
		req, crtc, property, active);

	if (ret >= 0)
		ret = drmModeAtomicCommit(
			fd, req, DRM_MODE_ATOMIC_ALLOW_MODESET, NULL);

	drmModeAtomicFree(req);

	return ret;
}

static int read_active(int fd, uint32_t crtc)
{
	uint64_t active = 0;

	if (!find_property(fd, crtc,
		DRM_MODE_OBJECT_CRTC, "ACTIVE", &active))
		return -1;

	return (int)active;
}

static int read_backlight(const char *path)
{
	FILE *f;
	int value = -1;

	f = fopen(path, "r");
	if (!f)
		return -1;

	if (fscanf(f, "%d", &value) != 1)
		value = -1;

	fclose(f);

	return value;
}

int main(int argc, char **argv)
{
	drmModeRes *res = NULL;
	uint32_t crtc = 0;
	uint32_t property = 0;
	uint64_t active = 0;
	int fd, cycles, hold, result = 1;

	const char *device =
		"/dev/dri/by-path/platform-1100a000.spi-cs-0-card";

	const char *backlight =
		"/sys/class/backlight/outer-lcd-backlight/bl_power";

	cycles = argc > 1 ? atoi(argv[1]) : 5;
	hold = argc > 2 ? atoi(argv[2]) : 10;

	if (cycles < 1 || hold < 1)
		return 1;

	setvbuf(stdout, NULL, _IONBF, 0);

	fd = open(device, O_RDWR | O_CLOEXEC);
	if (fd < 0) {
		perror("open DRM");
		return 1;
	}

	if (!drmIsMaster(fd) && drmSetMaster(fd)) {
		perror("drmSetMaster");
		goto out;
	}

	if (drmSetClientCap(fd, DRM_CLIENT_CAP_ATOMIC, 1)) {
		perror("DRM_CLIENT_CAP_ATOMIC");
		goto out;
	}

	res = drmModeGetResources(fd);
	if (!res)
		goto out;

	for (int i = 0; i < res->count_crtcs; i++) {
		uint32_t id = res->crtcs[i];

		property = find_property(fd, id,
			DRM_MODE_OBJECT_CRTC, "ACTIVE", &active);

		if (property && active) {
			crtc = id;
			break;
		}
	}

	if (!crtc) {
		fprintf(stderr, "No active CRTC found\n");
		goto out;
	}

	printf("DRM master acquired: CRTC=%u ACTIVE=%u\n",
		crtc, property);

	for (int i = 0; i < cycles; i++) {
		printf("=== CYCLE %d/%d ===\n", i + 1, cycles);

		if (set_active(fd, crtc, property, 0)) {
			perror("CRTC disable");
			goto restore;
		}

		for (int j = 0; j < hold; j++) {
			int a = read_active(fd, crtc);
			int b = read_backlight(backlight);

			printf("SLEEP %d/%d: ACTIVE=%d bl_power=%d\n",
				j + 1, hold, a, b);

			if (a != 0 || b != 4) {
				fprintf(stderr, "Sleep state mismatch\n");
				goto restore;
			}

			sleep(1);
		}

		if (set_active(fd, crtc, property, 1)) {
			perror("CRTC enable");
			goto restore;
		}

		sleep(2);

		printf("WAKE: ACTIVE=%d bl_power=%d\n",
			read_active(fd, crtc),
			read_backlight(backlight));

		if (read_active(fd, crtc) != 1 ||
		    read_backlight(backlight) != 0) {
			fprintf(stderr, "Wake state mismatch\n");
			goto restore;
		}

		printf("PASS: Cycle %d\n", i + 1);
	}

	result = 0;

restore:
	if (set_active(fd, crtc, property, 1)) {
		fprintf(stderr, "Failed to restore active CRTC\n");
		result = 1;
	}

out:
	if (res)
		drmModeFreeResources(res);

	close(fd);

	if (!result)
		printf("PASS: All panel cycles completed\n");

	return result;
}
