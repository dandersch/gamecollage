// Optional draw-time snapshots for tracegpu.c. Keep the unfiltered link
// history and native comparison pixels in the private build directory.
#include <math.h>
#include <signal.h>

static FILE *frames, *binary;
static int capturing, read_boundary, interval, sample_pose, uniforms_only;
static const char *wanted;

static void *allocate(size_t n) {
    void *p = malloc(n);
    if (!p) fail("out of memory capturing frame");
    return p;
}

static size_t image_size(int w, int h, int d, int bytes) {
    size_t size;
    if (w <= 0 || h <= 0 || d <= 0 || __builtin_mul_overflow(w, h, &size) ||
        __builtin_mul_overflow(size, d, &size) || __builtin_mul_overflow(size, bytes, &size))
        fail("invalid image size");
    return size;
}

static void blob(const void *p, size_t n) {
    long pos = ftell(binary);
    if (pos < 0 || fwrite(p, 1, n, binary) != n) fail("saving GPU bytes");
    fprintf(frames, "{\"blob\":[%ld,%zu]}", pos, n);
}

static void vector(const GLfloat *a, int n) {
    fputc('[', frames);
    for (int i = 0; i < n; i++) {
        if (!isfinite(a[i])) fail("nonfinite graphics state");
        fprintf(frames, "%s%.9g", i ? "," : "", a[i]);
    }
    fputc(']', frames);
}

static void field(GLenum key, int n) {
    GLfloat a[16];
    glGetFloatv(key, a);
    fputc(',', frames);
    vector(a, n);
}

// Cache static images, never read back a render target as a texture.
// The browser allocates its attachments and generates their contents.
static GLuint *images;
static size_t image_count;

static int remember_image(GLuint id) {
    for (size_t i = 0; i < image_count; i++) if (images[i] == id) return 0;
    images = realloc(images, (image_count + 1) * sizeof *images);
    if (!images) fail("tracking texture names");
    images[image_count++] = id;
    return 1;
}

static void forget_image(GLuint id) {
    for (size_t i = 0; i < image_count; i++) if (images[i] == id) {
        images[i] = images[--image_count];
        return;
    }
}

static void begin_interval(void) {
    image_count = 0;
    capturing = *wanted && atoi(wanted) == interval;
    sample_pose = capturing && getenv("TRACE_GPU_POSES") != NULL;
    if (capturing) {
        wanted += strcspn(wanted, ",");
        if (*wanted) wanted++;
        fprintf(frames, "[\"begin\",%d]\n", interval);
    }
}

// Let the parent read the child before this interval's first clear or
// draw, not after the recorder and driver have copied all its uniforms.
static void before_render(void) {
    if (!sample_pose) return;
    sample_pose = 0;
    if (getppid() != atoi(getenv("TRACE_GPU_POSES"))) fail("pose capture requires a direct child");
    if (fflush(frames) || raise(SIGSTOP)) fail("stopping for pose discovery");
}

static void frame_init(void) {
    wanted = getenv("TRACE_GPU_FRAMES");
    read_boundary = getenv("TRACE_GPU_READ") != NULL;
    frames = fopen(getenv("TRACE_GPU_COMMANDS"), "wx");
    binary = fopen(getenv("TRACE_GPU_BYTES"), "wbx");
    if (!frames || !binary) fail("opening frame files");
    begin_interval();
}

static void check_pack(void) {
    if (integer(GL_PIXEL_PACK_BUFFER_BINDING) || integer(GL_PACK_ROW_LENGTH) || integer(GL_PACK_SKIP_ROWS) ||
        integer(GL_PACK_SKIP_PIXELS) || integer(GL_PACK_IMAGE_HEIGHT) || integer(GL_PACK_SKIP_IMAGES) ||
        integer(GL_PACK_ALIGNMENT) > 4 || integer(GL_PACK_SWAP_BYTES)) fail("unsupported pixel pack layout");
}

static void frame_target(GLenum target);

