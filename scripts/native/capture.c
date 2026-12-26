// Loaded only in the guest. Keep Linux, libc, the game's own renderer and
// SDL's pixel conversion; drive the clock and keyboard deterministically.
#define _GNU_SOURCE
#include <SDL2/SDL.h>
#include <ctype.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#ifdef CAPTURE_THREADS
#include <valgrind/callgrind.h>
unsigned thread_checkpoint(FILE *out);
#endif

uint64_t registers[64];
static uint32_t cut, frame, ticks, tick_step, want, held, nkeys, codes[32], nwatch;
static struct { uint32_t offset, size, indirect, skip, stack; } watch[32];
static FILE *trace;
static const void *pixels;
static int width, height, capture, directory, bpp = 4;
static uintptr_t stack_end;

static void check(int ok, const char *message) {
    if (!ok) {
        fprintf(stderr, "capture: %s\n", message);
        _exit(2);
    }
}

static void save(FILE *f, const void *data, size_t length) {
    check(fwrite(data, 1, length, f) == length, "write failed");
}

#if defined(CAPTURE_GL) || defined(CAPTURE_AL)
// Linux can coalesce adjacent anonymous mappings. Bound each driver copy
// with unreadable pages so the slicer's neighbor rule can't pull an unused
// shader, texture, buffer or sound into the cut. Neither guard is saved.
void *backing(size_t size) {
    const size_t page = 4096;
    size = (size + page - 1) & ~(page - 1);
    uint8_t *p = mmap(NULL, size + 2 * page, PROT_NONE, MAP_ANONYMOUS | MAP_PRIVATE, -1, 0);
    check(p != MAP_FAILED && !mprotect(p + page, size, PROT_READ | PROT_WRITE), "cannot map resource");
    return p + page;
}
#endif

// Preserve the position of open replay writers for header backpatches.
// No content or file descriptor crosses the browser boundary.
static struct {
    FILE *file;
    char *name;
} writers[32];

FILE *fopen(const char *path, const char *mode) {
    typeof(fopen) *open_file = dlsym(RTLD_NEXT, "fopen");
    // Some packages bake their data directory into the executable instead
    // of accepting it as an argument. Read it from the private installation.
    const char *root = getenv("GUEST_ROOT");
    if (root && mode[0] == 'r' && !strncmp(path, "/usr/share/", 11)) {
        char guest[strlen(root) + strlen(path) + 1];
        strcpy(guest, root);
        return open_file(strcat(guest, path), mode);
    }
    FILE *f = open_file(path, mode);
    const char *home = getenv("HOME");
    if (capture && f && mode[0] == 'w' && home && !strncmp(path, home, strlen(home)) && path[strlen(home)] == '/') {
        unsigned i = 0;
        while (i < 32 && writers[i].file) i++;
        check(i < 32, "too many open writers");
        writers[i].file = f;
        writers[i].name = strdup(path);
    }
    return f;
}

int fclose(FILE *f) {
    typeof(fclose) *close_file = dlsym(RTLD_NEXT, "fclose");
    for (int i = 0; i < 32; i++) if (writers[i].file == f) {
        writers[i].file = NULL;
        free(writers[i].name);
    }
    return close_file(f);
}

__attribute__((constructor)) static void start(int argc, char **argv) {
    (void)argc;
    stack_end = (uintptr_t)argv;
    // A little-endian header followed by one requested key mask per frame.
    check(fread(&cut, 4, 1, stdin) && fread(&tick_step, 4, 1, stdin) && tick_step &&
          fread(&nkeys, 4, 1, stdin) && nkeys <= 32 &&
          fread(codes, 4, nkeys, stdin) == nkeys && fread(&nwatch, 4, 1, stdin) &&
          nwatch <= 32 && fread(watch, sizeof *watch, nwatch, stdin) == nwatch &&
          fread(&want, 4, 1, stdin), "bad input plan");
    capture = getenv("SNAPSHOT") && *getenv("SNAPSHOT") == '1';
    directory = open(".", O_RDONLY | O_DIRECTORY);
    trace = fopen("frames.bin", "wb");
    check(trace != NULL, "cannot open frame trace");
}

Uint32 SDL_GetTicks(void) { return ticks += tick_step; }
void SDL_Delay(Uint32 ms) { ticks += ms; }
clock_t clock(void) { return ticks * (CLOCKS_PER_SEC / 1000); }
time_t time(time_t *t) {
    time_t now = 1700000000 + ticks / 1000;
    if (t) *t = now;
    return now;
}

// libstdc++ std::chrono::system_clock::now(), often used to seed a game.
int64_t _ZNSt6chrono3_V212system_clock3nowEv(void) {
    return 1700000000000000000LL + ticks * 1000000LL;
}

