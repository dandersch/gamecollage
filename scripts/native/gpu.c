// Observe an SDL2 OpenGL context at the same instant as the CPU. Give
// shaders, textures and buffers page-aligned backing in the captured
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
#include <unistd.h>

#define REAL(name) ((typeof(&name))dlsym(RTLD_NEXT, #name))
#define UNITS 16
static GLuint textures[4096], buffers[4096], programs[4096];
static unsigned ntex, nbuf, nprog, units = 1;

static void require(int ok, const char *why) {
    if (!ok) {
        fprintf(stderr, "OpenGL capture: %s\n", why);
        _exit(2);
    }
}

void *backing(size_t size);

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

void glLinkProgram(GLuint program) {
    REAL(glLinkProgram)(program);
    remember(programs, &nprog, 1, &program);
}

void glActiveTexture(GLenum unit) {
    REAL(glActiveTexture)(unit);
    require(unit >= GL_TEXTURE0 && unit < GL_TEXTURE0 + UNITS, "too many texture units");
    if (unit - GL_TEXTURE0 >= units) units = unit - GL_TEXTURE0 + 1;
}

void *SDL_GL_GetProcAddress(const char *name) {
    void *p = REAL(SDL_GL_GetProcAddress)(name);
    if (!p) return NULL;
    if (!strcmp(name, "glGenBuffersARB") || !strcmp(name, "glGenBuffers")) p = glGenBuffers;
    if (!strcmp(name, "glGenTextures")) p = glGenTextures;
    if (!strcmp(name, "glLinkProgram")) p = glLinkProgram;
    if (!strcmp(name, "glActiveTexture")) p = glActiveTexture;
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

static void values(FILE *f, const GLfloat *v, int n) {
    fputc('[', f);
    for (int i = 0; i < n; i++) fprintf(f, "%s%.9g", i ? "," : "", v[i]);
    fputc(']', f);
}

static void vector(FILE *f, const char *name, GLenum key, int n) {
    GLfloat a[16];
    glGetFloatv(key, a);
    fprintf(f, "\"%s\":", name);
    values(f, a, n);
    fputc(',', f);
}

// Shader source is driver data too. It becomes a dependency only when the
// lifted code uses the program. Re-link by attribute index and uniform name:
// desktop uniform locations are opaque and can differ in the browser.
static void program(FILE *f, GLuint id) {
    GLuint shaders[2];
    GLint n, size;
    GLenum type;
    char name[1024];
    glGetProgramiv(id, GL_ATTACHED_SHADERS, &n);
    require(n == 2, "expected attached vertex and fragment shaders");
    glGetAttachedShaders(id, 2, NULL, shaders);
    fprintf(f, "\"%u\":{\"stages\":[", id);
    for (int i = 0; i < n; ++i) {
        GLint stage;
        glGetShaderiv(shaders[i], GL_SHADER_TYPE, &stage);
        glGetShaderiv(shaders[i], GL_SHADER_SOURCE_LENGTH, &size);
        require(size > 1 && (stage == GL_VERTEX_SHADER || stage == GL_FRAGMENT_SHADER), "unsupported shader");
        char *source = backing(size);
        glGetShaderSource(shaders[i], size, NULL, source);
        fprintf(f, "%s[%d,%lu,%d]", i ? "," : "", stage, (uintptr_t)source, size - 1);
    }
    fprintf(f, "],\"inputs\":{");
    glGetProgramiv(id, GL_ACTIVE_ATTRIBUTES, &n);
    for (int i = 0; i < n; ++i) {
        glGetActiveAttrib(id, i, sizeof name, NULL, &size, &type, name);
        GLint loc = glGetAttribLocation(id, name);
        require(loc >= 0 && size == 1, "unsupported attribute");
        fprintf(f, "%s\"%s\":%d", i ? "," : "", name, loc);
    }
    fprintf(f, "},\"uniforms\":{");
    glGetProgramiv(id, GL_ACTIVE_UNIFORMS, &n);
    for (int i = 0; i < n; ++i) {
        glGetActiveUniform(id, i, sizeof name, NULL, &size, &type, name);
        GLint loc = glGetUniformLocation(id, name);
        require(loc >= 0 && size == 1, "unsupported uniform array or block");
        fprintf(f, "%s\"%d\":[\"%s\",%u,", i ? "," : "", loc, name, type);
        if (type == GL_INT || type == GL_SAMPLER_2D || type == GL_SAMPLER_CUBE) {
            GLint v;
            glGetUniformiv(id, loc, &v);
            fprintf(f, "[%d]", v);
        } else {
            GLfloat a[16];
            require(type == GL_FLOAT_MAT4 || type == GL_FLOAT_MAT3 || type == GL_FLOAT_VEC4, "uniform type");
            glGetUniformfv(id, loc, a);
            values(f, a, type == GL_FLOAT_MAT4 ? 16 : type == GL_FLOAT_MAT3 ? 9 : 4);
        }
        fputc(']', f);
    }
    fprintf(f, "}}");
}

static void bindings(GLuint unit, GLint *pair) {
    glGetIntegeri_v(GL_TEXTURE_BINDING_2D, unit, pair);
    glGetIntegeri_v(GL_TEXTURE_BINDING_CUBE_MAP, unit, pair + 1);
}

static void pipeline(FILE *f) {
    fprintf(f, "\"program\":%d,\"vao\":%d,\"unit\":%d,\"units\":[", integer(GL_CURRENT_PROGRAM),
            integer(GL_VERTEX_ARRAY_BINDING), integer(GL_ACTIVE_TEXTURE) - GL_TEXTURE0);
    for (unsigned i = 0; i < units; ++i) {
        GLint pair[2];
        bindings(i, pair);
        fprintf(f, "%s[%d,%d]", i ? "," : "", pair[0], pair[1]);
    }
    fprintf(f, "],\"inputs\":[");
    GLint count = integer(GL_MAX_VERTEX_ATTRIBS);
    for (int i = 0; i < count; ++i) {
        GLint enabled, vbo, size, type, stride, normalized;
        void *offset;
        GLfloat value[4];
        glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_ENABLED, &enabled);
        glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_BUFFER_BINDING, &vbo);
        glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_SIZE, &size);
        glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_TYPE, &type);
        glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_STRIDE, &stride);
        glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_NORMALIZED, &normalized);
        glGetVertexAttribPointerv(i, GL_VERTEX_ATTRIB_ARRAY_POINTER, &offset);
        glGetVertexAttribfv(i, GL_CURRENT_VERTEX_ATTRIB, value);
        fprintf(f, "%s{\"enabled\":%d,\"pointer\":[%d,%d,%d,%d,%lu,%d],\"value\":",
                i ? "," : "", enabled, vbo, size, type, stride, (uintptr_t)offset, normalized);
        values(f, value, 4);
        fputc('}', f);
    }
    fprintf(f, "],\"programs\":{");
    const char *sep = "";
    for (unsigned i = 0; i < nprog; ++i) if (glIsProgram(programs[i])) {
        fputs(sep, f);
        program(f, programs[i]);
        sep = ",";
    }
    fprintf(f, "},");
    require(glGetError() == GL_NO_ERROR, "invalid core pipeline state");
}

