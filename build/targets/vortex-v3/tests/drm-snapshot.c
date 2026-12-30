/* Read the current scanout (XRGB8888, or the outer panel's RGB565) without taking DRM master (run as root).
 * Only capture synthetic screens: this reads whatever is currently displayed. */
#define _GNU_SOURCE
#include <xf86drm.h>
#include <xf86drmMode.h>
#include <drm_fourcc.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    if (argc != 2) return 2;
    int fd = open(argv[1], O_RDWR | O_CLOEXEC), result = 1;
    if (fd < 0) return 1;
    drmModeRes *res = drmModeGetResources(fd);
    if (!res) { close(fd); return 1; }
    for (int i = 0; i < res->count_crtcs; i++) {
        drmModeCrtc *crtc = drmModeGetCrtc(fd, res->crtcs[i]);
        drmModeFB2 *fb = crtc && crtc->buffer_id ? drmModeGetFB2(fd, crtc->buffer_id) : NULL;
        if (fb && (fb->pixel_format == DRM_FORMAT_XRGB8888 || fb->pixel_format == DRM_FORMAT_RGB565) && fb->handles[0]) {
            struct drm_mode_map_dumb map = {.handle = fb->handles[0]};
            size_t size = (size_t)fb->pitches[0] * fb->height;
            if (!drmIoctl(fd, DRM_IOCTL_MODE_MAP_DUMB, &map)) {
                uint8_t *pixels = mmap(NULL, size, PROT_READ, MAP_SHARED, fd, map.offset);
                if (pixels != MAP_FAILED) {
                    printf("P6\n%u %u\n255\n", fb->width, fb->height);
                    for (uint32_t y = 0; y < fb->height; y++) {
                        uint32_t *row = (uint32_t *)(pixels + y * fb->pitches[0]);
                        for (uint32_t x = 0; x < fb->width; x++) {
                            uint32_t v = row[fb->pixel_format == DRM_FORMAT_RGB565 ? x / 2 : x];
                            if (fb->pixel_format == DRM_FORMAT_RGB565) { v = v >> (x % 2 * 16) & 0xffff; v = (v >> 11) << 19 | (v >> 5 & 63) << 10 | (v & 31) << 3; }
                            uint8_t rgb[] = {v >> 16, v >> 8, v};
                            if (fwrite(rgb, 1, 3, stdout) != 3) goto unmap;
                        }
                    }
                    result = fflush(stdout) ? 1 : 0;
 unmap:
                    munmap(pixels, size);
                }
            }
        }
        if (fb) {
            if (fb->handles[0]) { struct drm_gem_close c = {.handle = fb->handles[0]}; drmIoctl(fd, DRM_IOCTL_GEM_CLOSE, &c); }
            drmModeFreeFB2(fb);
        }
        if (crtc) drmModeFreeCrtc(crtc);
        if (!result) break;
    }
    drmModeFreeResources(res);
    close(fd);
    return result;
}
