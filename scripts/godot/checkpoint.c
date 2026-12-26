#define _GNU_SOURCE
#include <dlfcn.h>
#include <execinfo.h>
#include <linux/futex.h>
#include <malloc.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
#include <xmmintrin.h>
#include "../native/preroll.h"

// Adapt the engine's one pool condition to the wait/wake rendezvous used
// by the sparse compiler. Other conditions (e.g. audio) stay with libc.
static _Atomic(pthread_cond_t *) work;
static _Atomic(pthread_mutex_t *) lock;
static _Atomic int gate;
static int pending;
static int (*unlock)(pthread_mutex_t *);
static int (*notify)(pthread_cond_t *);
static int (*wait_for)(pthread_cond_t *, pthread_mutex_t *);

__attribute__((constructor)) static void prepare(void) {
    unlock = dlsym(RTLD_NEXT, "pthread_mutex_unlock");
    notify = dlsym(RTLD_NEXT, "pthread_cond_signal");
    wait_for = dlsym(RTLD_NEXT, "pthread_cond_wait");
    // Allow spawns to use the existing heap without a new brk syscall.
    mallopt(M_TOP_PAD, 64 << 20);
    mallopt(M_TRIM_THRESHOLD, -1);
}

int pthread_cond_wait(pthread_cond_t *c, pthread_mutex_t *m) {
    if (!work) {
        char name[16];
        if (!pthread_getname_np(pthread_self(), name, sizeof name) && !strcmp(name, "WorkerThread 0")) {
            lock = m;
            work = c;
        }
    }
    if (c != work) return wait_for(c, m);
    atomic_store_explicit(&gate, 0, memory_order_release);
    unlock(m);
    while (!atomic_load_explicit(&gate, memory_order_acquire))
        syscall(SYS_futex, &gate, FUTEX_WAIT_PRIVATE, 0, NULL);
    return pthread_mutex_lock(m);
}

int pthread_cond_signal(pthread_cond_t *c) {
    if (c != work) return notify(c);
    // The producer holds the queue lock. A switch right here would block
    // the worker trying to take it. Defer the handoff until unlock.
    pending = 1;
    return 0;
}

int pthread_mutex_unlock(pthread_mutex_t *m) {
    if (m != lock || !pending) return unlock(m);
    pending = 0;
    atomic_store_explicit(&gate, 1, memory_order_release);
    int result = unlock(m);
    syscall(SYS_futex, &gate, FUTEX_WAKE_PRIVATE, 1);
    return result;
}

static void (*iteration)(void);
static int *depth;
static _Atomic uint64_t nanos;
static _Thread_local int armed;
static unsigned char *io;
static char keys[9] = "00000000";
static _Atomic(FILE *) exchange;

// Godot's RandomPCG::randomize uses both Unix seconds and elapsed usec.
// Independent generators don't inherit the main GDScript seed.
int gettimeofday(struct timeval *tv, void *tz) {
    uint64_t t = nanos;
    tv->tv_sec = 1700000000 + t / 1000000000;
    tv->tv_usec = t % 1000000000 / 1000;
    return 0;
}

// The pinned dummy audio driver sleeps between 4096-sample mixes. The
// translated game has no device thread: only the main loop issues sound
// events. Park the desktop mixer at its next buffer boundary as well, or
// it can consume random numbers and retire voices between two game ticks.
int nanosleep(const struct timespec *delay, struct timespec *remaining) {
    int result = syscall(SYS_nanosleep, delay, remaining);
    if (!delay->tv_sec && delay->tv_nsec == (4096LL * 1000000 / 44100) * 1000 && gettid() != getpid()) {
        while (nanos) pause();
    }
    return result;
}

#ifdef CAPTURE_X11
#include <X11/Xlib.h>

// Godot ignores captured mouse mode in headless mode. Warm up with a real
// X11 window, then keep window-manager queries off the guest's socket.
// Xvfb without a window manager has no properties to report here.
static typeof(XGetWindowProperty) *window_property;
static int property(Display *display, Window w, Atom a, long offset, long length, Bool remove,
                    Atom type, Atom *actual, int *format, unsigned long *count,
                    unsigned long *remaining, unsigned char **data) {
    if (!nanos) return window_property(display, w, a, offset, length, remove,
                                      type, actual, format, count, remaining, data);
    *actual = None;
    *format = *count = *remaining = 0;
    *data = NULL;
    return Success;
}

