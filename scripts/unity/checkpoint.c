#include <execinfo.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include <xmmintrin.h>
#include "../native/preroll.h"
#include "../native/recording.h"

typedef void (*phase)(void);
static phase *time_slot, original;
static void (*dispatch)(void *), (*input)(float *), (*observe)(float *);
static void *root;
static struct timespec now;
static int guest;

// Only the lifted loop and its same-process CPU reference use the private
// clock. Fresh desktop players use the OS clock throughout.
int clock_gettime(clockid_t id, struct timespec *out) {
    if (!guest) return syscall(SYS_clock_gettime, id, out);
    *out = now;
    return 0;
}

static void frame(void *io) {
    guest = 1;
    now.tv_nsec += 20000000;
    if (now.tv_nsec >= 1000000000) {
        now.tv_nsec -= 1000000000;
        ++now.tv_sec;
    }
    input(io);
    dispatch(root);
    observe(io);
}

static char *relative(char *next) {
    int displacement;
    memcpy(&displacement, next - 4, 4);
    return next + displacement;
}

static void checkpoint(void) {
    *time_slot = original;
    // The first leaf is under TimeUpdate. Its two callers are the same
    // recursive function. Check the pinned player's root call site:
    // mov rdi, [rip + disp32]; call rel32. Neither address is fixed.
    void *trace[4];
    if (backtrace(trace, 4) != 4) abort();
    char *outer = trace[3], *inner = trace[2];
    if (memcmp(outer - 12, "\x48\x8b\x3d", 3) || outer[-5] != (char)0xe8 ||
        inner[-5] != (char)0xe8 || relative(outer) != relative(inner)) {
        fputs("Unexpected Unity PlayerLoop call site\n", stderr);
        exit(1);
    }
    dispatch = (void *)relative(outer);
    memcpy(&root, relative(outer - 5), sizeof root);
    if (!root) abort();
    clock_gettime(CLOCK_MONOTONIC, &now);
    preroll(frame, sizeof(float) * 2);
    FILE *f = fopen("entry", "w");
    if (!f) exit(1);
    fprintf(f, "%p %p %x\n", frame, __builtin_thread_pointer(), _mm_getcsr());
    fclose(f);
    raise(SIGSTOP);
    // Resume this exact scene on the CPU. A fresh launch may already have
    // different contact caches before the first controllable frame.
    // Unity redirects stdout to its log. Use the two ends of a private
    // socket for desktop recording, keeping log bytes out of the frames.
    float io[1024] = {0};
    if (getenv("CUT_RECORD")) {
        while (recording_input(io, 2 * sizeof(float))) {
            frame(io);
            if (write(STDIN_FILENO, io, sizeof io) != sizeof io) _exit(1);
        }
        _exit(0);
    }
    FILE *route = fopen("axes.bin", "rb");
    if (route) {
        FILE *out = fopen("desktop.bin", "wb");
        if (!out) _exit(1);
        while (fread(io, sizeof(float), 2, route) == 2) {
            frame(io);
            if (fwrite(io, sizeof io, 1, out) != 1) _exit(1);
        }
        if (ferror(route) || fclose(out)) _exit(1);
    }
    _exit(0);
}

void arm(phase *slot, void (*set_axes)(float *), void (*sample)(float *)) {
    input = set_axes;
    observe = sample;
    time_slot = slot;
    original = *slot;
    *slot = checkpoint;
}