// For plans with at most 30 keys the high bits encode one typed
// character or a left click, not a simultaneously held keyboard mask.
static int button;
Uint32 SDL_GetMouseState(int *x, int *y) {
    typeof(SDL_GetMouseState) *mouse = dlsym(RTLD_NEXT, "SDL_GetMouseState");
    return button ? SDL_BUTTON_LMASK : mouse(x, y);
}

int SDL_PollEvent(SDL_Event *event) {
    if (nkeys <= 30 && want >> 30) {
        if (!event) return 1;
        if (want >> 31) {
            button = !button;
            *event = (SDL_Event){.button = {
                .type = button ? SDL_MOUSEBUTTONDOWN : SDL_MOUSEBUTTONUP, .timestamp = ticks,
                .button = SDL_BUTTON_LEFT, .state = button, .clicks = 1, .x = (want >> 15) & 32767, .y = want & 32767,
            }};
        } else {
            *event = (SDL_Event){.text = {.type = SDL_TEXTINPUT, .timestamp = ticks, .text = {(char)want}}};
        }
        if (!button) want = held;
        return 1;
    }
    if (held == want) return 0;
    if (!event) return 1;
    unsigned i = __builtin_ctz(held ^ want);
    held ^= 1u << i;
    int down = (held >> i) & 1;
    *event = (SDL_Event){.key = {
        .type = down ? SDL_KEYDOWN : SDL_KEYUP, .timestamp = ticks, .state = down,
        .keysym = {.scancode = codes[i], .sym = SDL_GetKeyFromScancode(codes[i])},
    }};
    return 1;
}

int SDL_UpdateTexture(SDL_Texture *texture, const SDL_Rect *rect, const void *src, int pitch) {
    Uint32 format;
    check(!SDL_QueryTexture(texture, &format, NULL, &width, &height), "cannot query texture");
    bpp = format == SDL_PIXELFORMAT_RGB565 ? 2 : 4;
    check((bpp == 2 || format == SDL_PIXELFORMAT_RGB888 || format == SDL_PIXELFORMAT_ARGB8888) &&
          !rect && pitch == width * bpp, "expected a full RGB565 or XRGB/ARGB8888 texture");
    pixels = src;
    typeof(SDL_UpdateTexture) *update = dlsym(RTLD_NEXT, "SDL_UpdateTexture");
    return update(texture, rect, src, pitch);
}

// This private image is a build input, never a web file. Preserve full
// pointers even when the browser will store the pages at lower addresses.
static void snapshot(uintptr_t base) {
    // A game can chdir to its data directory before reaching the cut.
    FILE *out = fdopen(openat(directory, "snapshot.bin", O_WRONLY | O_CREAT | O_TRUNC, 0600), "wb");
    FILE *maps = fopen("/proc/self/maps", "r");
    check(out && maps, "cannot snapshot guest");
    // glibc's C locale tables share an executable mapping. Copy just the
    // tables, including their signed-char prefixes, not the library code.
    static struct {
        uint16_t *classes;
        int32_t *upper;
        uint16_t flags[384];
        int32_t letters[384];
        char names[32][32];
    } locale __attribute__((aligned(4096)));
    memcpy(locale.flags, *__ctype_b_loc() - 128, sizeof locale.flags);
    memcpy(locale.letters, *__ctype_toupper_loc() - 128, sizeof locale.letters);
    locale.classes = locale.flags + 128;
    locale.upper = locale.letters + 128;
    // Switching away writes glibc's current rand() cursor into the state
    // header. Restore it immediately so the native continuation is unchanged.
    char temporary[128];
    char *random_state = initstate(1, temporary, sizeof temporary);
    check(random_state && setstate(random_state), "cannot save random state");
    uint64_t header[] = {base, (uintptr_t)pixels, width, height, ticks, held,
                         (uintptr_t)&locale.classes, (uintptr_t)&locale.upper, (uintptr_t)random_state, bpp};
    save(out, header, sizeof header);
    save(out, registers, sizeof registers);
#ifdef CAPTURE_THREADS
    thread_checkpoint(out);
#endif
    for (unsigned i = 0; i < nkeys; ++i) {
        const char *name = SDL_GetScancodeName(codes[i]);
        check(strlen(name) < sizeof locale.names[i], "key name too long");
        strcpy(locale.names[i], name);
        uint64_t key[] = {SDL_GetKeyFromScancode(codes[i]), (uintptr_t)locale.names[i]};
        save(out, key, sizeof key);
    }
    for (unsigned i = 0; i < 32; i++) if (writers[i].file) {
        uint64_t writer[] = {(uintptr_t)writers[i].file, (uintptr_t)writers[i].name, ftell(writers[i].file)};
        save(out, writer, sizeof writer);
    }
    save(out, (uint64_t[3]){0}, 3 * sizeof(uint64_t));
    char line[1024], perms[5];
    uintptr_t lo, hi;
    while (fgets(line, sizeof line, maps)) {
        if (sscanf(line, "%lx-%lx %4s", &lo, &hi, perms) != 3 || perms[0] != 'r') continue;
        // The RV64 executable shares its RX mapping with read-only data.
        if (perms[2] == 'x' && lo != base) continue;
        if (strstr(line, "[vvar")) continue; // kernel pages, not process state
        uint64_t range[] = {lo, hi - lo};
        save(out, range, sizeof range);
        uintptr_t sp = registers[2];
        if (lo <= sp && sp < hi) {
            // Keep live frames, never the recorder's stack or the process's
            // command line, auxiliary vector and environment at startup.
            check(sp <= stack_end && stack_end < hi, "unexpected stack layout");
            check(!fseek(out, sp - lo, SEEK_CUR), "stack seek failed");
            save(out, (void *)sp, stack_end - sp);
            // The stack may be the last mapping. A seek alone doesn't extend a file.
            check(!fseek(out, hi - stack_end - 1, SEEK_CUR) && !fputc(0, out), "stack seek failed");
        } else {
            save(out, (void *)lo, hi - lo);
        }
    }
    fclose(maps);
    check(!fclose(out), "incomplete snapshot");
}

