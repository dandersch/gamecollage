// Linux desktop GL. Observe the driver's actual state, including state set
// before the cut or through a different API (e.g. direct state access).
#define _GNU_SOURCE
#define GL_GLEXT_PROTOTYPES
#include <GL/glx.h>
#include <EGL/egl.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define REAL(fn) ((typeof(&fn))dlsym(RTLD_NEXT, #fn))

static FILE *out;
static FILE *mask;
static int version;

static GLint integer(GLenum key) {
    GLint v = 0;
    glGetIntegerv(key, &v);
    return v;
}

static void fail(const char *why) {
    fprintf(stderr, "tracegpu: %s\n", why);
    _exit(2);
}

#include "frame.h"

// Only claim a single resource namespace. Ignore startup contexts used
// purely for capability checks, before the first allocation or draw.
static void event(const char *name) {
    static void *context;
    void *current = glXGetCurrentContext();
    if (!current) current = eglGetCurrentContext();
    if (!out) {
        const char *path = getenv("TRACE_GPU");
        if (!path || !(out = fopen(path, "wx"))) fail("expected a new TRACE_GPU file");
        if (getenv("TRACE_GPU_FRAMES")) frame_init();
        const char *probe = getenv("TRACE_GPU_MASK");
        if (probe && !(mask = fopen(probe, "r"))) fail("cannot read upload mask");
        setvbuf(out, NULL, _IOLBF, 0); // Recorders may use _exit at the cut.
        context = current;
        version = 10 * integer(GL_MAJOR_VERSION) + integer(GL_MINOR_VERSION);
        if (version < 33 || !strncmp((const char *)glGetString(GL_VERSION), "OpenGL ES", 9))
            fail("need desktop OpenGL 3.3 or later");
    }
    if (!current || current != context) fail("expected one GL context");
    if (ferror(out)) fail("writing trace");
    fputs(name, out);
}

// A fresh generation, not a bind, starts a new lifetime for a recycled
// name. Keep linked stages even if the game detaches them immediately.
static void created(const char *kind, GLsizei count, const GLuint *ids) {
    event("new");
    if (capturing && !strcmp(kind, "texture"))
        for (int i = 0; i < count; i++) forget_image(ids[i]);
    fprintf(out, " %s", kind);
    for (int i = 0; i < count; i++) fprintf(out, " %u", ids[i]);
    fputc('\n', out);
}

#define GENERATE(fn, kind) void fn(GLsizei n, GLuint *ids) { REAL(fn)(n, ids); created(kind, n, ids); }
GENERATE(glGenTextures, "texture")
GENERATE(glGenBuffers, "buffer")
GENERATE(glGenRenderbuffers, "renderbuffer")
GENERATE(glGenSamplers, "sampler")
GENERATE(glCreateBuffers, "buffer")
GENERATE(glCreateRenderbuffers, "renderbuffer")
GENERATE(glCreateSamplers, "sampler")

void glCreateTextures(GLenum target, GLsizei n, GLuint *ids) {
    REAL(glCreateTextures)(target, n, ids);
    created("texture", n, ids);
}

// Logical transfer bytes, excluding row padding. Don't read application
// pointers: they can also be offsets into a pixel unpack buffer.
static long long texels(GLsizei w, GLsizei h, GLsizei d, GLenum format, GLenum type) {
    int components, bytes;
    switch (format) {
    case GL_RED: case GL_ALPHA: case GL_LUMINANCE: case GL_DEPTH_COMPONENT: components = 1; break;
    case GL_RG: case GL_LUMINANCE_ALPHA: components = 2; break;
    case GL_RGB: case GL_BGR: components = 3; break;
    case GL_RGBA: case GL_BGRA: case GL_RGBA_INTEGER: components = 4; break;
    default: return -1;
    }
    switch (type) {
    case GL_BYTE: case GL_UNSIGNED_BYTE: bytes = 1; break;
    case GL_HALF_FLOAT: case GL_SHORT: case GL_UNSIGNED_SHORT: bytes = 2; break;
    case GL_INT: case GL_UNSIGNED_INT: case GL_FLOAT: bytes = 4; break;
    default: return -1;
    }
    return (long long)w * h * d * components * bytes;
}