void gpu_snapshot(void) {
    FILE *f = fopen("gpu.json", "w");
    require(f != NULL, "cannot record GPU state");
    GLint tex = integer(GL_TEXTURE_BINDING_2D), buf = integer(GL_ARRAY_BUFFER_BINDING);
    require((nprog || integer(GL_ACTIVE_TEXTURE) == GL_TEXTURE0) && !integer(GL_FRAMEBUFFER_BINDING),
            "expected the window framebuffer");
    fprintf(f, "{\"tex\":%d,\"vbo\":%d,\"ebo\":%d,\"enabled\":[",
            tex, buf, integer(GL_ELEMENT_ARRAY_BUFFER_BINDING));
    GLenum caps[] = {GL_DEPTH_TEST, GL_CULL_FACE, GL_BLEND, GL_POLYGON_OFFSET_FILL, GL_SCISSOR_TEST,
                     GL_TEXTURE_2D, GL_LIGHTING,
                     GL_LIGHT0, GL_LIGHT1, GL_NORMALIZE, GL_COLOR_MATERIAL, GL_ALPHA_TEST,
                     GL_VERTEX_ARRAY, GL_NORMAL_ARRAY, GL_TEXTURE_COORD_ARRAY, GL_COLOR_ARRAY};
    const char *sep = "";
    for (size_t i = 0; i < (nprog ? 5 : sizeof caps / sizeof *caps); ++i) {
        if (glIsEnabled(caps[i])) {
            fprintf(f, "%s%u", sep, caps[i]);
            sep = ",";
        }
    }
    fprintf(f, "],\"depth\":%d,\"blend\":[%d,%d],\"face\":%d,\"winding\":%d,",
            integer(GL_DEPTH_FUNC), integer(GL_BLEND_SRC_RGB), integer(GL_BLEND_DST_RGB),
            integer(GL_CULL_FACE_MODE), integer(GL_FRONT_FACE));
    fprintf(f, "\"depthMask\":%d,", integer(GL_DEPTH_WRITEMASK));
    vector(f, "range", GL_DEPTH_RANGE, 2);
    vector(f, "viewport", GL_VIEWPORT, 4);
    vector(f, "scissor", GL_SCISSOR_BOX, 4);
    vector(f, "clear", GL_COLOR_CLEAR_VALUE, 4);
    if (nprog) pipeline(f);
    else {
        fprintf(f, "\"mode\":%d,\"separateSpecular\":%d,", integer(GL_MATRIX_MODE),
                integer(GL_LIGHT_MODEL_COLOR_CONTROL) == GL_SEPARATE_SPECULAR_COLOR);
        vector(f, "model", GL_MODELVIEW_MATRIX, 16);
        vector(f, "projection", GL_PROJECTION_MATRIX, 16);
        vector(f, "texture", GL_TEXTURE_MATRIX, 16);
        vector(f, "color", GL_CURRENT_COLOR, 4);
        vector(f, "ambient", GL_LIGHT_MODEL_AMBIENT, 4);
    }
    GLint cube = nprog ? integer(GL_TEXTURE_BINDING_CUBE_MAP) : 0;
    fprintf(f, "\"textures\":{");
    sep = "";
    for (unsigned i = 0; i < ntex; i++) {
        GLuint name = textures[i];
        if (!glIsTexture(name)) continue;
        GLint target = GL_TEXTURE_2D;
        if (nprog) glGetTextureParameteriv(name, GL_TEXTURE_TARGET, &target);
        require(target == GL_TEXTURE_2D || target == GL_TEXTURE_CUBE_MAP, "texture target");
        glBindTexture(target, name);
        GLint w, h, s, t, min, mag, luminance = 0;
        int faces = target == GL_TEXTURE_2D ? 1 : 6;
        GLenum first = faces == 1 ? GL_TEXTURE_2D : GL_TEXTURE_CUBE_MAP_POSITIVE_X;
        glGetTexLevelParameteriv(first, 0, GL_TEXTURE_WIDTH, &w);
        glGetTexLevelParameteriv(first, 0, GL_TEXTURE_HEIGHT, &h);
        if (!w || !h) continue;
        if (!nprog) glGetTexLevelParameteriv(first, 0, GL_TEXTURE_LUMINANCE_SIZE, &luminance);
        glGetTexParameteriv(target, GL_TEXTURE_WRAP_S, &s);
        glGetTexParameteriv(target, GL_TEXTURE_WRAP_T, &t);
        glGetTexParameteriv(target, GL_TEXTURE_MIN_FILTER, &min);
        glGetTexParameteriv(target, GL_TEXTURE_MAG_FILTER, &mag);
        size_t bytes = (size_t)w * h * 4;
        uint8_t *p = backing(bytes * faces);
        for (int j = 0; j < faces; ++j) {
            if (faces > 1) {
                GLint x, y;
                glGetTexLevelParameteriv(first + j, 0, GL_TEXTURE_WIDTH, &x);
                glGetTexLevelParameteriv(first + j, 0, GL_TEXTURE_HEIGHT, &y);
                require(x == w && y == h && x == y, "incomplete cube map");
            }
            glGetTexImage(first + j, 0, GL_RGBA, GL_UNSIGNED_BYTE, p + bytes * j);
        }
        // glGetTexImage returns L,0,0,A; a legacy texture lookup samples L,L,L,A.
        if (luminance) for (size_t j = 0; j < (size_t)w * h * 4; j += 4) p[j + 1] = p[j + 2] = p[j];
        fprintf(f, "%s\"%u\":[%lu,%d,%d,%d,%d,%d,%d,%d]", sep, name, (uintptr_t)p, w, h, s, t, min, mag, target);
        sep = ",";
    }
    glBindTexture(GL_TEXTURE_2D, tex);
    if (nprog) glBindTexture(GL_TEXTURE_CUBE_MAP, cube);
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
static uint32_t commands[4096 * (9 + UNITS * 2)], count;

// The same objects can be drawn in the same order with a different camera
// or transform. Interleave uniform writes with draws, preserving float bits.
static void uniform(GLint loc, GLsizei n, GLboolean transpose, const void *value, unsigned words) {
    if (loc == -1) return;
    require(n == 1 && !transpose, "uniform array or transpose");
    require(count + 4 + words <= sizeof commands / sizeof *commands, "too many uniforms");
    commands[count++] = UINT32_MAX; // Not a primitive mode.
    commands[count++] = integer(GL_CURRENT_PROGRAM);
    commands[count++] = loc;
    commands[count++] = words;
    memcpy(commands + count, value, words * sizeof *commands);
    count += words;
}

void glUniform1i(GLint loc, GLint value) {
    uniform(loc, 1, GL_FALSE, &value, 1);
    REAL(glUniform1i)(loc, value);
}

void glUniform4fv(GLint loc, GLsizei n, const GLfloat *value) {
    uniform(loc, n, GL_FALSE, value, 4);
    REAL(glUniform4fv)(loc, n, value);
}

void glUniformMatrix3fv(GLint loc, GLsizei n, GLboolean transpose, const GLfloat *value) {
    uniform(loc, n, transpose, value, 9);
    REAL(glUniformMatrix3fv)(loc, n, transpose, value);
}

void glUniformMatrix4fv(GLint loc, GLsizei n, GLboolean transpose, const GLfloat *value) {
    uniform(loc, n, transpose, value, 16);
    REAL(glUniformMatrix4fv)(loc, n, transpose, value);
}

static void draw(GLenum mode, GLint first, GLsizei n, GLenum type) {
    require(count + 9 + units * 2 <= sizeof commands / sizeof *commands, "too many draws");
    uint32_t call[] = {mode, first, n, type, integer(GL_TEXTURE_BINDING_2D),
                       integer(GL_ARRAY_BUFFER_BINDING), integer(GL_ELEMENT_ARRAY_BUFFER_BINDING)};
    memcpy(commands + count, call, sizeof call);
    count += sizeof call / sizeof *call;
    if (nprog) {
        commands[count++] = integer(GL_CURRENT_PROGRAM);
        commands[count++] = integer(GL_VERTEX_ARRAY_BINDING);
        for (unsigned i = 0; i < units; ++i) {
            GLint pair[2];
            bindings(i, pair);
            commands[count++] = pair[0];
            commands[count++] = pair[1];
        }
    }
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
    // The offscreen window need not flush on swap. Don't accumulate the
    // entire approach in the driver's command queue before the readback.
    if (nprog) glFinish();
    if (out) {
        uint32_t size = count * sizeof *commands;
        require(fwrite(&size, 4, 1, out) == 1 && fwrite(commands, 1, size, out) == size, "trace failed");
    }
    count = 0;
}
