import { replay } from "./replay.mjs";

// Live players prepare their bindings before replay compiles the draws.
export async function openFrame(gpu) {
  const stream = new Blob([Uint8Array.fromBase64(gpu)]).stream().pipeThrough(new DecompressionStream('gzip'));
  const {frames:[frame], blobs, ...metadata} = await new Response(stream).json();
  const canvas = Object.assign(document.createElement('canvas'), {width:frame.width, height:frame.height});
  canvas.style.objectFit = 'cover';
  const gl = canvas.getContext('webgl2', {antialias:false, alpha:false});
  if (!gl) throw Error('This cut needs WebGL 2');
  return {...metadata, canvas, frame, compile:bindings =>
    replay(gl, frame, blobs.map(s => Uint8Array.fromBase64(s)), linkProgram, bindings)};
}

// Shared by the live CPU player and isolated GPU captures. Without
// programmable stages, emulate the compatibility pipeline in WebGL 2.
export function linkProgram(gl, stages, inputs = {}, feedback) {
  if (!stages) {
    const vertex = `
      layout(location=0) in vec4 position;
      layout(location=1) in vec3 normal;
      layout(location=2) in vec2 uv;
      layout(location=3) in vec4 color;
      uniform mat4 model, projection, textureMatrix;
      uniform bool lit, sphere, separateSpecular;
      uniform vec4 diffuse, point;
      uniform vec2 pointRange;
      uniform vec3 ambient, specular;
      uniform float shininess;
      uniform vec3 direction[3], lightColor[3], highlight[3];
      out vec4 tint;
      out vec3 shine;
      out vec2 coords;
      void main() {
        vec4 eye = model * position;
        gl_Position = projection * eye;
        float d = length(eye.xyz);
        float size = point.x * inversesqrt(max(0.0001, dot(point.yzw, vec3(1.0, d, d*d))));
        gl_PointSize = clamp(size, pointRange.x, pointRange.y);
        vec3 n = normalize(transpose(inverse(mat3(model))) * normal);
        vec2 st = uv;
        if (sphere) {
          vec3 r = reflect(normalize(eye.xyz), n);
          st = r.xy / (2.0 * length(r + vec3(0,0,1))) + 0.5;
        }
        coords = (textureMatrix * vec4(st, 0, 1)).xy;
        tint = color;
        shine = vec3(0);
        if (lit) {
          vec3 rgb = ambient;
          for (int i = 0; i < 3; i++) {
            vec3 l = normalize(direction[i]);
            float lambert = dot(n, l);
            if (lambert > 0.0) {
              vec3 h = normalize(l + vec3(0,0,1));
              float f = shininess == 0.0 ? 1.0 : pow(max(0.0, dot(n, h)), shininess);
              rgb += diffuse.rgb * lightColor[i] * lambert;
              shine += specular * highlight[i] * f;
            }
          }
          // In separate mode, the texture modulates only the primary color.
          if (!separateSpecular) { rgb += shine; shine = vec3(0); }
          shine = clamp(shine, 0.0, 1.0);
          tint = vec4(clamp(rgb, 0.0, 1.0), diffuse.a);
        }
      }`;
    const fragment = `
      in vec4 tint;
      in vec3 shine;
      in vec2 coords;
      uniform sampler2D image;
      uniform bool textured, sprite;
      out vec4 frag;
      void main() {
        frag = tint;
        if (textured) frag *= texture(image, sprite ? gl_PointCoord : coords);
        frag.rgb += shine;
      }`;
    stages = [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]];
  }
  const program = gl.createProgram();
  for (const [type, source] of stages) {
    const part = gl.createShader(type);
    gl.shaderSource(part, `#version 300 es\nprecision highp float;\nprecision highp int;\n${source}`);
    gl.compileShader(part);
    if (!gl.getShaderParameter(part, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(part));
    gl.attachShader(program, part);
    gl.deleteShader(part);
  }
  for (const [name, index] of Object.entries(inputs)) gl.bindAttribLocation(program, index, name);
  if (feedback) gl.transformFeedbackVaryings(program, feedback, gl.INTERLEAVED_ATTRIBS);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(program));
  return program;
}