static int upload(GLenum target, const void *data, long long bytes) {
    GLint pbo = integer(GL_PIXEL_UNPACK_BUFFER_BINDING);
    if (!data && !pbo) return 1;
    if (target >= GL_TEXTURE_CUBE_MAP_POSITIVE_X && target <= GL_TEXTURE_CUBE_MAP_NEGATIVE_Z)
        target = GL_TEXTURE_CUBE_MAP;
    GLenum key;
    switch (target) {
    case GL_TEXTURE_2D: key = GL_TEXTURE_BINDING_2D; break;
    case GL_TEXTURE_3D: key = GL_TEXTURE_BINDING_3D; break;
    case GL_TEXTURE_CUBE_MAP: key = GL_TEXTURE_BINDING_CUBE_MAP; break;
    case GL_TEXTURE_CUBE_MAP_ARRAY: key = GL_TEXTURE_BINDING_CUBE_MAP_ARRAY; break;
    case GL_TEXTURE_2D_ARRAY: key = GL_TEXTURE_BINDING_2D_ARRAY; break;
    case GL_TEXTURE_RECTANGLE: key = GL_TEXTURE_BINDING_RECTANGLE; break;
    default: event("gap upload-target\n"); return 1;
    }
    event("upload");
    GLuint id = integer(key);
    if (capturing) forget_image(id);
    fprintf(out, " %u %lld %u\n", id, bytes, (GLuint)pbo);
    if (!mask) return 1;
    // Only the optional second run changes calls. Preserve storage even
    // when withholding the initial pixels. NULL is an offset for a PBO.
    GLuint expected;
    long long size;
    int keep;
    if (fscanf(mask, "%u %lld %d", &expected, &size, &keep) != 3 || expected != id || size != bytes || pbo)
        fail("upload sequence changed or uses a pixel unpack buffer");
    return keep;
}

void glTexImage2D(GLenum t, GLint l, GLint internal, GLsizei w, GLsizei h, GLint border,
                  GLenum format, GLenum type, const void *data) {
    if (!upload(t, data, texels(w, h, 1, format, type))) data = NULL;
    REAL(glTexImage2D)(t, l, internal, w, h, border, format, type, data);
}

void glTexSubImage2D(GLenum t, GLint l, GLint x, GLint y, GLsizei w, GLsizei h,
                     GLenum format, GLenum type, const void *data) {
    if (!upload(t, data, texels(w, h, 1, format, type))) return;
    REAL(glTexSubImage2D)(t, l, x, y, w, h, format, type, data);
}

void glTexSubImage3D(GLenum t, GLint l, GLint x, GLint y, GLint z, GLsizei w, GLsizei h, GLsizei d,
                     GLenum format, GLenum type, const void *data) {
    if (!upload(t, data, texels(w, h, d, format, type))) return;
    REAL(glTexSubImage3D)(t, l, x, y, z, w, h, d, format, type, data);
}

void glCompressedTexImage2D(GLenum t, GLint l, GLenum internal, GLsizei w, GLsizei h,
                            GLint border, GLsizei size, const void *data) {
    if (!upload(t, data, size)) data = NULL;
    REAL(glCompressedTexImage2D)(t, l, internal, w, h, border, size, data);
}

void glCompressedTexSubImage2D(GLenum t, GLint l, GLint x, GLint y, GLsizei w, GLsizei h,
                               GLenum format, GLsizei size, const void *data) {
    if (!upload(t, data, size)) return;
    REAL(glCompressedTexSubImage2D)(t, l, x, y, w, h, format, size, data);
}

GLuint glCreateProgram(void) {
    GLuint id = REAL(glCreateProgram)();
    created("program", 1, &id);
    return id;
}

GLuint glCreateShader(GLenum stage) {
    GLuint id = REAL(glCreateShader)(stage);
    created("shader", 1, &id);
    return id;
}

