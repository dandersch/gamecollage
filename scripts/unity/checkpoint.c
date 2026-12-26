#include <signal.h>
#include <stdio.h>
#include <xmmintrin.h>

void checkpoint(void *pc) {
    FILE *f = fopen("entry", "w");
    fprintf(f, "%p %p %x\n", pc, __builtin_thread_pointer(), _mm_getcsr());
    fclose(f);
    raise(SIGSTOP);
}
