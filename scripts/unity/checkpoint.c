#include <execinfo.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include <xmmintrin.h>

typedef void (*phase)(void);
static phase *time_slot, original;
static void (*dispatch)(void *), (*input)(float *), (*observe)(float *);
static void *root;
static struct timespec now;
static int guest;

// The desktop player uses the OS clock. Only the copy running inside
// Unicorn/Wasm sees a deterministic clock instead of the kernel vDSO.
int clock_gettime(clockid_t id, struct timespec *out) {
    if (!guest) return syscall(SYS_clock_gettime, id, out);
    *out = now;
    return 0;
}

static void frame(float *io) {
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
    FILE *f = fopen("entry", "w");
    if (!f) exit(1);
    fprintf(f, "%p %p %x\n", frame, __builtin_thread_pointer(), _mm_getcsr());
    fclose(f);
    raise(SIGSTOP);
    _exit(0);
}

void arm(phase *slot, void (*set_axes)(float *), void (*sample)(float *)) {
    input = set_axes;
    observe = sample;
    time_slot = slot;
    original = *slot;
    *slot = checkpoint;
}
