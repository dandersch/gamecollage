"""Exercise the real SDL/EGL dispatch path and the public trace commands."""

import base64
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


TOOL = [sys.executable, Path(__file__).with_name('tracegpu.py')]


class TraceGPUTest(unittest.TestCase):
    def test_recycled_names_and_readback_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / 'events'
            trace.write_text('''new shader 1 2
new program 3
link 3 1 2
new texture 4
upload 4 128 0
draw glDrawArrays program:3 sample:4
read
new shader 1 2
new program 5
link 5 1 2
new texture 4
upload 4 64 0
draw glDrawArrays program:3 target:4
read source:4
''')
            report = json.loads(subprocess.check_output([*TOOL, 'report', '--boundary', 'read',
                                                         '--start', '1', '--stop', '2', trace]))
            self.assertEqual(report['usedUploadBytes'], 64)
            self.assertEqual(report['resources'], {'program:3@1': ['program'], 'shader:1@1': ['stage'],
                                                   'shader:2@1': ['stage'], 'texture:4@2': ['source', 'target']})

    @unittest.skipUnless(sys.platform == 'linux' and shutil.which('cc') and shutil.which('pkg-config') and
                         subprocess.call(['pkg-config', '--exists', 'sdl2', 'egl', 'gl']) == 0,
                         'needs SDL2 and desktop GL/EGL development files')
    def test_bound_but_unreferenced_objects(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'triangle'
            trace = Path(tmp) / 'events'
            env = dict(os.environ, SDL_VIDEODRIVER='offscreen', LIBGL_ALWAYS_SOFTWARE='1')
            subprocess.run(['cc', '-x', 'c', '-', '-o', binary, '-lSDL2', '-lGL'],
                           input=TRIANGLE, text=True, check=True)
            for mode in ('record', 'probe'):
                pixel = subprocess.check_output([*TOOL, mode, trace, '--', binary], env=env)
                self.assertEqual(pixel, bytes([21, 42, 0, 255]))
            report = json.loads(subprocess.check_output([*TOOL, 'report', trace]))
            self.assertEqual(report['gaps'], {})
            self.assertEqual(report['calls'], {'glDrawElements': 1, 'read': 1, 'swap': 1})
            self.assertEqual(report['created']['buffer'], 4)
            self.assertEqual(report['used']['buffer'], 3)
            self.assertEqual([u['used'] for u in report['uploads']], [True, False, True, False])
            self.assertEqual(report['usedUploadBytes'], 8)

            capture = Path(tmp) / 'cut'
            actual = subprocess.check_output([*TOOL, 'capture', '--frames', '0', capture, '--', binary], env=env)
            self.assertEqual(actual, pixel)
            self.assertEqual((capture / '0.rgba').read_bytes(), pixel * 64)
            with gzip.open(capture / 'draws.json.gz') as stream:
                payload = json.load(stream)
            blobs = [base64.b64decode(b) for b in payload['blobs']]
            self.assertEqual({b[0] for b in blobs if len(b) == 4}, {21, 42})
            self.assertIn(bytes([42, 42, 255, 0]), blobs)
            self.assertNotIn(pixel * 64, blobs)
            frame, = payload['frames']
            draw, = [c for c in frame['commands'] if c[0] == 'draw']
            self.assertEqual(draw[7], {'a[0]': [2, 0], 'blob': [0xf0000001]})
            self.assertEqual(blobs[dict(draw[8])['Tint']], b'\x01\0\0\xf0' + bytes(12))
            self.assertEqual(blobs[draw[5]], b'\0\0\0\0\1\0\0\0\2\0\0\0')

            motion = Path(tmp) / 'motion'
            addresses = subprocess.check_output([*TOOL, 'capture', '--poses', '--frames', '0,1,2,3,4', motion,
                                                 '--', binary, 'animate'], env=env, text=True).split()
            report = json.loads((motion / 'poses.json').read_text())
            track, = report['tracks']
            self.assertIn({'address': addresses[0], 'layout': 'mat4'}, track['sources'])
            self.assertNotIn(addresses[1], [s['address'] for s in track['sources']])
            self.assertEqual(track['bindings'], [{'uniform': 'q', 'draws': [[1], [0], [1], [0]]}])
            self.assertGreaterEqual(report['rejected'], 1)


TRIANGLE = r'''
#define GL_GLEXT_PROTOTYPES
#include <SDL2/SDL.h>
#include <GL/gl.h>
#include <assert.h>
#include <stdio.h>
int main(int argc, char **argv) {
    assert(!SDL_Init(SDL_INIT_VIDEO));
    SDL_Window *w = SDL_CreateWindow("", 0, 0, 8, 8, SDL_WINDOW_OPENGL);
    assert(w && SDL_GL_CreateContext(w));
    GLuint p = glCreateProgram();
    const char *src[] = {
        argc == 1 ? "#version 330\n layout(location=0) in vec2 xy; void main(){gl_Position=vec4(xy,0,1);}" :
        "#version 330\n layout(location=0) in vec2 xy; uniform mat4 q; void main(){gl_Position=q*vec4(xy,0,1);}",
        "#version 330\n uniform sampler2D a[2]; uniform uint blob; layout(std140) uniform Tint {uvec4 value;};"
        "out vec4 c; void main(){c=vec4(texture(a[0],vec2(0)).r,texture(a[1],vec2(0)).g,value.x-blob,1);}"};
    for (int i = 0; i < 2; i++) {
        GLuint s = glCreateShader(i ? GL_FRAGMENT_SHADER : GL_VERTEX_SHADER);
        glShaderSource(s, 1, &src[i], NULL);
        glCompileShader(s);
        glAttachShader(p, s);
        glDeleteShader(s);
    }
    glLinkProgram(p);
    glUseProgram(p);
    glUniform1iv(glGetUniformLocation(p, "a[0]"), 2, (GLint[]){2, 0});
    glUniform1ui(glGetUniformLocation(p, "blob"), 0xf0000001u);
    GLuint t[4], b[4];
    GLubyte red[] = {42, 83, 21, 127};
    glGenTextures(4, t);
    for (int i = 0; i < 4; i++) {
        glActiveTexture(GL_TEXTURE0 + i);
        glBindTexture(GL_TEXTURE_2D, t[i]);
        if (!i) glTexParameteriv(GL_TEXTURE_2D, GL_TEXTURE_SWIZZLE_RGBA, (GLint[]){GL_RED,GL_RED,GL_ONE,GL_ZERO});
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, 1, 1, 0, GL_RGBA, GL_UNSIGNED_BYTE,
                     (GLubyte[]){red[i], 0, 0, 255});
    }
    glGenBuffers(4, b);
    GLint offset;
    glGetIntegerv(GL_UNIFORM_BUFFER_OFFSET_ALIGNMENT, &offset);
    glBindBuffer(GL_UNIFORM_BUFFER, b[3]);
    glBufferData(GL_UNIFORM_BUFFER, offset+32, NULL, GL_STATIC_DRAW);
    glBufferSubData(GL_UNIFORM_BUFFER, offset, 16, (GLuint[]){0xf0000001u,0,0,0});
    glUniformBlockBinding(p, glGetUniformBlockIndex(p, "Tint"), 5);
    glBindBufferRange(GL_UNIFORM_BUFFER, 5, b[3], offset, 32);
    glBindBuffer(GL_ARRAY_BUFFER, b[0]);
    float xy[] = {-1,-1, 3,-1, -1,3};
    glBufferData(GL_ARRAY_BUFFER, sizeof xy, xy, GL_STATIC_DRAW);
    glVertexAttribPointer(0, 2, GL_FLOAT, 0, 0, NULL);
    glEnableVertexAttribArray(0);
    glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, b[1]);
    glBufferData(GL_ELEMENT_ARRAY_BUFFER, 3, (GLubyte[]){0,1,2}, GL_STATIC_DRAW);
    glBindBuffer(GL_ARRAY_BUFFER, b[2]);
    typeof(&glDrawElements) draw = SDL_GL_GetProcAddress("glDrawElements");
    if (argc > 1) {
        // The static draw changes order. A second heap copy agrees on
        // every training frame, then goes stale on the blind sample.
        float *live = calloc(16, sizeof(float)), *old = calloc(16, sizeof(float));
        printf("%p %p\n", (void *)live, (void *)old);
        live[0] = live[5] = live[10] = live[15] = 1;
        float still[16];
        memcpy(still, live, sizeof still);
        for (int i = 0; i < 5; i++) {
            live[12] = (i+1) * .125f;
            live[13] = -.375f;
            live[0] = 1.f + i*.25f;
            if (i < 4) memcpy(old, live, sizeof still);
            glClear(GL_COLOR_BUFFER_BIT);
            for (int j = 0; j < 2; j++) {
                glUniformMatrix4fv(glGetUniformLocation(p, "q"), 1, GL_FALSE, j == i%2 ? live : still);
                draw(GL_TRIANGLES, 3, GL_UNSIGNED_BYTE, NULL);
            }
            SDL_GL_SwapWindow(w);
        }
        return 0;
    }
    draw(GL_TRIANGLES, 3, GL_UNSIGNED_BYTE, NULL);
    GLint unit;
    glGetIntegerv(GL_ACTIVE_TEXTURE, &unit);
    assert(unit == GL_TEXTURE3);
    GLubyte rgba[4];
    glReadPixels(4, 4, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
    assert(glGetError() == GL_NO_ERROR);
    fwrite(rgba, 1, 4, stdout);
    SDL_GL_SwapWindow(w);
}
'''