void glLinkProgram(GLuint id) {
    REAL(glLinkProgram)(id);
    GLint n = 0, linked = 0;
    glGetProgramiv(id, GL_LINK_STATUS, &linked);
    if (!linked) return;
    glGetProgramiv(id, GL_ATTACHED_SHADERS, &n);
    GLuint stages[n + 1];
    glGetAttachedShaders(id, n, NULL, stages);
    event("link");
    if (frames) frame_link(id, stages, n);
    fprintf(out, " %u", id);
    for (int i = 0; i < n; i++) fprintf(out, " %u", stages[i]);
    fputc('\n', out);
}

static void use(const char *role, GLuint name) {
    if (name) fprintf(out, " %s:%u", role, name);
}

static GLenum binding(GLenum type) {
    switch (type) {
#define SAMPLER(kind) case GL_SAMPLER_##kind: case GL_INT_SAMPLER_##kind: \
    case GL_UNSIGNED_INT_SAMPLER_##kind: return GL_TEXTURE_BINDING_##kind
    case GL_SAMPLER_1D_SHADOW: SAMPLER(1D);
    case GL_SAMPLER_2D_SHADOW: SAMPLER(2D);
    case GL_SAMPLER_1D_ARRAY_SHADOW: SAMPLER(1D_ARRAY);
    case GL_SAMPLER_2D_ARRAY_SHADOW: SAMPLER(2D_ARRAY);
    case GL_SAMPLER_2D_RECT_SHADOW: case GL_SAMPLER_2D_RECT: case GL_INT_SAMPLER_2D_RECT:
    case GL_UNSIGNED_INT_SAMPLER_2D_RECT: return GL_TEXTURE_BINDING_RECTANGLE;
    case GL_SAMPLER_CUBE_SHADOW: case GL_SAMPLER_CUBE: case GL_INT_SAMPLER_CUBE:
    case GL_UNSIGNED_INT_SAMPLER_CUBE: return GL_TEXTURE_BINDING_CUBE_MAP;
    case GL_SAMPLER_CUBE_MAP_ARRAY_SHADOW: SAMPLER(CUBE_MAP_ARRAY);
    SAMPLER(3D);
    SAMPLER(2D_MULTISAMPLE);
    SAMPLER(2D_MULTISAMPLE_ARRAY);
    SAMPLER(BUFFER);
    default: return 0;
    }
}

static void shader_inputs(GLuint program) {
    use("program", program);
    GLint n, length;
    glGetProgramiv(program, GL_ACTIVE_UNIFORM_MAX_LENGTH, &length);
    char name[length + 16];
    glGetProgramiv(program, GL_ACTIVE_UNIFORMS, &n);
    for (int i = 0; i < n; i++) {
        GLint count;
        GLenum type;
        glGetActiveUniform(program, i, length, NULL, &count, &type, name);
        GLenum target = binding(type);
        if (!target) {
            if ((type >= GL_IMAGE_1D && type <= GL_UNSIGNED_INT_IMAGE_2D_MULTISAMPLE_ARRAY) ||
                type == GL_UNSIGNED_INT_ATOMIC_COUNTER) fputs(" gap:image-or-atomic", out);
            continue;
        }
        char *suffix = strrchr(name, '[');
        if (count > 1 && (!suffix || strcmp(suffix, "[0]"))) {
            fputs(" gap:sampler-array", out);
            continue;
        }
        for (int j = 0; j < count; j++) {
            if (j) sprintf(suffix, "[%d]", j);
            GLint loc = glGetUniformLocation(program, name), unit = -1;
            if (loc >= 0) glGetUniformiv(program, loc, &unit);
            if (unit < 0 || unit >= integer(GL_MAX_COMBINED_TEXTURE_IMAGE_UNITS)) {
                fputs(" gap:sampler-unit", out);
                continue;
            }
            glActiveTexture(GL_TEXTURE0 + unit);
            if (capturing) frame_texture(unit, target);
            use("sample", integer(target));
            use("sampler", integer(GL_SAMPLER_BINDING));
            if (target == GL_TEXTURE_BINDING_BUFFER && integer(target)) {
                GLint id = 0;
                glGetTexLevelParameteriv(GL_TEXTURE_BUFFER, 0, GL_TEXTURE_BUFFER_DATA_STORE_BINDING, &id);
                use("texel", id);
            }
        }
    }
    glGetProgramiv(program, GL_ACTIVE_UNIFORM_BLOCKS, &n);
    for (int i = 0; i < n; i++) {
        GLint slot, id;
        glGetActiveUniformBlockiv(program, i, GL_UNIFORM_BLOCK_BINDING, &slot);
        glGetIntegeri_v(GL_UNIFORM_BUFFER_BINDING, slot, &id);
        use("uniform", id);
    }
    if (version >= 43) {
        glGetProgramInterfaceiv(program, GL_SHADER_STORAGE_BLOCK, GL_ACTIVE_RESOURCES, &n);
        for (int i = 0; i < n; i++) {
            GLenum prop = GL_BUFFER_BINDING;
            GLint slot, id;
            glGetProgramResourceiv(program, GL_SHADER_STORAGE_BLOCK, i, 1, &prop, 1, NULL, &slot);
            glGetIntegeri_v(GL_SHADER_STORAGE_BUFFER_BINDING, slot, &id);
            use("storage", id);
        }
    }
}

