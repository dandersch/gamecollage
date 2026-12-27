#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
#include "clock.h"

// The graphics launch never stops at the CPU checkpoint. Advance its
// game clock with the input tape, leaving the driver's timed waits alone.
int setenv(const char *name, const char *value, int overwrite) {
    if (!strcmp(name, "CUT_GRAPHICS_TICK")) {
        nanos = 1000000000ULL + atoi(value) * tick_ns;
        return 0;
    }
    typeof(setenv) *next = dlsym(RTLD_NEXT, "setenv");
    return next(name, value, overwrite);
}

int clock_gettime(clockid_t id, struct timespec *out) {
    if (id != CLOCK_MONOTONIC_RAW) return syscall(SYS_clock_gettime, id, out);
    uint64_t t = nanos;
    if (!t) t = 1000000000;
    out->tv_sec = t / 1000000000;
    out->tv_nsec = t % 1000000000;
    return 0;
}