void *dlsym(void *lib, const char *name) {
    typeof(dlsym) *lookup = dlvsym(RTLD_NEXT, "dlsym", "GLIBC_2.2.5");
    void *target = lookup(lib, name);
    if (!target || strcmp(name, "XGetWindowProperty")) return target;
    window_property = target;
    return property;
}
#endif

// The observer writes packed vectors to a private stream. Route just that
// stream to the exchange page without serializing decimal floats in-game.
size_t fwrite(const void *data, size_t size, size_t count, FILE *stream) {
    if (!exchange && size == 1 && count >= 24) {
        float tag;
        memcpy(&tag, data, sizeof tag);
        if (tag == 1234567.f || tag == 1234568.f || tag == 1234569.f) exchange = stream;
    }
    if (stream != exchange) {
        typeof(fwrite) *next = dlsym(RTLD_NEXT, "fwrite");
        return next(data, size, count, stream);
    }
    if (size != 1 || count > 4092) __builtin_trap();
    if (io) memcpy(io + 4, data, count);
    return count;
}

char *getenv(const char *name) {
    if (!strcmp(name, "CUT_KEYS")) return keys;
    typeof(getenv) *next = dlsym(RTLD_NEXT, "getenv");
    return next(name);
}

int setenv(const char *name, const char *value, int overwrite) {
    if (strcmp(name, "CUT_ARM")) {
        typeof(setenv) *next = dlsym(RTLD_NEXT, "setenv");
        return next(name, value, overwrite);
    }
    // The last two executable frames are Main::iteration and its caller.
    // Check the pinned build's direct call and RIP-relative iterating++.
    void *stack[64];
    int n = backtrace(stack, 64);
    if (n < 6 || n == 64) abort();
    unsigned char *ret = stack[n - 4];
    if (ret[-5] != 0xe8 || memcmp(ret, "\x84\xc0\x74", 3)) abort();
    int32_t delta;
    memcpy(&delta, ret - 4, 4);
    unsigned char *entry = ret + delta;
    if (memcmp(entry + 24, "\x83\x05", 2) || entry[30] != 1 || entry[53] != 0xe8) abort();
    memcpy(&delta, entry + 26, 4);
    depth = (int *)(entry + 31 + delta);
    iteration = (void *)entry;
    armed = 1;
    return 0;
}

static void frame(void *page) {
    io = page;
    uint32_t input;
    memcpy(&input, page, sizeof input);
    for (int i = 7; i >= 0; --i, input >>= 4) keys[i] = "0123456789abcdef"[input & 15];
    atomic_store_explicit(&nanos, nanos + 16666667, memory_order_release);
    iteration();
}

static void checkpoint(clockid_t id) {
    armed = 0;
    if (id != CLOCK_MONOTONIC_RAW) abort();
    nanos = 1000000000ULL;
    // We intercepted the next frame's first clock read. Undo the one
    // increment already executed so the wrapper can enter at the prologue.
    if (!exchange || *depth != 1) abort();
    --*depth;
    preroll(frame, sizeof(uint32_t));
    FILE *f = fopen("entry", "w");
    if (!f) abort();
    fprintf(f, "%p %p %x %p\n", frame, __builtin_thread_pointer(), _mm_getcsr(), &gate);
    fclose(f);
    raise(SIGSTOP);
    // Continue the same checkpoint on the CPU as an independent control.
    unsigned char page[4096];
    while (read(STDIN_FILENO, page, 4) == 4) {
        memset(page + 4, 0, sizeof page - 4);
        frame(page);
        if (write(STDOUT_FILENO, page, sizeof page) != sizeof page) _exit(1);
    }
    _exit(0);
}

int clock_gettime(clockid_t id, struct timespec *out) {
    uint64_t t = nanos;
    if (t) {
        out->tv_sec = t / 1000000000;
        out->tv_nsec = t % 1000000000;
        return 0;
    }
    void *stack[4];
    if (armed && backtrace(stack, 4) == 4 && stack[2] == (unsigned char *)iteration + 58)
        checkpoint(id);
    // The fixed-fps player uses this clock for elapsed time. Don't count
    // disk loading, camera capture or a user's pause as game time. Leave
    // libc's startup and timed waits on their own clocks until the cut.
    if (id == CLOCK_MONOTONIC_RAW) {
        *out = (struct timespec){.tv_sec=1};
        return 0;
    }
    return syscall(SYS_clock_gettime, id, out);
}