static void array(GLenum key, const char *role) {
    GLuint id = integer(key);
    if (id) use(role, id);
    else fprintf(out, " client:%s", role);
}

static void fixed_inputs(void) {
    if (glIsEnabled(GL_VERTEX_ARRAY)) array(GL_VERTEX_ARRAY_BUFFER_BINDING, "vertex");
    if (glIsEnabled(GL_NORMAL_ARRAY)) array(GL_NORMAL_ARRAY_BUFFER_BINDING, "vertex");
    if (glIsEnabled(GL_COLOR_ARRAY)) array(GL_COLOR_ARRAY_BUFFER_BINDING, "vertex");
    GLint client = integer(GL_CLIENT_ACTIVE_TEXTURE);
    for (int i = 0; i < integer(GL_MAX_TEXTURE_COORDS); i++) {
        glClientActiveTexture(GL_TEXTURE0 + i);
        if (glIsEnabled(GL_TEXTURE_COORD_ARRAY)) array(GL_TEXTURE_COORD_ARRAY_BUFFER_BINDING, "vertex");
    }
    glClientActiveTexture(client);
    for (int i = 0; i < integer(GL_MAX_TEXTURE_UNITS); i++) {
        glActiveTexture(GL_TEXTURE0 + i);
        if (capturing && glIsEnabled(GL_TEXTURE_2D) && integer(GL_TEXTURE_BINDING_2D))
            frame_texture(i, GL_TEXTURE_BINDING_2D);
        if (glIsEnabled(GL_TEXTURE_CUBE_MAP)) use("sample", integer(GL_TEXTURE_BINDING_CUBE_MAP));
        else if (glIsEnabled(GL_TEXTURE_3D)) use("sample", integer(GL_TEXTURE_BINDING_3D));
        else if (glIsEnabled(GL_TEXTURE_RECTANGLE)) use("sample", integer(GL_TEXTURE_BINDING_RECTANGLE));
        else if (glIsEnabled(GL_TEXTURE_2D)) use("sample", integer(GL_TEXTURE_BINDING_2D));
        else if (glIsEnabled(GL_TEXTURE_1D)) use("sample", integer(GL_TEXTURE_BINDING_1D));
        else continue;
        use("sampler", integer(GL_SAMPLER_BINDING));
    }
}

static void attachment(GLenum target, GLenum point) {
    GLint type, id;
    glGetFramebufferAttachmentParameteriv(target, point, GL_FRAMEBUFFER_ATTACHMENT_OBJECT_TYPE, &type);
    if (type == GL_NONE) return;
    glGetFramebufferAttachmentParameteriv(target, point, GL_FRAMEBUFFER_ATTACHMENT_OBJECT_NAME, &id);
    if (target == GL_READ_FRAMEBUFFER) use(type == GL_TEXTURE ? "source" : "readback", id);
    else use(type == GL_TEXTURE ? "target" : "renderbuffer", id);
}

