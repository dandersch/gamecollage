"""Exercise the real SDL/EGL dispatch path and the public trace commands."""

import base64
import gzip
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

import bindings
import camera


TOOL = [sys.executable, Path(__file__).with_name('tracegpu.py')]


class TraceGPUTest(unittest.TestCase):
    def test_camera_direction_from_visible_origins(self):
        def pose(x, z):
            return [1,0,0,0, 0,1,0,0, 0,0,1,0, x,0,z,1]

        world, view = pose(2, 8), pose(-2, -8)
        projection = [.5,0,0,0, 0,1,0,0, 0,0,-1,-1, 0,0,-.25,0]
        commands = [['state', [0,0,16,8], None, [1,1,1,1]]]
        for x in (1, 3):
            commands.append(['draw', 1, 0, 0, 0, 0, 0, {'a': pose(x, 0)}, [['b', 0]]])
        for a, b in ((world, view), (view, world)):
            block = struct.pack('<52f', *a, 8,7,6,5, *projection, *b)
            result = camera.discover(commands, 16, 8, lambda _: block)
            self.assertEqual(list(result['matrix']), world)
            self.assertAlmostEqual(result['fov'], 90)
        # An orthographic pass isn't evidence. If both directions see
        # the same objects, neither matrix order nor offset breaks the tie.
        ortho = struct.pack('<48f', *view, *pose(0, 0), *world)
        self.assertIsNone(camera.discover(commands, 16, 8, lambda _: ortho))
        for cmd in commands[1:]:
            cmd[7]['a'][14] = -24
        self.assertIsNone(camera.discover(commands, 16, 8, lambda _: block))

    def test_competing_perspective_views(self):
        def draw(z):
            vp = [1,0,0,0, 0,1,0,0, 0,0,-1,-1, 0,0,z-.25,z]
            return ['draw', 1, 0, 0, 0, 0, 0, {'p': vp, 'q': [0, 0, z]}]

        color = ['state', [0,0,8,8], None, [1,1,1,1]]
        depth = ['state', [0,0,8,8], None, [0,0,0,0]]
        commands = [color, draw(8), depth, draw(3)]
        self.assertEqual(camera.discover(commands, 8, 8, None)['matrix'][14], 8)
        commands[2] = color
        self.assertIsNone(camera.discover(commands, 8, 8, None))

    def test_only_active_body_in_uniform_range(self):
        def pair(x):
            axes = [1,0,0,0, 0,1,0,0, 0,0,1,0]
            return struct.pack('<32f', *axes, x,0,0,1, *axes, -x,0,0,1)

        eye = [0,0,8]
        uniforms = dict(p=[1,0,0,0, 0,1,0,0, 0,0,-1,-1, 0,0,7.75,8], q=eye)
        commands = [['state', [0,0,8,8], None, [1,1,1,1]]]
        # A static object and two live bodies. All three ranges also
        # contain a later record that matches a different live body.
        blobs = []
        for x, stale in [(9,2), (2,3), (3,2)]:
            commands.append(['draw', 1, 4, 3, 1, None, [], uniforms, [['b', len(blobs)]]])
            blobs.append(base64.b64encode(bytes(16) + pair(x) + pair(stale)).decode())
        payload = dict(frames=[dict(commands=commands, width=8, height=8)], blobs=blobs)
        bindings.bind_blocks(payload, [[3,0,0], [2,0,0]], eye)
        self.assertEqual({i: refs for i, _, refs in payload['bodies']}, {0: [(2,16)], 1: [(1,16)]})
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            bindings.bind_blocks(payload, [[2,0,0], [2.001,0,0]], eye)

        # An inverse view in a screen-space pass loses several float ulps.
        # A sky centered at the same eye must translate but not rotate.
        uniforms['inverse'] = [1,0,0,0, 0,1,0,0, 0,0,-1,0, 0,0,8.000012,1]
        uniforms['sky'] = [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,8,1]
        bindings.bind_blocks(payload, [[3,0,0], [2,0,0]], eye)
        self.assertIn((0, 'inverse', 'camera'), payload['fields'])
        self.assertIn((0, 'sky', 'center'), payload['fields'])

        # The active subrange contains two children of one rigid parent.
        # Neither child is at the parent's origin. Ignore duplicate records
        # in the same buffer on both sides of the actual submission.
        uniforms.update(unity_BaseInstanceID=[1], bounds=['Infinity']*3)
        commands[1:] = [['draw', 1, 4, 3, 2, None, [], uniforms, [['b', 0]]]]
        blobs[:] = [base64.b64encode(pair(2) + pair(3) + pair(2) + pair(3)).decode()]
        parts = [(0, struct.unpack_from('<16f', pair(x)), struct.unpack_from('<16f', pair(x-5))) for x in (2,3)]
        bindings.bind_blocks(payload, [[5,0,0]], eye, parts)
        self.assertEqual({local[12]: refs for _, local, refs in payload['bodies']}, {-2: [(0,128)], -3: [(0,256)]})
        commands[1][4] = 1
        with self.assertRaisesRegex(ValueError, '1 of 2 rigid parts'):
            bindings.bind_blocks(payload, [[5,0,0]], eye, parts)

    def test_entity_batches_follow_motion_not_draw_order(self):
        def frame(z, objects):
            vp = [1,0,0,0, 0,1,0,0, 0,0,-1,-1, 0,0,z-.25,z]
            basis = [1,0,0,0, 0,1,0,0, 0,0,1,0]
            commands = [['target', 0], ['state', [0,0,8,8], None, [1,1,1,1]]]
            for x, tint in objects:
                uniforms = dict(a=vp, b=[0,0,z], c=basis+[x,0,0,1], d=basis, e=[tint])
                commands.append(['draw', 9, 4, 3, 1, None, [], uniforms])
            return dict(commands=commands, width=8, height=8)

        frames = [frame(8, [(1,0), (2,1), (3,0)]), frame(5, [(3,0), (2,1), (-1,0)])]
        positions = [{1:[x,0,0], 2:[2,0,0], 3:[3,0,0], 4:[0,0,z], 5:[0,0,8]}
                     for x, z in [(1,8), (-1,5)]]
        payload = dict(frames=frames, openingBlobs=1, blobs=['first','later'])
        positions[1][5] = [0,0,5]
        with self.assertRaisesRegex(ValueError, 'unique moving camera'):
            bindings.bind_entities(payload, positions)
        positions[1][5] = [0,0,8]
        positions[1][1] = [1,0,0]
        with self.assertRaisesRegex(ValueError, 'unique entity'):
            bindings.bind_entities(payload, positions)
        positions[1][1] = [-1,0,0]
        bindings.bind_entities(payload, positions)
        self.assertEqual(payload['camera'], 4)
        self.assertCountEqual(payload['batches'], [[1,3], [2]])
        self.assertEqual(payload['blobs'], ['first'])
        self.assertEqual(len(payload['frames']), 1)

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

            samples = Path(tmp) / 'samples'
            subprocess.check_output([*TOOL, 'capture', '--uniform-samples', '--frames', '1,4', samples,
                                     '--', binary, 'animate'], env=env)
            with gzip.open(samples / 'draws.json.gz') as stream:
                first, last = json.load(stream)['frames']
            self.assertTrue(next(c[6] for c in first['commands'] if c[0] == 'draw'))
            sample = next(c for c in last['commands'] if c[0] == 'draw')
            self.assertEqual(sample[5:7], [None, []])
            self.assertEqual(sample[7]['q'][12], .625)
            self.assertIn('Tint', dict(sample[8]))

            motion = Path(tmp) / 'motion'
            addresses = subprocess.check_output([*TOOL, 'capture', '--poses', '--frames', '0,1,2,3,4', motion,
                                                 '--', binary, 'animate'], env=env, text=True).split()
            report = json.loads((motion / 'poses.json').read_text())
            track, = report['tracks']
            self.assertIn({'address': addresses[0], 'layout': 'mat4'}, track['sources'])
            self.assertNotIn(addresses[1], [s['address'] for s in track['sources']])
            self.assertEqual(track['bindings'], [{'uniform': 'q', 'draws': [[1], [0], [1], [0]]}])
            self.assertGreaterEqual(report['rejected'], 1)
            view = report['camera']
            self.assertIn({'address': addresses[2], 'layout': 'xyz'}, view['sources'])
            self.assertEqual([v['matrix'][12:15] for v in view['samples']], [[i, 2, 8] for i in range(5)])
            self.assertAlmostEqual(view['samples'][0]['fov'], 90)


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
        "#version 330\n layout(location=0) in vec2 xy; uniform mat4 q,r; uniform vec3 s;"
        "void main(){gl_Position=r*q*vec4(xy+s.xy,0,1);}",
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
        float *eye = calloc(3, sizeof(float));
        printf("%p %p %p\n", (void *)live, (void *)old, (void *)eye);
        live[0] = live[5] = live[10] = live[15] = 1;
        float still[16];
        memcpy(still, live, sizeof still);
        for (int i = 0; i < 5; i++) {
            live[12] = (i+1) * .125f;
            live[13] = -.375f;
            live[0] = 1.f + i*.25f;
            if (i < 4) memcpy(old, live, sizeof still);
            eye[0] = i; eye[1] = 2; eye[2] = 8;
            glUniform3fv(glGetUniformLocation(p, "s"), 1, eye);
            glUniformMatrix4fv(glGetUniformLocation(p, "r"), 1, GL_FALSE,
                               (float[]){1,0,0,0, 0,1,0,0, 0,0,-1,-1, -i,-2,7.75f,8});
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
