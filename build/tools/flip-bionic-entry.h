/* One entry point for the libraries preloaded into stock Android executables (flip-rild in mtkfusionrild,
 * flip-audiod, flip-bt-chip): bionic calls __libc_init with the executable's main; every stock DSO constructor
 * still runs, only main is replaced by MAIN_FN. Was copied in three files (tools/dup-lint.py). */
#ifndef FLIP_BIONIC_ENTRY_H
#define FLIP_BIONIC_ENTRY_H
#include <dlfcn.h>
#include <unistd.h>

#define FLIP_BIONIC_ENTRY(MAIN_FN)                                                                                 \
    void __libc_init(void *raw, void (*exit_fn)(void), int (*original)(int, char **, char **), void *structors)  \
    {                                                                                                              \
        (void)original;                                                                                            \
        void (*real)(void *, void (*)(void), int (*)(int, char **, char **), void *) =                             \
            (void (*)(void *, void (*)(void), int (*)(int, char **, char **), void *))dlsym(RTLD_NEXT, "__libc_init"); \
        if (!real) _exit(1);                                                                                       \
        real(raw, exit_fn, MAIN_FN, structors);                                                                    \
    }

#endif
