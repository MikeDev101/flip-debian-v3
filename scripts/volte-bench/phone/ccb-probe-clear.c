#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

struct ccb_config {
    uint32_t user_id;
    unsigned char core_id;
    uint32_t dl_page_size, ul_page_size, dl_buffer_size, ul_buffer_size;
};

struct ccb_header {
    uint32_t dl_guard, dl_alloc, dl_free, dl_read, dl_write;
    uint32_t dl_page_size, dl_buffer_size, dl_end_guard;
    uint32_t ul_guard, ul_alloc, ul_free, ul_read, ul_write;
    uint32_t ul_page_size, ul_buffer_size, ul_end_guard;
};

_Static_assert(sizeof(struct ccb_config) == 24, "CCB ioctl layout");
_Static_assert(sizeof(struct ccb_header) == 64, "CCB header layout");

int main(int argc, char **argv)
{
    if (argc != 1 && (argc != 2 || strcmp(argv[1], "--seed")))
        return 2;
    const int seed = argc == 2;
    int fd = open("/dev/ccci_ccb_ctrl", seed ? O_RDWR : O_RDONLY);
    if (fd < 0) {
        perror("open CCB control");
        return 1;
    }
    unsigned size, count;
    if (ioctl(fd, _IOR('C', 62, unsigned), &size) ||
        ioctl(fd, _IOR('C', 63, unsigned), &count)) {
        perror("query CCB layout");
        return 1;
    }
    if (size != 4096 || count == 0 || count > size / sizeof(struct ccb_header))
        return 1;

    int protection = PROT_READ | (seed ? PROT_WRITE : 0);
    volatile struct ccb_header *headers = mmap(NULL, size, protection, MAP_SHARED, fd, 0);
    if (headers == MAP_FAILED) {
        perror("map CCB control");
        return 1;
    }
    struct ccb_config configs[64] = {0};
    for (unsigned i = 0; i < count; ++i) {
        struct ccb_config *cfg = &configs[i];
        cfg->user_id = i;
        if (ioctl(fd, _IOWR('C', 64, struct ccb_config), cfg)) {
            perror("query CCB entry");
            return 1;
        }
        if (!cfg->dl_page_size || !cfg->ul_page_size ||
            cfg->dl_page_size % 32 || cfg->ul_page_size % 32 ||
            cfg->dl_buffer_size % cfg->dl_page_size ||
            cfg->ul_buffer_size % cfg->ul_page_size)
            return 1;
        printf("entry %u: expected DL %u/%u UL %u/%u; actual DL %u/%u UL %u/%u\n", i,
               cfg->dl_page_size, cfg->dl_buffer_size, cfg->ul_page_size, cfg->ul_buffer_size,
               headers[i].dl_page_size, headers[i].dl_buffer_size,
               headers[i].ul_page_size, headers[i].ul_buffer_size);
    }

    if (seed) {
        FILE *state = fopen("/sys/kernel/ccci/boot", "r");
        char token[16];
        if (!state || fscanf(state, "%15s", token) != 1 ||
            (strcmp(token, "md1:0") && strcmp(token, "md1:1"))) {
            fprintf(stderr, "CCB header setup requires the modem to be stopped\n");
            return 1;
        }
        fclose(state);
        for (unsigned i = 0; i < count; ++i) {
            // The V3 modem validates both end guards before accepting a header.
            // A cold boot leaves noise in this memory, so clear the indices too.
            headers[i].dl_guard = headers[i].ul_guard = UINT32_C(0xaabbccdd);
            headers[i].dl_alloc = headers[i].dl_free = headers[i].dl_read = headers[i].dl_write = 0;
            headers[i].ul_alloc = headers[i].ul_free = headers[i].ul_read = headers[i].ul_write = 0;
            headers[i].dl_end_guard = UINT32_C(0xeeff0011);
            headers[i].ul_end_guard = UINT32_C(0xeeff0011);
            headers[i].dl_page_size = configs[i].dl_page_size;
            headers[i].dl_buffer_size = configs[i].dl_buffer_size;
            headers[i].ul_page_size = configs[i].ul_page_size;
            headers[i].ul_buffer_size = configs[i].ul_buffer_size;
        }
        __sync_synchronize();
        printf("Initialized guards, page sizes, and buffer sizes in %u volatile CCB headers\n", count);
    }
    munmap((void *)headers, size);
    close(fd);
    return 0;
}
