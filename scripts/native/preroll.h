// Run the lead-in on the desktop CPU, before the tracer sees either thread.
// The last observation is the browser's opening pose. No earlier inputs or
// frames are needed to enter the compiled interval.
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void preroll(void (*step)(void *), size_t width) {
    FILE *tape = fopen("prefix.bin", "rb");
    if (!tape) {
        if (errno != ENOENT) abort();
        return;
    }
    FILE *observations = fopen("prefix-frames.bin", "wb");
    if (!observations) abort();
    _Alignas(16) unsigned char page[4096];
    while (fread(page, width, 1, tape) == 1) {
        memset(page + width, 0, sizeof page - width);
        step(page);
        if (fwrite(page, sizeof page, 1, observations) != 1) abort();
    }
    if (ferror(tape) || fclose(tape) || fclose(observations)) abort();
}