static void framebuffer(GLenum target, GLbitfield mask) {
    int read = target == GL_READ_FRAMEBUFFER;
    if (!integer(read ? GL_READ_FRAMEBUFFER_BINDING : GL_DRAW_FRAMEBUFFER_BINDING)) return;
    if (mask & GL_COLOR_BUFFER_BIT) {
        int n = read ? 1 : integer(GL_MAX_DRAW_BUFFERS);
        for (int i = 0; i < n; i++) {
            GLenum point = integer(read ? GL_READ_BUFFER : GL_DRAW_BUFFER0 + i);
            if (point != GL_NONE) attachment(target, point);
        }
    }
    if (mask & GL_DEPTH_BUFFER_BIT) attachment(target, GL_DEPTH_ATTACHMENT);
    if (mask & GL_STENCIL_BUFFER_BIT) attachment(target, GL_STENCIL_ATTACHMENT);
}

static void draw(const char *fn, int indexed) {
    event("draw");
    before_render();
    fprintf(out, " %s", fn);
    GLint active = integer(GL_ACTIVE_TEXTURE), program = integer(GL_CURRENT_PROGRAM);
    if (program) shader_inputs(program);
    else if (integer(GL_CONTEXT_PROFILE_MASK) & GL_CONTEXT_COMPATIBILITY_PROFILE_BIT) fixed_inputs();
    else fputs(" gap:no-program", out);
    glActiveTexture(active);
    for (int i = 0; i < integer(GL_MAX_VERTEX_ATTRIBS); i++) {
        GLint enabled, id;
        glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_ENABLED, &enabled);
        if (!enabled) continue;
        glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_BUFFER_BINDING, &id);
        if (id) use("vertex", id);
        else fputs(" client:vertex", out);
    }
    if (indexed) array(GL_ELEMENT_ARRAY_BUFFER_BINDING, "index");
    framebuffer(GL_DRAW_FRAMEBUFFER, GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
    fputc('\n', out);
}

void glDrawArrays(GLenum mode, GLint first, GLsizei count) {
    if (count > 0) draw(__func__, 0);
    if (capturing && count > 0) frame_draw(mode, count, 0, NULL, first, 1);
    REAL(glDrawArrays)(mode, first, count);
}

void glDrawElements(GLenum mode, GLsizei count, GLenum type, const void *p) {
    if (count > 0) draw(__func__, 1);
    if (capturing && count > 0) frame_draw(mode, count, type, p, 0, 1);
    REAL(glDrawElements)(mode, count, type, p);
}

void glDrawElementsBaseVertex(GLenum mode, GLsizei count, GLenum type, const void *p, GLint base) {
    if (count > 0) draw(__func__, 1);
    if (capturing && count > 0) frame_draw(mode, count, type, p, base, 1);
    REAL(glDrawElementsBaseVertex)(mode, count, type, p, base);
}

void glDrawArraysInstanced(GLenum mode, GLint first, GLsizei count, GLsizei instances) {
    if (count > 0 && instances > 0) draw(__func__, 0);
    if (capturing && count > 0 && instances > 0) frame_draw(mode, count, 0, NULL, first, instances);
    REAL(glDrawArraysInstanced)(mode, first, count, instances);
}

void glDrawElementsInstanced(GLenum mode, GLsizei count, GLenum type, const void *p, GLsizei instances) {
    if (count > 0 && instances > 0) draw(__func__, 1);
    if (capturing && count > 0 && instances > 0) frame_draw(mode, count, type, p, 0, instances);
    REAL(glDrawElementsInstanced)(mode, count, type, p, instances);
}

void glClear(GLbitfield bits) {
    if (getenv("TRACE_GPU_FRAMES")) {
        event("clear\n");
        before_render();
        if (capturing) frame_clear(bits);
    }
    REAL(glClear)(bits);
}

void glClearBufferfv(GLenum buffer, GLint index, const GLfloat *value) {
    if (getenv("TRACE_GPU_FRAMES")) {
        event("clear\n");
        before_render();
        if (capturing) {
            if (buffer != GL_COLOR || index != 0) fail("unsupported clear buffer");
            frame_state();
            fprintf(frames, "[\"clear\",%u,", GL_COLOR_BUFFER_BIT);
            vector(value, 4);
            fputs(",[1],0]\n", frames);
        }
    }
    REAL(glClearBufferfv)(buffer, index, value);
}

