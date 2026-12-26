// Observe an SDL2 OpenGL compatibility context at the same instant as the
// CPU. Give texture and buffer contents page-aligned backing in the captured
// process so normal memory profiling also slices graphics resources.
#define _GNU_SOURCE
#define GL_GLEXT_PROTOTYPES
#include <SDL2/SDL.h>
#include <SDL2/SDL_opengl.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define REAL(name) ((typeof(&name))dlsym(RTLD_NEXT, #name))
static GLuint textures[4096], buffers[4096];
static unsigned ntex, nbuf;

static void require(int ok, const char *why) {
    if (!ok) {
        fprintf(stderr, "OpenGL capture: %s\n", why);
        _exit(2);
    }
}

static void *backing(size_t size) {
    void *p = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_ANONYMOUS | MAP_PRIVATE, -1, 0);
    require(p != MAP_FAILED, "could not map resource");
    return p;
}

// Save font inputs privately. The profiler can ask the original SDL_ttf
// library for strings that have never been rendered at the cut.
void *TTF_OpenFontRW(SDL_RWops *rw, int close, int size) {
    if (!getenv("SNAPSHOT") || *getenv("SNAPSHOT") != '1') return REAL(TTF_OpenFontRW)(rw, close, size);
    require(rw && rw->type == SDL_RWOPS_MEMORY_RO && !close, "expected a resident font");
    const uint8_t *start = rw->hidden.mem.here;
    size_t n = rw->hidden.mem.stop - start;
    void *font = REAL(TTF_OpenFontRW)(rw, close, size);
    if (font) {
        char name[64];
        snprintf(name, sizeof name, "%lu.font", (uintptr_t)font);
        FILE *f = fopen(name, "wb");
        require(f && fwrite(&size, 4, 1, f) && fwrite(start, 1, n, f) == n && !fclose(f), "saving font");
    }
    return font;
}

// Keep the audio callback out of the checkpoint and the reference runs.
int SDL_OpenAudio(SDL_AudioSpec *desired, SDL_AudioSpec *obtained) {
    (void)desired;
    (void)obtained;
    return -1;
}

static void remember(GLuint *names, unsigned *count, GLsizei n, const GLuint *ids) {
    for (int i = 0; i < n; i++) {
        unsigned j = 0;
        while (j < *count && names[j] != ids[i]) j++;
        if (j != *count) continue; // Drivers can recycle deleted names.
        require(*count < 4096, "too many resources");
        names[(*count)++] = ids[i];
    }
}

void glGenTextures(GLsizei n, GLuint *ids) {
    REAL(glGenTextures)(n, ids);
    remember(textures, &ntex, n, ids);
}

void glGenBuffers(GLsizei n, GLuint *ids) {
    REAL(glGenBuffers)(n, ids);
    remember(buffers, &nbuf, n, ids);
}

void *SDL_GL_GetProcAddress(const char *name) {
    void *p = REAL(SDL_GL_GetProcAddress)(name);
    if (!p) return NULL;
    if (!strcmp(name, "glGenBuffersARB") || !strcmp(name, "glGenBuffers")) p = glGenBuffers;
    FILE *f = fopen("procedures.txt", "a");
    require(f != NULL, "cannot record procedure addresses");
    fprintf(f, "%p %s\n", p, name);
    fclose(f);
    return p;
}

static GLint integer(GLenum name) {
    GLint value;
    glGetIntegerv(name, &value);
    return value;
}

static void vector(FILE *f, const char *name, const GLfloat *v, int n) {
    fprintf(f, "\"%s\":[", name);
    for (int i = 0; i < n; i++) fprintf(f, "%s%.9g", i ? "," : "", v[i]);
    fprintf(f, "],");
}