// OpenGL desktop cuts share a resource tracker and two drawing paths:
// fixed-function emulation and the game's own programmable pipeline.
// The profiler runs both without a WebGL context.
export function graphics(initial, data, gl, heap) {
  const s = structuredClone(initial), enabled = new Set(s.enabled);
  const textures = new Map(), buffers = new Map(), streams = new Map();
  const VBO = 34962, EBO = 34963, TEX = 3553, CUBE = 34067, FLOAT = 5126;
  const attrs = [32884, 32885, 32888, 32886]; // position, normal, UV, color
  const direct = [2929, 2884, 3042, 32823, 3089]; // depth, cull, blend, polygon offset, scissor
  const local = [TEX, 2896, 2903, 2977, 3168, 3169, 34913, 16384, 16385, 16386];
  const matrices = { 5888: "model", 5889: "projection", 5890: "texture" };
  const stacks = { model: [], projection: [], texture: [] };
  const identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
  const width = s.programs ? 9 + 2 * s.units.length : 7;
  const commands = new Uint32Array(4096 * width);
  const values = new Float32Array(commands.buffer);
  let count = 0, submitted = 0;
  const u = {};
  s.attributes ??= [];
  s.material ??= { 4608: [.2, .2, .2, 1], 4609: [.8, .8, .8, 1], 4610: [0, 0, 0, 1],
    5632: [0, 0, 0, 1], 5633: [0] };
  s.lights ??= [0, 1, 2].map(i => ({ 4608: [0, 0, 0, 1], 4609: [1, 1, 1, 1],
    4610: [1, 1, 1, 1], 4611: [0, 0, 1, 0] }));

  function require(ok, message) {
    if (!ok) throw Error(`Unsupported graphics state: ${message}`);
  }
  function floats(p, n) {
    const a = data(p, n * 4);
    return Array.from(new Float32Array(a.buffer, a.byteOffset, n));
  }
  function multiply(a, b) {
    const result = new Array(b.length);
    for (let j = 0; j < b.length; j += 4) for (let i = 0; i < 4; i++) {
      result[j + i] = Math.fround(a[i] * b[j] + a[i + 4] * b[j + 1] + a[i + 8] * b[j + 2] + a[i + 12] * b[j + 3]);
    }
    return result;
  }
  function mult(b) {
    const key = matrices[s.mode];
    s[key] = multiply(s[key], b);
  }
  function enable(cap, on) {
    if (on) enabled.add(cap);
    else enabled.delete(cap);
    if (direct.includes(cap)) {
      if (on) gl?.enable(cap);
      else gl?.disable(cap);
    } else require(local.includes(cap), `capability ${cap}`);
  }

  let library, blobs, streaming;
  // Wasm memory isn't populated until after the host calls have been linked.
  function prepare() {
    if (!gl) return;
    if (s.library) {
      blobs = s.library.blobs.map(([p, size]) => data(p, size));
      library = replay(gl, s.library, blobs, linkProgram);
    }
    gl.bindVertexArray(streaming = gl.createVertexArray());
    if (s.programs) return;
    const program = library?.programs.get(0)?.handle ?? linkProgram(gl);
    gl.useProgram(program);
    for (let i = 0; i < gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS); i++) {
      const { name, size } = gl.getActiveUniform(program, i);
      for (let j = 0; j < size; j++) {
        const key = name.replace("[0]", `[${j}]`);
        u[key] = gl.getUniformLocation(program, key);
      }
    }
    gl.uniform1i(u.separateSpecular, s.separateSpecular);
  }
  if (gl) {
    for (const cap of direct) enable(cap, enabled.has(cap));
    gl.clearColor(...s.clear);
    gl.blendFunc(...s.blend);
    gl.depthFunc(s.depth);
    gl.depthMask(s.depthMask ?? true);
    if (s.range) gl.depthRange(...s.range);
    if (s.viewport) gl.viewport(...s.viewport);
    if (s.scissor) gl.scissor(...s.scissor);
    gl.frontFace(s.winding);
    gl.cullFace(s.face);
  }

  // Keep desktop locations in the native objects and the checkpoint.
  // Resolve them to this WebGL context only on first use. In particular,
  // a linked but unused program at the cut need not carry its source.
  const programs = new Map();
  let current;
  function upload(location, value) {
    if (value.length === 16) gl.uniformMatrix4fv(location, false, value);
    else if (value.length === 9) gl.uniformMatrix3fv(location, false, value);
    else if (value.length === 4) gl.uniform4fv(location, value);
    else gl.uniform1i(location, value[0]);
  }
  function pipeline() {
    if (current?.id === s.program) return current;
    current = programs.get(s.program);
    if (!current) {
      const program = s.programs[s.program];
      require(program, `program ${s.program}`);
      const stages = program.stages.map(([type, p, size]) => {
        const source = new TextDecoder().decode(data(p, size));
        const header = /^\s*#version\s+330\s+core\s+/;
        require(header.test(source), "expected GLSL 330 core");
        return [type, source.replace(header, "")];
      });
      const handle = gl && (library?.programs.get(s.program)?.handle ?? linkProgram(gl, stages, program.inputs));
      gl?.useProgram(handle);
      const locations = {}, samplers = [];
      for (const [loc, uniform] of Object.entries(program.uniforms)) {
        const [name, type, value] = uniform;
        if (type === 35678 || type === 35680) samplers.push(uniform);
        if (gl) {
          locations[loc] = gl.getUniformLocation(handle, name);
          upload(locations[loc], value);
        }
      }
      current = { id: s.program, handle, locations, samplers, attributes: Object.values(program.inputs) };
      programs.set(s.program, current);
    } else gl?.useProgram(current.handle);
    return current;
  }
  function uniform(loc, value, n = 1, transpose = 0) {
    if (loc === -1) return;
    const { locations } = pipeline();
    const field = s.programs[s.program].uniforms[loc];
    require(n === 1 && !transpose && field?.[2].length === value.length, `uniform ${s.program}/${loc}`);
    // Match gpu.c in submission order. Restoring a program on first link
    // isn't a guest write and must not add anything to the trace.
    require(count + 4 + value.length <= commands.length, "too many uniforms");
    commands.set([0xffffffff, s.program, loc, value.length], count);
    (value.length === 1 ? commands : values).set(value, count + 4);
    count += 4 + value.length;
    field[2] = value;
    if (gl) upload(locations[loc], value);
  }

  // Upload on first use. Merely being resident at the cut doesn't make an
  // object part of the slice. Never dereference a driver-side handle.
  function invalidate(id) {
    if (gl && textures.has(id) && library?.textures.get(id) !== textures.get(id)) gl.deleteTexture(textures.get(id));
    textures.delete(id);
  }
  function texture(id, target = TEX) {
    if (!textures.has(id)) {
      const [p, w, h, wrapS, wrapT, min, mag, kind = TEX] = s.textures[id] ?? [];
      require(p && w && h && kind === target, `texture ${id}/${target}`);
      const faces = target === CUBE ? 6 : 1, size = w * h * 4;
      const raw = data(p, size * faces);
      // A later upload can reuse the name but never the cut's backing.
      const captured = library && s.library.images[id] === p && library.textures.get(id);
      const object = captured || gl?.createTexture();
      textures.set(id, object);
      if (gl) {
        gl.bindTexture(target, object);
        for (let i = 0; !captured && i < faces; i++) {
          const face = faces === 1 ? TEX : gl.TEXTURE_CUBE_MAP_POSITIVE_X + i;
          gl.texImage2D(face, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, raw, size * i);
        }
        gl.texParameteri(target, gl.TEXTURE_WRAP_S, wrapS);
        gl.texParameteri(target, gl.TEXTURE_WRAP_T, wrapT);
        gl.texParameteri(target, gl.TEXTURE_MIN_FILTER, min);
        gl.texParameteri(target, gl.TEXTURE_MAG_FILTER, mag);
        if (!captured && min >= 9984) gl.generateMipmap(target);
      }
    } else gl?.bindTexture(target, textures.get(id));
  }
  function buffer(target, id) {
    if (!buffers.has(id)) {
      const raw = data(...s.buffers[id]);
      const object = gl?.createBuffer();
      buffers.set(id, object);
      gl?.bindBuffer(target, object);
      gl?.bufferData(target, raw, gl.STATIC_DRAW);
    } else gl?.bindBuffer(target, buffers.get(id));
  }
  function pointer(i, size, type, stride, offset) {
    s.attributes[i] = [s.vbo, size, type, stride, offset];
  }
  // Match a static draw once by its actual indexed vertex spans. Identical
  // counts, texture names or positions in the frame are not identities.
  // Client arrays and rewritten buffers always use the streaming path.
  const meshes = new Map(), changed = new Set();
  function mesh(mode, first, n, type, inputs) {
    if (!n || (type && changed.has(s.ebo))) return;
    const live = [];
    for (const i of inputs) {
      const a = s.programs ? s.inputs[i].enabled && s.inputs[i].pointer : enabled.has(attrs[i]) && s.attributes[i];
      if (!a) continue;
      if (!a[0] || changed.has(a[0])) return;
      live[i] = a;
    }
    const key = JSON.stringify([s.program, mode, first, n, type, type && s.ebo, live]);
    if (meshes.has(key)) return meshes.get(key);
    let base = first, rows = n, ids;
    if (type) {
      const Index = { 5121: Uint8Array, 5123: Uint16Array, 5125: Uint32Array }[type];
      if (!Index) return;
      const raw = data(...s.buffers[s.ebo]);
      if (first % Index.BYTES_PER_ELEMENT || first + n * Index.BYTES_PER_ELEMENT > raw.length) return;
      ids = new Index(raw.buffer, raw.byteOffset + first, n);
      base = ids.reduce((a, b) => Math.min(a, b), Infinity);
      rows = ids.reduce((a, b) => Math.max(a, b), 0) - base + 1;
    }
    const attributes = Object.keys(live).length;
    const match = library.draws.find(({ command: [, program, primitive, count, instances, index, layout] }) => {
      if (program !== (s.program ?? 0) || mode !== primitive || count !== n || instances !== 1 ||
          (index !== null) !== !!type || layout.length !== attributes) return false;
      if (ids) {
        const ref = new DataView(blobs[index].buffer, blobs[index].byteOffset, blobs[index].length);
        for (let j = 0; j < n; j++) if (ref.getUint32(j * 4, true) !== ids[j] - base) return false;
      }
      return layout.every(([i, size, kind, norm, divisor, blob]) => {
        if (!live[i] || divisor) return false;
        const [vbo, width, format, pitch, offset, normalized = i === 3 || i === 1] = live[i];
        if (size !== width || kind !== format || !!norm !== !!normalized) return false;
        const bytes = size * ({ 5120: 1, 5121: 1, 5122: 2, 5123: 2, 5126: 4, 5131: 2 }[kind]);
        const stride = pitch || bytes, ref = blobs[blob], raw = data(...s.buffers[vbo]);
        if (ref.length !== rows * bytes) return false;
        for (let j = 0; j < rows; j++) for (let k = 0; k < bytes; k++) {
          if (ref[j * bytes + k] !== raw[offset + (base + j) * stride + k]) return false;
        }
        return true;
      });
    });
    meshes.set(key, match?.vao);
    return match?.vao;
  }
  function submit(vao, mode, n, type) {
    gl.bindVertexArray(vao);
    if (type) gl.drawElements(mode, n, gl.UNSIGNED_INT, 0);
    else gl.drawArrays(mode, 0, n);
    gl.bindVertexArray(streaming);
  }
  function draw(mode, first, n, type) {
    require(n >= 0 && count + width <= commands.length, "draw size");
    const tex = s.programs ? s.units[s.unit][0] : s.tex;
    commands.set([mode, first, n, type, tex, s.vbo, s.ebo], count);
    count += 7;
    if (s.programs) {
      commands[count++] = s.program;
      commands[count++] = s.vao;
      for (const pair of s.units) {
        commands[count++] = pair[0];
        commands[count++] = pair[1];
      }
      // Empty batches still count in the native trace but fetch no data.
      if (!n) return;
      const { samplers, attributes } = pipeline();
      for (const [, kind, [unit]] of samplers) {
        const cube = kind === 35680;
        gl?.activeTexture(gl.TEXTURE0 + unit);
        texture(s.units[unit][+cube], cube ? CUBE : TEX);
      }
      const vao = library && mesh(mode, first, n, type, attributes);
      if (!vao && type) buffer(EBO, s.ebo);
      for (const i of attributes) {
        const input = s.inputs[i];
        if (!input.enabled) {
          gl?.vertexAttrib4fv(i, input.value);
          continue;
        }
        if (vao) continue;
        const [vbo, size, kind, stride, offset, normalized] = input.pointer;
        buffer(VBO, vbo);
        gl?.enableVertexAttribArray(i);
        gl?.vertexAttribPointer(i, size, kind, normalized, stride, offset);
      }
      if (vao) submit(vao, mode, n, type);
      else if (type) gl?.drawElements(mode, n, type, first);
      else gl?.drawArrays(mode, first, n);
      return;
    }
    const textured = enabled.has(TEX) && !!s.tex;
    if (textured) texture(s.tex);
    const vao = library && mesh(mode, first, n, type, attrs.keys());
    if (!vao && type) buffer(EBO, s.ebo);
    for (let i = 0; !vao && i < attrs.length; ++i) {
      if (!enabled.has(attrs[i])) {
        gl?.disableVertexAttribArray(i);
        continue;
      }
      const [vbo, size, kind, stride, offset] = s.attributes[i];
      if (vbo) buffer(VBO, vbo);
      else {
        // Particle systems can point directly into an interleaved CPU array.
        require(!type && kind === FLOAT && first === 0, "client array format");
        const raw = data(offset, (n - 1) * (stride || size * 4) + size * 4);
        if (!streams.has(i)) streams.set(i, gl?.createBuffer());
        gl?.bindBuffer(VBO, streams.get(i));
        gl?.bufferData(VBO, raw, gl.STREAM_DRAW);
      }
      gl?.enableVertexAttribArray(i);
      gl?.vertexAttribPointer(i, size, kind, i === 3, stride, vbo ? offset : 0);
    }
    if (!gl) return;
    gl.vertexAttrib4fv(3, s.color);
    gl.uniformMatrix4fv(u.model, false, s.model);
    gl.uniformMatrix4fv(u.projection, false, s.projection);
    gl.uniformMatrix4fv(u.textureMatrix, false, s.texture);
    gl.uniform1i(u.textured, textured);
    gl.uniform1i(u.sphere, enabled.has(3168) && enabled.has(3169));
    gl.uniform1i(u.sprite, enabled.has(34913));
    gl.uniform4f(u.point, s.pointSize ?? 1, ...(s.attenuation ?? [1, 0, 0]));
    gl.uniform2f(u.pointRange, s.minPoint ?? 1, s.maxPoint ?? 1024);
    gl.uniform1i(u.lit, enabled.has(2896));
    if (enabled.has(2896)) {
      const m = s.material, color = enabled.has(2903) && s.color;
      const ambient = s.ambient.slice(0, 3);
      for (const [i, light] of s.lights.entries()) {
        const on = enabled.has(16384 + i);
        gl.uniform3fv(u[`direction[${i}]`], light[4611].slice(0, 3));
        gl.uniform3fv(u[`lightColor[${i}]`], on ? light[4609].slice(0, 3) : [0, 0, 0]);
        gl.uniform3fv(u[`highlight[${i}]`], on ? light[4610].slice(0, 3) : [0, 0, 0]);
        if (on) for (let k = 0; k < 3; ++k) ambient[k] += light[4608][k];
      }
      gl.uniform3fv(u.ambient, ambient.map((v, i) => v * (color || m[4608])[i] + m[5632][i]));
      gl.uniform4fv(u.diffuse, color || m[4609]);
      gl.uniform3fv(u.specular, m[4610].slice(0, 3));
      gl.uniform1f(u.shininess, m[5633][0]);
    }
    if (vao) submit(vao, mode, n, type);
    else if (type) gl.drawElements(mode, n, type, first);
    else gl.drawArrays(mode, first, n);
  }

  const api = {
    glClear(mask) { gl?.clear(mask); },
    glClearColor(...rgba) { s.clear = rgba; gl?.clearColor(...rgba); },
    glEnable(cap) { enable(cap, true); }, glDisable(cap) { enable(cap, false); },
    glEnableClientState(cap) { require(attrs.includes(cap), cap); enabled.add(cap); },
    glDisableClientState(cap) { enabled.delete(cap); },
    glDepthMask(mask) { gl?.depthMask(mask); s.depthMask = !!mask; },
    glDepthFunc(fn) { gl?.depthFunc(fn); s.depth = fn; },
    glDepthRange(...range) { gl?.depthRange(...range); s.range = range; },
    glBlendFunc(src, dst) { gl?.blendFunc(src, dst); s.blend = [src, dst]; },
    glCullFace(face) { gl?.cullFace(face); s.face = face; },
    glFrontFace(face) { gl?.frontFace(face); s.winding = face; },
    glPolygonOffset(factor, units) { gl?.polygonOffset(factor, units); },
    glMatrixMode(mode) { require(matrices[mode], mode); s.mode = mode; },
    glPushMatrix() { stacks[matrices[s.mode]].push(s[matrices[s.mode]]); },
    glPopMatrix() {
      const key = matrices[s.mode];
      require(stacks[key].length, "empty matrix stack");
      s[key] = stacks[key].pop();
    },
    glLoadIdentity() { s[matrices[s.mode]] = identity; },
    glLoadMatrixf(p) { s[matrices[s.mode]] = floats(p, 16); },
    glMultMatrixf(p) { mult(floats(p, 16)); },
    glTranslatef(x, y, z) { mult([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]); },
    glScalef(x, y, z) { mult([x, 0, 0, 0, 0, y, 0, 0, 0, 0, z, 0, 0, 0, 0, 1]); },
    glRotatef(angle, x, y, z) {
      const length = Math.hypot(x, y, z);
      if (!length || !angle) return;
      x /= length; y /= length; z /= length;
      const a = angle * Math.PI / 180, c = Math.cos(a), v = Math.sin(a), t = 1 - c;
      mult([x*x*t+c, y*x*t+z*v, z*x*t-y*v, 0, x*y*t-z*v, y*y*t+c, z*y*t+x*v, 0,
        x*z*t+y*v, y*z*t-x*v, z*z*t+c, 0, 0, 0, 0, 1]);
    },
    glOrtho(l, r, b, t, n, f) {
      mult([2/(r-l), 0, 0, 0, 0, 2/(t-b), 0, 0, 0, 0, -2/(f-n), 0,
        -(r+l)/(r-l), -(t+b)/(t-b), -(f+n)/(f-n), 1]);
    },
    glColor4f(...rgba) { s.color = rgba; },
    glColor4ub(...rgba) { s.color = rgba.map(x => (x & 255) / 255); },
    glLightModelfv(name, p) { require(name === 2899, name); s.ambient = floats(p, 4); },
    glLightfv(light, name, p) {
      const a = floats(p, 4);
      require(name !== 4611 || a[3] === 0, "positional light");
      s.lights[light - 16384][name] = name === 4611 ? multiply(s.model, a) : a;
    },
    glMaterialfv(face, name, p) {
      require(face === 1032 && Object.hasOwn(s.material, name), `material ${face}/${name}`);
      s.material[name] = floats(p, name === 5633 ? 1 : 4);
    },
    // Defining a plane is inert until enabled. Enabling one fails above.
    glClipPlane(id, p) { data(p, 32); },
    glTexGeni(coord, name, mode) { require(name === 9472 && mode === 9218, "texture generation"); },
    glTexEnvi(target, name, value) { require(target === 34913 && name === 34914 && value === 1, "texture mode"); },
    glPointSize(size) { s.pointSize = size; },
    glPointParameterfARB(name, value) {
      if (name === 33062) s.minPoint = value;
      else if (name === 33063) s.maxPoint = value;
      else require(false, `point parameter ${name}`);
    },
    glPointParameterfvARB(name, p) { require(name === 33065, name); s.attenuation = floats(p, 3); },
    glUseProgram(id) { s.program = id; },
    glUniform1i(loc, i) { uniform(loc, [i]); },
    glUniform4fv(loc, n, p) { uniform(loc, floats(p, 4), n); },
    glUniformMatrix3fv(loc, n, t, p) { uniform(loc, floats(p, 9), n, t); },
    glUniformMatrix4fv(loc, n, t, p) { uniform(loc, floats(p, 16), n, t); },
    glVertexAttribPointer(i, size, kind, normalized, stride, offset) {
      s.inputs[i].pointer = [s.vbo, size, kind, stride, offset, normalized];
    },
    glEnableVertexAttribArray(i) { s.inputs[i].enabled = 1; },
    glDisableVertexAttribArray(i) { s.inputs[i].enabled = 0; gl?.disableVertexAttribArray(i); },
    glVertexAttrib4f(i, ...value) { s.inputs[i].value = value; },
    glVertexAttrib4fv(i, p) { s.inputs[i].value = floats(p, 4); },
    glActiveTexture(unit) {
      s.unit = unit - 33984;
      require(s.units[s.unit], `texture unit ${s.unit}`);
    },
    glBindTexture(target, id) {
      require(target === TEX || (s.units && target === CUBE), target);
      if (s.units) s.units[s.unit][+(target === CUBE)] = id;
      else s.tex = id;
    },
    glGenTextures(n, p) {
      const a = data(p, n * 4), ids = new Uint32Array(a.buffer, a.byteOffset, n);
      let id = Math.max(0, ...Object.keys(s.textures));
      for (let i = 0; i < n; i++) {
        ids[i] = ++id;
        s.textures[id] = [0, 0, 0, 10497, 10497, 9986, 9729];
      }
    },
    glTexParameteri(target, name, value) {
      const index = [10242, 10243, 10241, 10240].indexOf(name);
      require(target === TEX && index >= 0, `texture parameter ${name}`);
      s.textures[s.tex][index + 3] = value;
      invalidate(s.tex);
    },
    glTexImage2D(target, level, internal, w, h, border, format, type, p) {
      require(target === TEX && !level && !border && internal === 6408 && format === 6408 && type === 5121,
        `texture upload ${internal}/${format}/${type}`);
      // The caller can immediately free the pixels. Put the driver's copy
      // on the scene heap, where it also survives an offline save.
      const tex = s.textures[s.tex];
      heap.free(tex[0]);
      const size = w * h * 4, base = heap.malloc(size);
      data(base, size).set(data(p, size));
      tex.splice(0, 3, base, w, h);
      invalidate(s.tex);
    },
    glDeleteTextures(n, p) {
      const a = data(p, n * 4);
      for (const id of new Uint32Array(a.buffer, a.byteOffset, n)) {
        if (s.tex === id) s.tex = 0;
        if (!s.textures[id]) continue;
        heap.free(s.textures[id][0]);
        invalidate(id);
        delete s.textures[id];
      }
    },
    glBindBufferARB(target, id) {
      require(target === VBO || target === EBO, target);
      if (target === VBO) s.vbo = id;
      else s.ebo = id;
    },
    glBufferSubDataARB(target, offset, size, p) {
      const id = target === VBO ? s.vbo : s.ebo;
      if (library) changed.add(id);
      const [base, limit] = s.buffers[id];
      require(offset + size <= limit, "buffer update");
      const src = data(p, size);
      data(base + offset, size).set(src);
      if (buffers.has(id)) {
        buffer(target, id);
        gl?.bufferSubData(target, offset, src);
      }
    },
    glVertexPointer(...args) { pointer(0, ...args); },
    glNormalPointer(...args) { pointer(1, 3, ...args); },
    glTexCoordPointer(...args) { pointer(2, ...args); },
    glColorPointer(...args) { pointer(3, ...args); },
    glDrawElements(mode, n, type, offset) { draw(mode, offset, n, type); },
    glDrawArrays(mode, first, n) { draw(mode, first, n, 0); },
  };
  api.glBindBuffer = api.glBindBufferARB;
  api.glBufferSubData = api.glBufferSubDataARB;
  return {
    api, prepare,
    present() {
      require(count > 0 && Object.values(stacks).every(stack => !stack.length), "unbalanced frame");
      submitted = count;
      count = 0;
      if (gl && gl.getError()) throw Error("WebGL rejected a draw");
    },
    get commands() { return new Uint8Array(commands.buffer, 0, submitted * 4); },
    snapshot() { return structuredClone({ ...s, enabled: [...enabled] }); },
    readback(out) {
      const { drawingBufferWidth: w, drawingBufferHeight: h } = gl;
      const rgba = new Uint8Array(w * h * 4);
      gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, rgba);
      for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
        const i = ((h - 1 - y) * w + x) * 4, j = (y * w + x) * 4;
        out[j] = rgba[i + 2]; out[j + 1] = rgba[i + 1]; out[j + 2] = rgba[i]; out[j + 3] = 255;
      }
    },
  };
}