void glBlitFramebuffer(GLint x, GLint y, GLint x1, GLint y1, GLint u, GLint v, GLint u1, GLint v1,
                       GLbitfield mask, GLenum filter) {
    event("blit");
    framebuffer(GL_READ_FRAMEBUFFER, mask);
    framebuffer(GL_DRAW_FRAMEBUFFER, mask);
    fputc('\n', out);
    if (capturing) frame_blit(x, y, x1, y1, u, v, u1, v1, mask, filter);
    REAL(glBlitFramebuffer)(x, y, x1, y1, u, v, u1, v1, mask, filter);
}

void glReadPixels(GLint x, GLint y, GLsizei w, GLsizei h, GLenum format, GLenum type, void *p) {
    event("read");
    framebuffer(GL_READ_FRAMEBUFFER, format == GL_DEPTH_STENCIL ? GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT :
                format == GL_DEPTH_COMPONENT ? GL_DEPTH_BUFFER_BIT :
                format == GL_STENCIL_INDEX ? GL_STENCIL_BUFFER_BIT : GL_COLOR_BUFFER_BIT);
    use("pack", integer(GL_PIXEL_PACK_BUFFER_BINDING));
    fputc('\n', out);
    if (frames && read_boundary) frame_end(x, y, w, h);
    REAL(glReadPixels)(x, y, w, h, format, type, p);
}

void glXSwapBuffers(Display *display, GLXDrawable drawable) {
    event("swap\n");
    if (frames && !read_boundary) frame_end(0, 0, 0, 0);
    REAL(glXSwapBuffers)(display, drawable);
}

EGLBoolean eglSwapBuffers(EGLDisplay display, EGLSurface surface) {
    event("swap\n");
    if (frames && !read_boundary) frame_end(0, 0, 0, 0);
    return REAL(eglSwapBuffers)(display, surface);
}

// SDL and Unity also open explicit library handles, bypassing ordinary
// symbol interposition. The trace library links both real dispatchers so
// unwrapped symbols still resolve through its dependencies.
void *dlopen(const char *path, int flags) {
    if (path && (!strcmp(path, "libGL.so.1") || !strcmp(path, "libEGL.so.1"))) {
        Dl_info info;
        if (dladdr(event, &info)) path = info.dli_fname;
    }
    return REAL(dlopen)(path, flags);
}

typedef void (*Proc)(void);
static Proc wrap(const char *name, Proc real) {
    if (!real) return NULL;
#define HOOK(fn) if (!strcmp(name, #fn)) return (Proc)fn
    HOOK(glGenTextures); HOOK(glGenBuffers); HOOK(glGenRenderbuffers); HOOK(glGenSamplers);
    HOOK(glCreateTextures); HOOK(glCreateBuffers); HOOK(glCreateRenderbuffers); HOOK(glCreateSamplers);
    HOOK(glTexImage2D); HOOK(glTexSubImage2D); HOOK(glTexSubImage3D);
    HOOK(glCompressedTexImage2D); HOOK(glCompressedTexSubImage2D);
    HOOK(glCreateProgram); HOOK(glCreateShader); HOOK(glLinkProgram);
    HOOK(glDrawArrays); HOOK(glDrawElements); HOOK(glDrawElementsBaseVertex);
    HOOK(glDrawArraysInstanced); HOOK(glDrawElementsInstanced);
    HOOK(glClear); HOOK(glClearBufferfv); HOOK(glReadPixels); HOOK(glBlitFramebuffer);
    HOOK(glXSwapBuffers); HOOK(eglSwapBuffers);
    if (!strcmp(name, "glGenBuffersARB")) return (Proc)glGenBuffers;
    return real;
}

Proc glXGetProcAddress(const GLubyte *name) {
    return wrap((const char *)name, REAL(glXGetProcAddress)(name));
}

Proc glXGetProcAddressARB(const GLubyte *name) {
    return wrap((const char *)name, REAL(glXGetProcAddressARB)(name));
}

Proc eglGetProcAddress(const char *name) {
    return wrap(name, REAL(eglGetProcAddress)(name));
}