void gpu_snapshot(void) {
    FILE *f = fopen("gpu.json", "w");
    require(f != NULL, "cannot record GPU state");
    GLint tex = integer(GL_TEXTURE_BINDING_2D), buf = integer(GL_ARRAY_BUFFER_BINDING);
    require(integer(GL_ACTIVE_TEXTURE) == GL_TEXTURE0 && !integer(GL_FRAMEBUFFER_BINDING),
            "expected the window framebuffer and texture unit zero");
    fprintf(f, "{\"tex\":%d,\"vbo\":%d,\"ebo\":%d,\"mode\":%d,\"enabled\":[",
            tex, buf, integer(GL_ELEMENT_ARRAY_BUFFER_BINDING), integer(GL_MATRIX_MODE));
    GLenum caps[] = {GL_DEPTH_TEST, GL_CULL_FACE, GL_TEXTURE_2D, GL_BLEND, GL_LIGHTING,
                     GL_LIGHT0, GL_LIGHT1, GL_NORMALIZE, GL_COLOR_MATERIAL, GL_ALPHA_TEST,
                     GL_VERTEX_ARRAY, GL_NORMAL_ARRAY, GL_TEXTURE_COORD_ARRAY, GL_COLOR_ARRAY};
    const char *sep = "";
    for (size_t i = 0; i < sizeof caps / sizeof *caps; ++i) {
        if (glIsEnabled(caps[i])) {
            fprintf(f, "%s%u", sep, caps[i]);
            sep = ",";
        }
    }
    fprintf(f, "],\"depth\":%d,\"blend\":[%d,%d],\"face\":%d,\"winding\":%d,",
            integer(GL_DEPTH_FUNC), integer(GL_BLEND_SRC), integer(GL_BLEND_DST),
            integer(GL_CULL_FACE_MODE), integer(GL_FRONT_FACE));
    fprintf(f, "\"separateSpecular\":%d,", integer(GL_LIGHT_MODEL_COLOR_CONTROL) == GL_SEPARATE_SPECULAR_COLOR);
    GLfloat a[16];
    glGetFloatv(GL_MODELVIEW_MATRIX, a); vector(f, "model", a, 16);
    glGetFloatv(GL_PROJECTION_MATRIX, a); vector(f, "projection", a, 16);
    glGetFloatv(GL_TEXTURE_MATRIX, a); vector(f, "texture", a, 16);
    glGetFloatv(GL_CURRENT_COLOR, a); vector(f, "color", a, 4);
    glGetFloatv(GL_LIGHT_MODEL_AMBIENT, a); vector(f, "ambient", a, 4);
    glGetFloatv(GL_COLOR_CLEAR_VALUE, a); vector(f, "clear", a, 4);
    fprintf(f, "\"textures\":{");
    sep = "";
    for (unsigned i = 0; i < ntex; i++) {
        GLuint name = textures[i];
        if (!glIsTexture(name)) continue;
        glBindTexture(GL_TEXTURE_2D, name);
        GLint w, h, s, t, min, mag, luminance;
        glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_WIDTH, &w);
        glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_HEIGHT, &h);
        if (!w || !h) continue;
        glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_LUMINANCE_SIZE, &luminance);
        glGetTexParameteriv(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, &s);
        glGetTexParameteriv(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, &t);
        glGetTexParameteriv(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, &min);
        glGetTexParameteriv(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, &mag);
        uint8_t *p = backing((size_t)w * h * 4);
        glGetTexImage(GL_TEXTURE_2D, 0, GL_RGBA, GL_UNSIGNED_BYTE, p);
        // glGetTexImage returns L,0,0,A; a legacy texture lookup samples L,L,L,A.
        if (luminance) for (size_t j = 0; j < (size_t)w * h * 4; j += 4) p[j + 1] = p[j + 2] = p[j];
        fprintf(f, "%s\"%u\":[%lu,%d,%d,%d,%d,%d,%d]", sep, name, (uintptr_t)p, w, h, s, t, min, mag);
        sep = ",";
    }
    glBindTexture(GL_TEXTURE_2D, tex);
    fprintf(f, "},\"buffers\":{");
    sep = "";
    for (unsigned i = 0; i < nbuf; i++) {
        GLuint name = buffers[i];
        if (!glIsBuffer(name)) continue;
        glBindBuffer(GL_ARRAY_BUFFER, name);
        GLint size;
        glGetBufferParameteriv(GL_ARRAY_BUFFER, GL_BUFFER_SIZE, &size);
        if (!size) continue;
        void *p = backing(size);
        glGetBufferSubData(GL_ARRAY_BUFFER, 0, size, p);
        fprintf(f, "%s\"%u\":[%lu,%d]", sep, name, (uintptr_t)p, size);
        sep = ",";
    }
    glBindBuffer(GL_ARRAY_BUFFER, buf);
    fprintf(f, "}}\n");
    require(!fclose(f) && glGetError() == GL_NO_ERROR, "invalid state or readback");
}

void *gpu_pixels(int w, int h) {
    size_t pitch = (size_t)w * 4;
    uint8_t *p = backing(pitch * h), row[pitch];
    glReadPixels(0, 0, w, h, GL_BGRA, GL_UNSIGNED_BYTE, p);
    for (int y = 0; y < h / 2; ++y) {
        uint8_t *a = p + y * pitch, *b = p + (h - 1 - y) * pitch;
        memcpy(row, a, pitch);
        memcpy(a, b, pitch);
        memcpy(b, row, pitch);
    }
    return p;
}

// Compare what the native renderer submitted, independently of differences
// in triangle rasterization and filtering between Mesa and the browser.
static uint32_t draws[4096][7], count;
static void draw(GLenum mode, GLint first, GLsizei n, GLenum type) {
    require(count < 4096, "too many draws");
    uint32_t call[] = {mode, first, n, type, integer(GL_TEXTURE_BINDING_2D),
                       integer(GL_ARRAY_BUFFER_BINDING), integer(GL_ELEMENT_ARRAY_BUFFER_BINDING)};
    memcpy(draws[count++], call, sizeof call);
}

void glDrawArrays(GLenum mode, GLint first, GLsizei n) {
    draw(mode, first, n, 0);
    REAL(glDrawArrays)(mode, first, n);
}

void glDrawElements(GLenum mode, GLsizei n, GLenum type, const void *indices) {
    draw(mode, (uintptr_t)indices, n, type);
    REAL(glDrawElements)(mode, n, type, indices);
}

void gpu_trace(FILE *out) {
    if (out) {
        uint32_t size = count * sizeof *draws;
        require(fwrite(&size, 4, 1, out) == 1 && fwrite(draws, 1, size, out) == size, "trace failed");
    }
    count = 0;
}
