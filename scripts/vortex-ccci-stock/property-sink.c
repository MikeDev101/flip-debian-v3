/* SPDX-License-Identifier: GPL-2.0-only */
/* Listens on the chroot's Android property socket (legacy protocol) and records vendor.service.nvram_init=Ready,
 * the stock nvram_daemon's signal that the NVRAM working copy is in place. From the 4.14 bench (VORTEXV3_LINUX out/modem). */
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

struct legacy_message {
    uint32_t command;
    char key[32];
    char value[92];
};

int main(int argc, char **argv)
{
    if (argc != 3)
        return 2;
    struct sockaddr_un address = { .sun_family = AF_UNIX };
    if (strlen(argv[1]) >= sizeof(address.sun_path))
        return 2;
    strcpy(address.sun_path, argv[1]);
    int listener = socket(AF_UNIX, SOCK_STREAM, 0);
    if (listener < 0 || bind(listener, (void *)&address, sizeof(address)) < 0 ||
        listen(listener, 4) < 0) {
        perror("property listener");
        return 1;
    }
    for (;;) {
        int client = accept(listener, NULL, NULL);
        if (client < 0)
            return 1;
        struct legacy_message message;
        ssize_t length = recv(client, &message, sizeof(message), MSG_WAITALL);
        if (length == sizeof(message) && message.command == 1 &&
            strncmp(message.key, "vendor.service.nvram_init", sizeof(message.key)) == 0 &&
            strncmp(message.value, "Ready", sizeof(message.value)) == 0) {
            FILE *output = fopen(argv[2], "w");
            if (!output)
                return 1;
            fputs("Ready\n", output);
            if (fclose(output) != 0)
                return 1;
        }
        close(client);
    }
}