static void frame_end(int x, int y, int w, int h) {
    if (capturing) {
        check_pack();
        if (!read_boundary) {
            GLint view[4];
            glGetIntegerv(GL_VIEWPORT, view);
            w = view[2]; h = view[3];
            if (view[0] || view[1] || integer(GL_READ_FRAMEBUFFER_BINDING)) fail("expected full window viewport");
        }
        if (x || y) fail("expected full frame readback");
        // A player can attach the finished texture to another FBO just
        // for readback. Record that alias, never the comparison pixels.
        if (integer(GL_READ_FRAMEBUFFER_BINDING)) frame_target(GL_READ_FRAMEBUFFER);
        size_t size = image_size(w, h, 1, 4);
        void *pixels = allocate(size);
        REAL(glReadPixels)(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
        fprintf(frames, "[\"end\",%d,%d,%d,", integer(GL_READ_FRAMEBUFFER_BINDING), w, h);
        blob(pixels, size);
        free(pixels);
        fputs("]\n", frames);
        if (fflush(binary) || fflush(frames)) fail("flushing captured frame");
        uniforms_only = getenv("TRACE_GPU_UNIFORM_SAMPLES") != NULL;
    }
    interval++;
    begin_interval();
}

static void frame_link(GLuint program, const GLuint *stages, int count) {
    fprintf(frames, "[\"link\",%u,[", program);
    for (int i = 0; i < count; i++) {
        GLint type, size;
        glGetShaderiv(stages[i], GL_SHADER_TYPE, &type);
        glGetShaderiv(stages[i], GL_SHADER_SOURCE_LENGTH, &size);
        char *source = allocate(size + 1);
        glGetShaderSource(stages[i], size + 1, &size, source);
        fprintf(frames, "%s[%d,", i ? "," : "", type);
        blob(source, size);
        fputc(']', frames);
        free(source);
    }
    fputs("],{", frames);
    GLint n, length;
    glGetProgramiv(program, GL_ACTIVE_ATTRIBUTES, &n);
    glGetProgramiv(program, GL_ACTIVE_ATTRIBUTE_MAX_LENGTH, &length);
    char name[length + 1];
    const char *sep = "";
    for (int i = 0; i < n; i++) {
        GLenum type;
        GLint size;
        glGetActiveAttrib(program, i, length, NULL, &size, &type, name);
        if (!strncmp(name, "gl_", 3)) continue;
        fprintf(frames, "%s\"%s\":%d", sep, name, glGetAttribLocation(program, name));
        sep = ",";
    }
    fputs("}]\n", frames);
}

static GLint level(GLenum target, int mip, GLenum key) {
    GLint result = 0;
    glGetTexLevelParameteriv(target, mip, key, &result);
    return result;
}

static void frame_texture(int unit, GLenum key) {
    if (uniforms_only) return;
    GLuint id = integer(key);
    GLenum target;
    switch (key) {
    case GL_TEXTURE_BINDING_2D: target = GL_TEXTURE_2D; break;
    case GL_TEXTURE_BINDING_CUBE_MAP: target = GL_TEXTURE_CUBE_MAP; break;
    case GL_TEXTURE_BINDING_3D: target = GL_TEXTURE_3D; break;
    default: fail("unsupported sampler target"); return;
    }
    if (!id) fail("unbound sampler");
    fprintf(frames, "[\"texture\",%d,%u,%u,[", unit, id, target);
    GLenum keys[] = {GL_TEXTURE_MIN_FILTER, GL_TEXTURE_MAG_FILTER, GL_TEXTURE_WRAP_S, GL_TEXTURE_WRAP_T,
                     GL_TEXTURE_WRAP_R, GL_TEXTURE_COMPARE_MODE, GL_TEXTURE_COMPARE_FUNC};
    GLuint sampler = integer(GL_SAMPLER_BINDING);
    for (unsigned i = 0; i < sizeof keys / sizeof *keys; i++) {
        GLint param;
        if (sampler) glGetSamplerParameteriv(sampler, keys[i], &param);
        else glGetTexParameteriv(target, keys[i], &param);
        fprintf(frames, "%s%d", i ? "," : "", param);
    }
    fputs("],[", frames);
    if (remember_image(id)) {
        check_pack();
        int faces = target == GL_TEXTURE_CUBE_MAP ? 6 : 1;
        GLenum first = faces == 6 ? GL_TEXTURE_CUBE_MAP_POSITIVE_X : target;
        GLint max, base;
        glGetTexParameteriv(target, GL_TEXTURE_BASE_LEVEL, &base);
        glGetTexParameteriv(target, GL_TEXTURE_MAX_LEVEL, &max);
        if (base) fail("nonzero texture base level");
        // WebGL has no texture swizzle state. Bake channel selection into
        // the captured pixels (e.g. red/green font atlases sampled as RRRG).
        GLint swizzle[4];
        glGetTexParameteriv(target, GL_TEXTURE_SWIZZLE_RGBA, swizzle);
        int remap = 0;
        for (int c = 0; c < 4; c++) {
            if (swizzle[c] != GL_RED + c) remap = 1;
            if (swizzle[c] == GL_ZERO || swizzle[c] == GL_ONE) swizzle[c] += 4;
            else swizzle[c] -= GL_RED;
        }
        for (int mip = 0; mip <= max; mip++) {
            int w = level(first, mip, GL_TEXTURE_WIDTH), h = level(first, mip, GL_TEXTURE_HEIGHT);
            int d = level(first, mip, GL_TEXTURE_DEPTH);
            if (!w || !h || !d) {
                if (!mip) fail("missing texture storage");
                break;
            }
            int hdr = level(first, mip, GL_TEXTURE_RED_TYPE) == GL_FLOAT;
            // glGetTexImage returns encoded bytes for sRGB storage. Keep
            // the decode on the sampler side, including compressed inputs.
            GLint encoding = GL_LINEAR;
            GLint format = level(first, mip, GL_TEXTURE_INTERNAL_FORMAT);
            if (version >= 43)
                glGetInternalformativ(target, format, GL_COLOR_ENCODING, 1, &encoding);
            else if (format == GL_SRGB8 || format == GL_SRGB8_ALPHA8)
                encoding = GL_SRGB;
            int lum = (integer(GL_CONTEXT_PROFILE_MASK) & GL_CONTEXT_COMPATIBILITY_PROFILE_BIT) &&
                      level(first, mip, GL_TEXTURE_LUMINANCE_SIZE);
            if (level(first, mip, GL_TEXTURE_DEPTH_SIZE)) fail("depth input has no producing pass");
            size_t total = image_size(w, h, d, faces * (hdr ? 8 : 4));
            GLubyte *pixels = allocate(total);
            for (int i = 0; i < faces; i++) {
                if (level(first + i, mip, GL_TEXTURE_WIDTH) != w || level(first + i, mip, GL_TEXTURE_HEIGHT) != h)
                    fail("incomplete cube map");
                glGetTexImage(first + i, mip, GL_RGBA, hdr ? GL_HALF_FLOAT : GL_UNSIGNED_BYTE, pixels + i * (total / faces));
            }
            if (lum && !hdr) for (size_t i = 0; i < total; i += 4) pixels[i+1] = pixels[i+2] = pixels[i];
            if (remap && hdr) {
                GLushort *half = (GLushort *)pixels;
                for (size_t i = 0; i < total / sizeof *half; i += 4) {
                    // The constant one is binary16, not a normalized ushort.
                    GLushort rgba[6] = {half[i], half[i+1], half[i+2], half[i+3], 0, 0x3c00};
                    for (int c = 0; c < 4; c++) half[i+c] = rgba[swizzle[c]];
                }
            } else if (remap) {
                for (size_t i = 0; i < total; i += 4) {
                    GLubyte rgba[6] = {pixels[i], pixels[i+1], pixels[i+2], pixels[i+3], 0, 255};
                    for (int c = 0; c < 4; c++) pixels[i+c] = rgba[swizzle[c]];
                }
            }
            fprintf(frames, "%s[%d,%d,%d,%d,", mip ? "," : "", w, h, d, encoding == GL_SRGB ? 2 : hdr);
            blob(pixels, total);
            free(pixels);
            fputc(']', frames);
            if (w == 1 && h == 1 && d == 1) break;
        }
    }
    fputs("]]\n", frames);
}

static void frame_target(GLenum target) {
    int read = target == GL_READ_FRAMEBUFFER;
    GLint fbo = integer(read ? GL_READ_FRAMEBUFFER_BINDING : GL_DRAW_FRAMEBUFFER_BINDING);
    fprintf(frames, "[\"target\",%d", fbo);
    if (fbo) {
        GLenum points[] = {GL_COLOR_ATTACHMENT0, GL_DEPTH_ATTACHMENT, GL_STENCIL_ATTACHMENT};
        if (read && integer(GL_READ_BUFFER) != GL_COLOR_ATTACHMENT0) fail("unsupported read attachment");
        if (!read && integer(GL_DRAW_BUFFER1)) fail("multiple color outputs");
        for (int i = 0; i < 3; i++) {
            GLint kind, name, w, h, format, samples = 0;
            glGetFramebufferAttachmentParameteriv(target, points[i], GL_FRAMEBUFFER_ATTACHMENT_OBJECT_TYPE, &kind);
            if (kind == GL_NONE) continue;
            glGetFramebufferAttachmentParameteriv(target, points[i], GL_FRAMEBUFFER_ATTACHMENT_OBJECT_NAME, &name);
            if (kind == GL_TEXTURE) {
                int saved = integer(GL_TEXTURE_BINDING_2D);
                glBindTexture(GL_TEXTURE_2D, name);
                w = level(GL_TEXTURE_2D, 0, GL_TEXTURE_WIDTH);
                h = level(GL_TEXTURE_2D, 0, GL_TEXTURE_HEIGHT);
                format = level(GL_TEXTURE_2D, 0, GL_TEXTURE_INTERNAL_FORMAT);
                glBindTexture(GL_TEXTURE_2D, saved);
                remember_image(name);
            } else {
                int saved = integer(GL_RENDERBUFFER_BINDING);
                glBindRenderbuffer(GL_RENDERBUFFER, name);
                glGetRenderbufferParameteriv(GL_RENDERBUFFER, GL_RENDERBUFFER_WIDTH, &w);
                glGetRenderbufferParameteriv(GL_RENDERBUFFER, GL_RENDERBUFFER_HEIGHT, &h);
                glGetRenderbufferParameteriv(GL_RENDERBUFFER, GL_RENDERBUFFER_INTERNAL_FORMAT, &format);
                glGetRenderbufferParameteriv(GL_RENDERBUFFER, GL_RENDERBUFFER_SAMPLES, &samples);
                glBindRenderbuffer(GL_RENDERBUFFER, saved);
            }
            fprintf(frames, ",[%u,%d,%d,%d,%d,%d,%d]", points[i], kind, name, w, h, format, samples);
        }
    }
    fputs("]\n", frames);
}

static void frame_state(void) {
    frame_target(GL_DRAW_FRAMEBUFFER);
    fputs("[\"state\"", frames);
    field(GL_VIEWPORT, 4); field(GL_SCISSOR_BOX, 4); field(GL_COLOR_WRITEMASK, 4);
    field(GL_DEPTH_RANGE, 2);
    fprintf(frames, ",%d,%d,%d,%d,[%d,%d,%d,%d],[%d,%d]", integer(GL_DEPTH_FUNC), integer(GL_DEPTH_WRITEMASK),
            integer(GL_CULL_FACE_MODE), integer(GL_FRONT_FACE), integer(GL_BLEND_SRC_RGB), integer(GL_BLEND_DST_RGB),
            integer(GL_BLEND_SRC_ALPHA), integer(GL_BLEND_DST_ALPHA), integer(GL_BLEND_EQUATION_RGB), integer(GL_BLEND_EQUATION_ALPHA));
    field(GL_POLYGON_OFFSET_FACTOR, 1); field(GL_POLYGON_OFFSET_UNITS, 1);
    GLenum caps[] = {GL_DEPTH_TEST, GL_CULL_FACE, GL_BLEND, GL_SCISSOR_TEST, GL_POLYGON_OFFSET_FILL};
    for (int i = 0; i < 5; i++) fprintf(frames, ",%d", glIsEnabled(caps[i]));
    if (glIsEnabled(GL_STENCIL_TEST)) fail("stencil test");
    fputs("]\n", frames);
}

static void frame_clear(GLbitfield bits) {
    frame_state();
    fprintf(frames, "[\"clear\",%u", bits);
    field(GL_COLOR_CLEAR_VALUE, 4); field(GL_DEPTH_CLEAR_VALUE, 1);
    fprintf(frames, ",%d]\n", integer(GL_STENCIL_CLEAR_VALUE));
}

static void frame_blit(int x, int y, int x1, int y1, int u, int v, int u1, int v1, GLbitfield bits, GLenum filter) {
    frame_state();
    fprintf(frames, "[\"blit\",%d,%d,%d,%d,%d,%d,%d,%d,%d,%u,%u]\n", integer(GL_READ_FRAMEBUFFER_BINDING),
            x, y, x1, y1, u, v, u1, v1, bits, filter);
}

static void uniforms(GLuint p) {
    GLint length, n;
    glGetProgramiv(p, GL_ACTIVE_UNIFORM_MAX_LENGTH, &length);
    glGetProgramiv(p, GL_ACTIVE_UNIFORMS, &n);
    char name[length + 16];
    const char *sep = "";
    for (int i = 0; i < n; i++) {
        GLint count;
        GLenum type;
        glGetActiveUniform(p, i, length, NULL, &count, &type, name);
        if (glGetUniformLocation(p, name) < 0) continue; // captured as a block below
        char *suffix = strrchr(name, '[');
        if (count > 1 && (!suffix || strcmp(suffix, "[0]"))) fail("nested uniform array");
        fprintf(frames, "%s\"%s\":[", sep, name);
        sep = ",";
        for (int j = 0; j < count; j++) {
            if (j) sprintf(suffix, "[%d]", j);
            GLint loc = glGetUniformLocation(p, name);
            if (loc < 0) fail("missing uniform location");
            int width = 0;
            switch (type) {
            case GL_FLOAT: width = 1; break;
            case GL_FLOAT_VEC2: width = 2; break;
            case GL_FLOAT_VEC3: width = 3; break;
            case GL_FLOAT_VEC4: width = 4; break;
            case GL_FLOAT_MAT3: width = 9; break;
            case GL_FLOAT_MAT4: width = 16; break;
            case GL_UNSIGNED_INT: {
                GLuint value;
                glGetUniformuiv(p, loc, &value);
                fprintf(frames, "%s%u", j ? "," : "", value);
                continue;
            }
            case GL_INT: case GL_BOOL: case GL_SAMPLER_2D: case GL_SAMPLER_3D:
            case GL_SAMPLER_CUBE: case GL_SAMPLER_2D_SHADOW: break;
            default: fprintf(stderr, "%s: %#x\n", name, type); fail("unsupported uniform type");
            }
            if (width) {
                GLfloat values[16];
                glGetUniformfv(p, loc, values);
                for (int k = 0; k < width; k++) {
                    if (j || k) fputc(',', frames);
                    // Probe volumes use infinite bounds. Typed arrays
                    // convert the string forms back to IEEE values.
                    if (isinf(values[k])) fputs(values[k] < 0 ? "\"-Infinity\"" : "\"Infinity\"", frames);
                    else if (isnan(values[k])) fputs("\"NaN\"", frames);
                    else fprintf(frames, "%.9g", values[k]);
                }
            } else {
                GLint value;
                glGetUniformiv(p, loc, &value);
                fprintf(frames, "%s%d", j ? "," : "", value);
            }
        }
        fputc(']', frames);
    }
}

// Match the native player's compatibility shader. Lights and material
// properties here are already in eye space, after the game's transforms.
static void fixed_uniforms(void) {
    GLfloat ambient[4], material[4], emission[4], spec[4], diffuse[4], shininess;
    glGetFloatv(GL_LIGHT_MODEL_AMBIENT, ambient);
    glGetMaterialfv(GL_FRONT, GL_AMBIENT, material);
    glGetMaterialfv(GL_FRONT, GL_EMISSION, emission);
    glGetMaterialfv(GL_FRONT, GL_SPECULAR, spec);
    glGetMaterialfv(GL_FRONT, GL_DIFFUSE, diffuse);
    glGetMaterialfv(GL_FRONT, GL_SHININESS, &shininess);
    GLfloat lights[3][9] = {0};
    for (int i = 0; i < 3; i++) if (glIsEnabled(GL_LIGHT0 + i)) {
        GLfloat a[4];
        glGetLightfv(GL_LIGHT0+i, GL_AMBIENT, a);
        for (int k = 0; k < 3; k++) ambient[k] += a[k];
        GLenum keys[] = {GL_POSITION, GL_DIFFUSE, GL_SPECULAR};
        for (int j = 0; j < 3; j++) {
            glGetLightfv(GL_LIGHT0+i, keys[j], a);
            memcpy(lights[j] + i*3, a, 3 * sizeof(float));
        }
    }
    for (int k = 0; k < 3; k++) ambient[k] = ambient[k]*material[k] + emission[k];
    fprintf(frames, "\"image\":[0],\"textured\":[%d],\"lit\":[%d],\"sphere\":[%d],\"sprite\":[%d],"
            "\"separateSpecular\":[%d],\"shininess\":[%.9g]", glIsEnabled(GL_TEXTURE_2D) && integer(GL_TEXTURE_BINDING_2D),
            glIsEnabled(GL_LIGHTING), glIsEnabled(GL_TEXTURE_GEN_S) && glIsEnabled(GL_TEXTURE_GEN_T),
            glIsEnabled(GL_POINT_SPRITE), integer(GL_LIGHT_MODEL_COLOR_CONTROL) == GL_SEPARATE_SPECULAR_COLOR, shininess);
    GLfloat model[16], projection[16], texture[16], point[4], range[2];
    glGetFloatv(GL_MODELVIEW_MATRIX, model);
    glGetFloatv(GL_PROJECTION_MATRIX, projection);
    glGetFloatv(GL_TEXTURE_MATRIX, texture);
    glGetFloatv(GL_POINT_SIZE, point);
    glGetFloatv(GL_POINT_DISTANCE_ATTENUATION, point+1);
    glGetFloatv(GL_POINT_SIZE_MIN, range);
    glGetFloatv(GL_POINT_SIZE_MAX, range+1);
#define VALUE(name, data, size) fputs(",\"" name "\":", frames); vector(data, size)
    VALUE("model", model, 16); VALUE("projection", projection, 16); VALUE("textureMatrix", texture, 16);
    VALUE("point", point, 4); VALUE("pointRange", range, 2);
    VALUE("ambient", ambient, 3); VALUE("specular", spec, 3); VALUE("diffuse", diffuse, 4);
    VALUE("direction[0]", lights[0], 9); VALUE("lightColor[0]", lights[1], 9); VALUE("highlight[0]", lights[2], 9);
#undef VALUE
}

static void read_buffer(GLuint id, uintptr_t offset, size_t size, void *dst) {
    if (!id) {
        if (!offset) fail("null client array");
        memcpy(dst, (void *)offset, size);
        return;
    }
    glBindBuffer(GL_ARRAY_BUFFER, id);
    GLint64 limit;
    glGetBufferParameteri64v(GL_ARRAY_BUFFER, GL_BUFFER_SIZE, &limit);
    if (offset > (uint64_t)limit || size > (uint64_t)limit - offset) fail("vertex or index range outside buffer");
    glGetBufferSubData(GL_ARRAY_BUFFER, offset, size, dst);
}

// A range binding can point inside a ring buffer reused on the next draw.
// Copy only the block at that offset, not the rest of the allocation.
static void blocks(GLuint program) {
    GLint count, length;
    glGetProgramiv(program, GL_ACTIVE_UNIFORM_BLOCKS, &count);
    if (!count) return;
    glGetProgramiv(program, GL_ACTIVE_UNIFORM_BLOCK_MAX_NAME_LENGTH, &length);
    char name[length + 1];
    fputs(",[", frames);
    for (int i = 0; i < count; i++) {
        GLint slot, id, bytes;
        GLint64 start, size;
        glGetActiveUniformBlockName(program, i, length, NULL, name);
        glGetActiveUniformBlockiv(program, i, GL_UNIFORM_BLOCK_BINDING, &slot);
        glGetActiveUniformBlockiv(program, i, GL_UNIFORM_BLOCK_DATA_SIZE, &bytes);
        glGetIntegeri_v(GL_UNIFORM_BUFFER_BINDING, slot, &id);
        glGetInteger64i_v(GL_UNIFORM_BUFFER_START, slot, &start);
        glGetInteger64i_v(GL_UNIFORM_BUFFER_SIZE, slot, &size);
        if (!id || bytes <= 0 || (size && size < bytes) || start < 0 || (uint64_t)start > UINTPTR_MAX) {
            fprintf(stderr, "%s: %d at %lld (%lld bytes, need %d)\n", name, id, (long long)start, (long long)size, bytes);
            fail("missing or short uniform block");
        }
        void *data = allocate(bytes);
        read_buffer(id, start, bytes, data);
        fprintf(frames, "%s[\"%s\",", i ? "," : "", name);
        blob(data, bytes);
        fputc(']', frames);
        free(data);
    }
    fputc(']', frames);
}

// Normalize base-vertex draws and keep only the span of each attribute
// addressed by this batch. This also snapshots mutable streaming buffers.
static void frame_draw(GLenum mode, int count, GLenum type, const void *ptr, int first, int instances) {
    // Feedback-only passes have no pixels. Their outputs are captured as
    // ordinary vertex streams when a later draw actually consumes them.
    if (glIsEnabled(GL_RASTERIZER_DISCARD)) return;
    frame_state();
    GLuint program = integer(GL_CURRENT_PROGRAM), saved = integer(GL_ARRAY_BUFFER_BINDING);
    fprintf(frames, "[\"draw\",%u,%u,%d,%d,", program, mode, count, instances);
    // Later calibration frames need transforms, never geometry or the
    // textures (including depth buffers) produced by earlier passes.
    if (uniforms_only) {
        fputs("null,[],{", frames);
        goto inputs;
    }
    size_t vertices = count;
    if (type) {
        size_t width = type == GL_UNSIGNED_INT ? 4 : type == GL_UNSIGNED_SHORT ? 2 : type == GL_UNSIGNED_BYTE ? 1 : 0;
        if (!width || (size_t)count > SIZE_MAX / 4) fail("invalid index format");
        GLuint *indices = allocate((size_t)count * 4);
        read_buffer(integer(GL_ELEMENT_ARRAY_BUFFER_BINDING), (uintptr_t)ptr, count * width, indices);
        GLuint lo = UINT32_MAX, hi = 0;
        for (int j = count - 1; j >= 0; j--) {
            GLuint value = 0;
            memcpy(&value, (char *)indices + j * width, width);
            if (value < lo) lo = value;
            if (value > hi) hi = value;
            indices[j] = value;
        }
        if ((int64_t)first + lo < 0 || (int64_t)first + hi > INT32_MAX) fail("invalid vertex range");
        for (int j = 0; j < count; j++) indices[j] -= lo;
        first += lo;
        vertices = hi - lo + 1;
        blob(indices, (size_t)count * 4);
        free(indices);
    } else fputs("null", frames);
    fputs(",[", frames);
    const GLenum legacy[][6] = {
        {GL_VERTEX_ARRAY, GL_VERTEX_ARRAY_BUFFER_BINDING, GL_VERTEX_ARRAY_SIZE, GL_VERTEX_ARRAY_TYPE, GL_VERTEX_ARRAY_STRIDE, GL_VERTEX_ARRAY_POINTER},
        {GL_NORMAL_ARRAY, GL_NORMAL_ARRAY_BUFFER_BINDING, 0, GL_NORMAL_ARRAY_TYPE, GL_NORMAL_ARRAY_STRIDE, GL_NORMAL_ARRAY_POINTER},
        {GL_TEXTURE_COORD_ARRAY, GL_TEXTURE_COORD_ARRAY_BUFFER_BINDING, GL_TEXTURE_COORD_ARRAY_SIZE, GL_TEXTURE_COORD_ARRAY_TYPE, GL_TEXTURE_COORD_ARRAY_STRIDE, GL_TEXTURE_COORD_ARRAY_POINTER},
        {GL_COLOR_ARRAY, GL_COLOR_ARRAY_BUFFER_BINDING, GL_COLOR_ARRAY_SIZE, GL_COLOR_ARRAY_TYPE, GL_COLOR_ARRAY_STRIDE, GL_COLOR_ARRAY_POINTER},
    };
    int n = 4;
    if (program) glGetProgramiv(program, GL_ACTIVE_ATTRIBUTES, &n);
    const char *sep = "";
    for (int j = 0; j < n; j++) {
        GLint index = j, id, size, kind, stride, normalized, divisor = 0, integral = 0;
        void *pointer;
        if (program) {
            char name[512];
            GLenum format;
            glGetActiveAttrib(program, j, sizeof name, NULL, &size, &format, name);
            if (!strncmp(name, "gl_", 3)) continue;
            index = glGetAttribLocation(program, name);
            integral = format == GL_UNSIGNED_INT || (format >= GL_UNSIGNED_INT_VEC2 && format <= GL_UNSIGNED_INT_VEC4);
            if (index < 0 || size != 1 || (!integral && format != GL_FLOAT && (format < GL_FLOAT_VEC2 || format > GL_FLOAT_VEC4))) {
                fprintf(stderr, "%s: %#x\n", name, format);
                fail("unsupported shader attribute");
            }
            GLint enabled;
            glGetVertexAttribiv(index, GL_VERTEX_ATTRIB_ARRAY_ENABLED, &enabled);
            if (!enabled) {
                if (integral) fail("constant integer attribute");
                GLfloat v[4];
                glGetVertexAttribfv(index, GL_CURRENT_VERTEX_ATTRIB, v);
                fprintf(frames, "%s[%d,", sep, index); vector(v, 4); fputc(']', frames);
                sep = ",";
                continue;
            }
            glGetVertexAttribiv(index, GL_VERTEX_ATTRIB_ARRAY_BUFFER_BINDING, &id);
            glGetVertexAttribiv(index, GL_VERTEX_ATTRIB_ARRAY_SIZE, &size);
            glGetVertexAttribiv(index, GL_VERTEX_ATTRIB_ARRAY_TYPE, &kind);
            glGetVertexAttribiv(index, GL_VERTEX_ATTRIB_ARRAY_STRIDE, &stride);
            glGetVertexAttribiv(index, GL_VERTEX_ATTRIB_ARRAY_NORMALIZED, &normalized);
            glGetVertexAttribiv(index, GL_VERTEX_ATTRIB_ARRAY_DIVISOR, &divisor);
            glGetVertexAttribPointerv(index, GL_VERTEX_ATTRIB_ARRAY_POINTER, &pointer);
        } else {
            const GLenum *attr = legacy[j];
            if (!glIsEnabled(attr[0])) {
                if (j == 3) {
                    fprintf(frames, "%s[3", sep); field(GL_CURRENT_COLOR, 4); fputc(']', frames);
                }
                continue;
            }
            id = integer(attr[1]); size = attr[2] ? integer(attr[2]) : 3;
            kind = integer(attr[3]); stride = integer(attr[4]); normalized = j == 3 || j == 1;
            glGetPointerv(attr[5], &pointer);
        }
        size_t bytes = kind == GL_FLOAT || kind == GL_UNSIGNED_INT ? 4 :
                       kind == GL_SHORT || kind == GL_UNSIGNED_SHORT || kind == GL_HALF_FLOAT ? 2 :
                       kind == GL_BYTE || kind == GL_UNSIGNED_BYTE ? 1 : 0;
        if (!bytes || size < 1 || size > 4 || stride < 0 || first < 0) fail("unsupported vertex layout");
        bytes *= size;
        if (!stride) stride = bytes;
        if ((size_t)stride < bytes) fail("overlapping attributes");
        size_t rows = divisor ? (size_t)(instances - 1) / divisor + 1 : vertices;
        uint64_t span = (rows - 1) * (uint64_t)stride + bytes;
        uint64_t start = divisor ? 0 : (uint64_t)first * stride;
        if (span > SIZE_MAX || start > UINTPTR_MAX - (uintptr_t)pointer) fail("vertex span overflow");
        GLubyte *data = allocate(span);
        read_buffer(id, (uintptr_t)pointer + start, span, data);
        if (bytes != (size_t)stride) for (size_t k = 1; k < rows; k++)
            memmove(data + k * bytes, data + k * stride, bytes);
        fprintf(frames, "%s[%d,%d,%d,%d,%d,", sep, index, size, kind, normalized, divisor);
        blob(data, rows * bytes);
        free(data);
        if (integral) fputs(",true", frames);
        fputc(']', frames);
        sep = ",";
    }
    fputs("],{", frames);
inputs:
    if (program) uniforms(program); else fixed_uniforms();
    fputc('}', frames);
    if (program) blocks(program);
    glBindBuffer(GL_ARRAY_BUFFER, saved);
    fputs("]\n", frames);
}
