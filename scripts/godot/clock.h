// Use the same elapsed time and random seed inputs in both launches.
// Independent RandomPCG generators don't inherit the main GDScript seed.
static _Atomic uint64_t nanos;
static const uint64_t tick_ns = 16666667;

int gettimeofday(struct timeval *tv, void *tz) {
    uint64_t t = nanos;
    tv->tv_sec = 1700000000 + t / 1000000000;
    tv->tv_usec = t % 1000000000 / 1000;
    return 0;
}
