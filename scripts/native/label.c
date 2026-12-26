// Build-time only. Bake a previously unseen SDL_ttf call into two immutable
// SDL surfaces at the guest addresses chosen by the profiler.
#include <SDL2/SDL.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern int TTF_Init(void);
extern void *TTF_OpenFontRW(SDL_RWops *, int, int);
extern SDL_Surface *TTF_RenderUTF8_Blended(void *, const char *, SDL_Color);
extern int TTF_SizeUTF8(void *, const char *, int *, int *);

static size_t size(SDL_Surface *s) {
    return sizeof *s + sizeof *s->format + (size_t)s->pitch * s->h;
}

static void emit(SDL_Surface *s, uintptr_t base) {
    SDL_Surface *copy = calloc(1, size(s));
    if (!copy || s->format->BytesPerPixel != 4 || s->format->palette) exit(2);
    copy->w = s->w;
    copy->h = s->h;
    copy->pitch = s->pitch;
    copy->flags = s->flags;
    copy->clip_rect = s->clip_rect;
    copy->refcount = 1;
    SDL_PixelFormat *format = (SDL_PixelFormat *)(copy + 1);
    *format = *s->format;
    format->next = NULL;
    char *pixels = (char *)(format + 1);
    for (int i = 0; i < s->h; i++)
        memcpy(pixels + i * s->pitch, (char *)s->pixels + i * s->pitch, s->w * 4);
    copy->format = (SDL_PixelFormat *)(base + sizeof *copy);
    copy->pixels = (void *)(base + sizeof *copy + sizeof *format);
    if (fwrite(copy, 1, size(s), stdout) != size(s)) exit(2);
    free(copy);
}

int main(int argc, char **argv) {
    if (argc != 5 || TTF_Init()) return 2;
    size_t n;
    char *bytes = SDL_LoadFile(argv[1], &n);
    if (!bytes || n < 5 || n > INT32_MAX) return 2;
    int points;
    memcpy(&points, bytes, 4);
    void *font = TTF_OpenFontRW(SDL_RWFromConstMem(bytes + 4, n - 4), 1, points);
    uint32_t base = strtoul(argv[2], NULL, 10), packed = strtoul(argv[3], NULL, 10);
    SDL_Color color;
    memcpy(&color, &packed, 4);
    int w, h;
    if (!font || TTF_SizeUTF8(font, argv[4], &w, &h)) return 2;
    SDL_Surface *s = TTF_RenderUTF8_Blended(font, argv[4], color);
    if (!s) return 2;
    SDL_Surface *rgba = SDL_ConvertSurfaceFormat(s, SDL_PIXELFORMAT_RGBA32, 0);
    if (!rgba) return 2;
    uint32_t header[] = {base + size(s), w, h};
    if (!fwrite(header, sizeof header, 1, stdout)) return 2;
    emit(s, base);
    emit(rgba, header[0]);
    return fflush(stdout) != 0;
}
