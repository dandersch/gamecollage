// Observe real pthread waits. Only the bookkeeping is serialized;
// the native reference still renders on separate Linux threads.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <link.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t parked = PTHREAD_COND_INITIALIZER;
static struct {
    pthread_barrier_t *address;
    unsigned count, waiting;
} barriers[64];
static struct {
    void *address;
    pthread_mutex_t *mutex;
    uint64_t pc, sp, bx, bp, r12, r13, r14, r15, fs;
} workers[64];
static unsigned pending, generations;

// A single-core recording machine must still exercise the worker path.
long sysconf(int name) {
    if (name == _SC_NPROCESSORS_ONLN && getenv("GUEST_CPUS")) return atoi(getenv("GUEST_CPUS"));
    typeof(sysconf) *query = dlsym(RTLD_NEXT, "sysconf");
    return query(name);
}

int pthread_barrier_init(pthread_barrier_t *p, const pthread_barrierattr_t *attr, unsigned count) {
    typeof(pthread_barrier_init) *init = dlsym(RTLD_NEXT, "pthread_barrier_init");
    int rc = init(p, attr, count);
    if (rc) return rc;
    pthread_mutex_lock(&lock);
    unsigned i = 0;
    while (i < 64 && barriers[i].address) i++;
    if (i == 64) abort();
    barriers[i] = (typeof(*barriers)){p, count, 0};
    pthread_mutex_unlock(&lock);
    return 0;
}

int pthread_barrier_destroy(pthread_barrier_t *p) {
    typeof(pthread_barrier_destroy) *destroy = dlsym(RTLD_NEXT, "pthread_barrier_destroy");
    int rc = destroy(p);
    pthread_mutex_lock(&lock);
    if (!rc) for (unsigned i = 0; i < 64; i++) if (barriers[i].address == p) barriers[i].address = NULL;
    pthread_mutex_unlock(&lock);
    return rc;
}

static void remove_worker(unsigned i) {
    // Preserve the arrival order of other pools, including condition queues.
    pending--;
    memmove(workers + i, workers + i + 1, (pending - i) * sizeof *workers);
}

int arrive(void *p, pthread_mutex_t *mutex, const uint64_t *r) {
    typeof(pthread_cond_wait) *sleep_on = NULL;
    if (mutex) {
        sleep_on = dlsym(RTLD_NEXT, "pthread_cond_wait");
        // Ignore the recorder's own condition and waits inside libraries
        // such as SDL. We can only lift callers in the main executable.
        Dl_info info;
        struct link_map *map;
        if (p == &parked || !dladdr1((void *)r[1], &info, (void **)&map, RTLD_DL_LINKMAP) || map->l_prev)
            return sleep_on(p, mutex);
    }
    pthread_mutex_lock(&lock);
    unsigned i = 0;
    if (!mutex) while (i < 64 && barriers[i].address != p) i++;
    if (i == 64 || pending == 64) abort();
    if (!mutex && ++barriers[i].waiting == barriers[i].count) {
        barriers[i].waiting = 0;
        generations++;
        for (unsigned j = pending; j--;) if (workers[j].address == p) remove_worker(j);
    } else {
        workers[pending++] = (typeof(*workers)){p, mutex, r[1], r[2], r[3], r[5], r[12], r[13], r[14], r[15], r[16]};
        pthread_cond_signal(&parked);
    }
    pthread_mutex_unlock(&lock);
    if (!mutex) {
        typeof(pthread_barrier_wait) *wait = dlsym(RTLD_NEXT, "pthread_barrier_wait");
        return wait(p);
    }
    int rc = sleep_on(p, mutex);
    pthread_mutex_lock(&lock);
    for (unsigned j = 0; j < pending; j++) if (workers[j].fs == r[16]) {
        remove_worker(j);
        break;
    }
    pthread_mutex_unlock(&lock);
    return rc;
}

unsigned thread_checkpoint(FILE *out) {
    unsigned expected = atoi(getenv("GUEST_WORKERS"));
    pthread_mutex_lock(&lock);
    // A worker may still be returning from the end barrier when the
    // renderer presents. Wait for its next start barrier, not a timeout.
    while (pending < expected) pthread_cond_wait(&parked, &lock);
    if (pending != expected || !pending) abort();
    if (out) {
        for (unsigned i = 0; i < 64; i++) if (barriers[i].address) {
            uint64_t pair[] = {(uintptr_t)barriers[i].address, barriers[i].count};
            if (fwrite(pair, sizeof pair, 1, out) != 1) abort();
        }
        uint64_t end[] = {0, pending};
        if (fwrite(end, sizeof end, 1, out) != 1 || fwrite(workers, sizeof *workers, pending, out) != pending) abort();
    }
    unsigned n = generations;
    generations = 0;
    pthread_mutex_unlock(&lock);
    return n;
}