#ifdef CAPTURE_AL
void audio_step(uint32_t ticks);
void audio_snapshot(void);
void audio_trace(FILE *out);
#endif

#ifdef CAPTURE_GL
void gpu_snapshot(void);
void *gpu_pixels(int w, int h);
void gpu_trace(FILE *out);

void present(SDL_Window *window) {
    SDL_GL_GetDrawableSize(window, &width, &height);
    if (frame + 1 == cut) {
        pixels = gpu_pixels(width, height);
        if (capture) gpu_snapshot();
    }
#else
void present(SDL_Renderer *renderer) {
    typeof(SDL_RenderPresent) *render = dlsym(RTLD_NEXT, "SDL_RenderPresent");
    render(renderer);
    if (!pixels) return; // Window setup can present an empty renderer.
#endif
#ifdef CAPTURE_AL
    audio_step(ticks);
    if (frame + 1 == cut && capture) audio_snapshot();
#endif
    Dl_info info;
    check(dladdr((void *)registers[1], &info), "missing game return address");
    if (++frame == cut && capture) snapshot((uintptr_t)info.dli_fbase);
    if (frame >= cut) {
#ifdef CAPTURE_THREADS
        if (frame == cut) CALLGRIND_START_INSTRUMENTATION;
        unsigned generations = thread_checkpoint(NULL);
        save(trace, &generations, 4);
#endif
        save(trace, &ticks, 4);
        for (unsigned i = 0; i < nwatch; ++i) {
            uintptr_t base = (uintptr_t)info.dli_fbase;
            if (watch[i].stack) {
                base = registers[2];
                check(base + watch[i].offset + sizeof(void *) <= stack_end, "invalid stack observation");
            }
            void *data = (void *)(base + watch[i].offset);
            if (watch[i].indirect) memcpy(&data, data, sizeof data);
            check(data != NULL, "unavailable object");
            data = (char *)data + watch[i].skip;
            if (watch[i].indirect == 2) memcpy(&data, data, sizeof data);
            check(data != NULL, "unavailable member");
            save(trace, data, watch[i].size);
        }
        if (pixels && bpp == 2) {
            static void *converted;
            if (!converted) converted = malloc(width * height * 4);
            check(converted && !SDL_ConvertPixels(width, height, SDL_PIXELFORMAT_RGB565, pixels, width * 2,
                  SDL_PIXELFORMAT_ARGB8888, converted, width * 4), "cannot convert RGB565");
            save(trace, converted, width * height * 4);
        } else if (pixels) save(trace, pixels, width * height * 4);
    }
    int more = fread(&want, 4, 1, stdin);
#ifdef CAPTURE_GL
    gpu_trace(frame > cut ? trace : NULL);
    if (!more) {
        // One post-cut raster sample per branch for cross-driver comparisons.
        FILE *f = fopen("last.bgra", "wb");
        check(f != NULL, "cannot save native reference");
        save(f, gpu_pixels(width, height), width * height * 4);
        check(!fclose(f), "incomplete native reference");
    }
    typeof(SDL_GL_SwapWindow) *swap = dlsym(RTLD_NEXT, "SDL_GL_SwapWindow");
    swap(window);
#endif
#ifdef CAPTURE_AL
    audio_trace(frame > cut ? trace : NULL);
#endif
    pixels = NULL;
    if (!more) _exit(fclose(trace) ? 2 : 0);
}
