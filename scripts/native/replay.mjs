// Compile one interval into a seekable list of WebGL operations. Bindings
// are resolved in order: the same desktop name can acquire new contents.
export function replay(gl, frame, blobs, linkProgram, batches = new Map()) {
  gl.getExtension('EXT_color_buffer_float');
  const snorm = gl.getExtension('EXT_render_snorm');
  const ops = [], draws = [], cleanup = [];
  const textures = new Map(), samplers = new Map(), buffers = new Map(), programs = new Map();
  const attachments = new Map(), targets = new Map([[0, { id: 0, fbo: null }]]);
  const flags = [gl.DEPTH_TEST, gl.CULL_FACE, gl.BLEND, gl.SCISSOR_TEST, gl.POLYGON_OFFSET_FILL];
  const tex = gl.TEXTURE_2D, fb = gl.FRAMEBUFFER, color = gl.COLOR_ATTACHMENT0;
  let current;

  function own(kind, value = gl[`create${kind}`]()) {
    cleanup.push(() => gl[`delete${kind}`](value));
    return value;
  }
  function dispose() {
    gl.useProgram(null);
    gl.bindVertexArray(null);
    gl.bindFramebuffer(fb, null);
    for (const remove of cleanup) remove();
  }
  function check(where) {
    const error = gl.getError();
    if (error || gl.isContextLost()) throw Error(`WebGL error 0x${error.toString(16)} ${where}`);
  }
  // Large transforms can push both ends of a triangle far outside the
  // frustum. Only consider feedback for those draws, not every mesh.
  const oversized = values => Object.values(values).some(v => v.length === 16 && v.some(x => Math.abs(x) >= 32768));
  const large = new Set(frame.commands.filter(c => c[0] === 'draw' && c[1] && c[2] === gl.TRIANGLES &&
    c[4] === 1 && oversized(c[7])));
  function shader(stages, inputs, feedback) {
    const handle = own('Program', linkProgram(gl, stages, inputs, feedback));
    const uniforms = [];
    for (let i = 0; i < gl.getProgramParameter(handle, gl.ACTIVE_UNIFORMS); i++) {
      const { name, type } = gl.getActiveUniform(handle, i);
      const loc = gl.getUniformLocation(handle, name);
      if (loc !== null) uniforms.push({ name, type, loc });
    }
    // Desktop binding points need not fit the browser's limits. Give each
    // linked block a dense slot and match it to the capture by name.
    const blocks = new Map();
    for (let i = 0; i < gl.getProgramParameter(handle, gl.ACTIVE_UNIFORM_BLOCKS); i++) {
      blocks.set(gl.getActiveUniformBlockName(handle, i), i);
      gl.uniformBlockBinding(handle, i, i);
    }
    return { handle, uniforms, blocks };
  }
  function program(id, sources, inputs) {
    const stages = sources?.map(([type, index]) => {
      const source = new TextDecoder().decode(blobs[index])
        .replace(/^\s*#version (?:150|330|450)(?: core)?\s*$/m, '')
        // Select the generated std140 path without explicit uniform
        // locations. WebGL assigns them and the block bindings at link.
        .replace(/^#define UNITY_SUPPORTS_UNIFORM_LOCATION 1$/m, '#define UNITY_SUPPORTS_UNIFORM_LOCATION 0')
        .replace(/^\s*#extension GL_ARB_(?:explicit_attrib_location|shader_bit_encoding)\s*:.*$/gm, '');
      return [type, `precision highp sampler3D;\nprecision highp sampler2DShadow;\n${source}`];
    });
    // WebGL has no geometry stage. For a straight-line triangle ->
    // triangle strip with one position input, give each invocation all
    // three corners and return at the corresponding EmitVertex. Both
    // shaders still run on live uniforms, including the camera.
    const geometry = stages?.find(([type]) => type === 0x8dd9);
    if (geometry) {
      const vertex = stages.find(([type]) => type === gl.VERTEX_SHADER);
      const fragment = stages.find(([type]) => type === gl.FRAGMENT_SHADER);
      const [input] = Object.keys(inputs);
      const varying = vertex[1].match(/layout\s*\(location\s*=\s*0\)\s*out\s+vec4\s+(\w+);/)?.[1];
      const gs = geometry[1];
      if (Object.keys(inputs).length !== 1 || !varying || !gs.includes('layout(triangles) in;') ||
          /\bgl_(?:VertexID|InstanceID|PrimitiveIDIn)\b/.test(vertex[1] + gs) ||
          !gs.includes('layout(triangle_strip) out;') || !gs.includes('layout(max_vertices = 3) out;') ||
          /\b(?:if|for|while|EndPrimitive)\s*\(/.test(gs) || gs.match(/EmitVertex\(\);/g)?.length !== 3)
        throw Error('Unsupported geometry shader topology');
      const vs = vertex[1].replace(/\bin\s+vec4\s+\w+;/, '')
        .replace(/layout\s*\(location\s*=\s*0\)\s*out\s+vec4\s+\w+;/, '')
        .replace(/\bgl_Position\b/g, 'gcPosition').replace(/\bu_xlat/g, 'gcTmp')
        .replace('void main()', `void gcVertex(vec4 ${input}, out vec4 gcPosition, out vec4 ${varying})`);
      const corners = ['gcA', 'gcB', 'gcC'];
      const location = /layout\s*\(location\s*=\s*\d+\)\s*/g;
      let index = 0;
      vertex[1] = `${vs}\nin vec4 ${corners.join(', ')};\nin float gcCorner;\nvec4 gcClip[3];\n` + gs
        .replace(/^layout\((?:triangles|triangle_strip|max_vertices = 3)\) (?:in|out);$/gm, '')
        .replace(location, '').replace(/\bin\s+vec4\s+(\w+)\s*\[3\];/, 'vec4 $1[3];')
        .replace(/gl_in\[(\d)\]\.gl_Position/g, 'gcClip[$1]')
        .replace(/void main\(\)\s*\{/, 'void main(){\n' + corners.map((v,i) =>
          `gcVertex(${v}, gcClip[${i}], ${varying}[${i}]);`).join('\n'))
        .replace(/EmitVertex\(\);/g, () => `if (int(gcCorner) == ${index++}) return;`);
      fragment[1] = fragment[1].replace(location, '');
      stages.splice(stages.indexOf(geometry), 1);
      inputs = {gcA:0, gcB:1, gcC:2, gcCorner:3};
    }
    let layout;
    if (id && [...large].some(c => c[1] === id)) {
      const vertex = stages.find(([type]) => type === gl.VERTEX_SHADER)[1];
      const outputs = [...vertex.matchAll(/^\s*out\s+vec([234])\s+(\w+)\s*;/gm)];
      if (outputs.length === (vertex.match(/\bout\b/g) || []).length && outputs.length < 15) {
        layout = [[4, 'gl_Position'], ...outputs.map(([, n, name]) => [+n, name])];
      }
    }
    const p = shader(stages, inputs, layout?.map(([, name]) => name));
    // ANGLE can retain inputs optimized out of the desktop program.
    // Constant attributes are global, so also reset float inputs after
    // an integer draw (including when seeking backwards in the inspector).
    const defaults = [];
    if (inputs) for (let i = 0; i < gl.getProgramParameter(p.handle, gl.ACTIVE_ATTRIBUTES); i++) {
      const { name, type } = gl.getActiveAttrib(p.handle, i);
      if (name.startsWith('gl_') || Object.hasOwn(inputs, name)) continue;
      const uint = type === gl.UNSIGNED_INT || (type >= gl.UNSIGNED_INT_VEC2 && type <= gl.UNSIGNED_INT_VEC4);
      defaults.push([gl.getAttribLocation(p.handle, name), uint]);
    }
    programs.set(id, { ...p, stages, layout, defaults, geometry });
  }
  function texture(unit, id, target, params, levels) {
    if (levels.length) {
      const image = own('Texture');
      textures.set(id, image);
      gl.bindTexture(target, image);
      gl.texParameteri(target, gl.TEXTURE_MAX_LEVEL, levels.length - 1);
      levels.forEach(([w, h, d, storage, index], mip) => {
        const hdr = storage === 1;
        const pixels = hdr ? new Uint16Array(blobs[index].buffer) : blobs[index];
        const format = hdr ? gl.RGBA16F : storage === 2 ? gl.SRGB8_ALPHA8 : gl.RGBA8;
        const type = hdr ? gl.HALF_FLOAT : gl.UNSIGNED_BYTE;
        if (target === gl.TEXTURE_3D) gl.texImage3D(target, mip, format, w, h, d, 0, gl.RGBA, type, pixels);
        else if (target === gl.TEXTURE_CUBE_MAP) {
          for (let i = 0; i < 6; i++) gl.texImage2D(gl.TEXTURE_CUBE_MAP_POSITIVE_X + i, mip, format,
            w, h, 0, gl.RGBA, type, pixels, i * w * h * 4);
        } else gl.texImage2D(target, mip, format, w, h, 0, gl.RGBA, type, pixels);
      });
    }
    const image = textures.get(id), key = params.join();
    if (!image) throw Error(`Missing input texture ${id}`);
    if (!samplers.has(key)) {
      const sampler = own('Sampler');
      [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER, gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T,
        gl.TEXTURE_WRAP_R, gl.TEXTURE_COMPARE_MODE, gl.TEXTURE_COMPARE_FUNC]
        .forEach((p, i) => gl.samplerParameteri(sampler, p, params[i]));
      samplers.set(key, sampler);
    }
    ops.push(() => {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(target, image);
      gl.bindSampler(unit, samplers.get(key));
    });
  }
  function surface(format, w, h) {
    const image = own('Texture');
    gl.bindTexture(tex, image);
    // Keep negative components in signed normal buffers, even where
    // signed normalized textures are sampleable but not renderable.
    if (format === gl.RGBA8_SNORM && !snorm) format = gl.RGBA16F;
    gl.texStorage2D(tex, 1, format, w, h);
    gl.texParameteri(tex, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(tex, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    return image;
  }
  function target(id, ...parts) {
    const layout = parts.join();
    if (id && targets.get(id)?.layout !== layout) {
      const fbo = own('Framebuffer');
      gl.bindFramebuffer(fb, fbo);
      const pass = { id, layout, fbo, depth: !parts.some(p => p[0] === color) };
      for (const [point, kind, name, w, h, format, samples] of parts) {
        const key = [kind, name, w, h, format, samples].join();
        let image = attachments.get(key);
        if (kind === gl.TEXTURE) {
          if (!image) image = surface(format, w, h);
          textures.set(name, image);
          gl.framebufferTexture2D(fb, point, tex, image, 0);
        } else {
          if (!image) {
            image = own('Renderbuffer');
            gl.bindRenderbuffer(gl.RENDERBUFFER, image);
            gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, format, w, h);
          }
          gl.framebufferRenderbuffer(fb, point, gl.RENDERBUFFER, image);
        }
        attachments.set(key, image);
        if (point === (pass.depth ? gl.DEPTH_ATTACHMENT : color)) {
          Object.assign(pass, { w, h, format, image: kind === gl.TEXTURE ? image : null });
        }
      }
      if (pass.depth) {
        gl.drawBuffers([gl.NONE]);
        gl.readBuffer(gl.NONE);
      }
      if (gl.checkFramebufferStatus(fb) !== gl.FRAMEBUFFER_COMPLETE) throw Error(`Incomplete target ${id}`);
      targets.set(id, pass);
    }
    const pass = targets.get(id);
    if (pass === current) return;
    current = pass;
    ops.push(() => gl.bindFramebuffer(fb, pass.fbo));
  }
  function state(view, clip, mask, range, depth, write, cull, front, blend, equation, [factor], [units], ...enabled) {
    gl.viewport(...view);
    gl.scissor(...clip);
    gl.colorMask(...mask);
    gl.depthRange(...range);
    gl.depthFunc(depth);
    gl.depthMask(write);
    gl.cullFace(cull);
    gl.frontFace(front);
    gl.blendFuncSeparate(...blend);
    gl.blendEquationSeparate(...equation);
    gl.polygonOffset(factor, units);
    flags.forEach((flag, i) => enabled[i] ? gl.enable(flag) : gl.disable(flag));
  }
  function buffer(target, index) {
    const key = `${target}:${index}`;
    if (!buffers.has(key)) {
      const b = own('Buffer');
      gl.bindBuffer(target, b);
      gl.bufferData(target, blobs[index], gl.STATIC_DRAW);
      buffers.set(key, b);
    } else gl.bindBuffer(target, buffers.get(key));
    return buffers.get(key);
  }
  // SwiftShader loses depth precision when clipping very long triangles
  // across the eye. Clip the original vertex shader's outputs in double
  // precision before perspective division, including all smooth varyings.
  function clip(p, indices, count, scratch) {
    const ids = indices === null ? null : new Uint32Array(blobs[indices].buffer);
    const vertices = ids ? ids.reduce((n, v) => Math.max(n, v + 1), 0) : count;
    const stride = p.layout.reduce((n, [width]) => n + width, 0);
    const data = new Float32Array(stride * vertices);
    const tf = scratch.tf ??= own('Buffer');
    gl.bindBufferBase(gl.TRANSFORM_FEEDBACK_BUFFER, 0, tf);
    gl.bufferData(gl.TRANSFORM_FEEDBACK_BUFFER, data.byteLength, gl.STREAM_READ);
    gl.enable(gl.RASTERIZER_DISCARD);
    gl.beginTransformFeedback(gl.POINTS);
    gl.drawArrays(gl.POINTS, 0, vertices);
    gl.endTransformFeedback();
    gl.disable(gl.RASTERIZER_DISCARD);
    gl.getBufferSubData(gl.TRANSFORM_FEEDBACK_BUFFER, 0, data);
    gl.bindBufferBase(gl.TRANSFORM_FEEDBACK_BUFFER, 0, null);
    if (!data.some((v, i) => i % stride === 3 && v < 0)) return null;
    const output = [];
    for (let i = 0; i + 2 < count; i += 3) {
      let polygon = [i, i + 1, i + 2].map(j => {
        const offset = (ids ? ids[j] : j) * stride;
        return Array.from(data.subarray(offset, offset + stride));
      });
      for (const sign of [1, -1]) {
        const next = [];
        let a = polygon.at(-1);
        for (const b of polygon) {
          const da = a[3] + sign * a[2], db = b[3] + sign * b[2];
          if ((da < 0) !== (db < 0)) next.push(a.map((v, k) => v + (b[k] - v) * (da / (da - db))));
          if (db >= 0) next.push(b);
          a = b;
        }
        polygon = next;
      }
      for (let j = 2; j < polygon.length; j++) output.push(...polygon[0], ...polygon[j - 1], ...polygon[j]);
    }
    if (!p.relay) {
      const declarations = p.layout.map(([width, name], i) => `layout(location=${i}) in vec${width} v${i};` +
        (i ? `out vec${width} ${name};` : '')).join('\n');
      const assignments = p.layout.map(([, name], i) => `${name}=v${i};`).join('\n');
      p.relay = shader([[gl.VERTEX_SHADER, `${declarations}\nvoid main(){${assignments}}`],
        p.stages.find(([type]) => type === gl.FRAGMENT_SHADER)]);
    }
    const vao = scratch.vao ??= own('VertexArray');
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, scratch.buffer ??= own('Buffer'));
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(output), gl.STREAM_DRAW);
    let offset = 0;
    p.layout.forEach(([width], i) => {
      gl.enableVertexAttribArray(i);
      gl.vertexAttribPointer(i, width, gl.FLOAT, false, stride * 4, offset);
      offset += width * 4;
    });
    return { vao, count: output.length / stride };
  }
  function draw(command) {
    let [, id, mode, count, instances, indices, attributes, captured, blocks = []] = command;
    const batch = batches.get(command), needsClip = large.has(command);
    if (!id && !programs.has(0)) program(0);
    const p = programs.get(id);
    const vao = own('VertexArray'), constants = [];
    gl.bindVertexArray(vao);
    if (p.geometry) {
      const [[, size, type, , divisor, index]] = attributes;
      if (mode !== gl.TRIANGLES || instances !== 1 || count % 3 || attributes.length !== 1 || type !== gl.FLOAT || divisor)
        throw Error('Expected triangle positions for geometry shader');
      const ids = indices === null ? null : new Uint32Array(blobs[indices].buffer);
      const positions = new Float32Array(blobs[index].buffer);
      // One instance per face. WebGL requires a non-instanced attribute,
      // so use the three vertex numbers to select which corner to emit.
      const expanded = new Float32Array(count * size);
      for (let i = 0; i < count; ++i) {
        const start = (ids ? ids[i] : i)*size;
        expanded.set(positions.subarray(start, start+size), i*size);
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, own('Buffer'));
      gl.bufferData(gl.ARRAY_BUFFER, expanded, gl.STATIC_DRAW);
      for (let j = 0; j < 3; ++j) {
        gl.enableVertexAttribArray(j);
        gl.vertexAttribPointer(j, size, gl.FLOAT, false, 12*size, 4*j*size);
        gl.vertexAttribDivisor(j, 1);
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, own('Buffer'));
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0,1,2]), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(3);
      gl.vertexAttribPointer(3, 1, gl.FLOAT, false, 0, 0);
      instances = count / 3;
      count = 3;
      indices = null;
      attributes = [];
    }
    for (const [i, size, type, normalized, divisor, index, integral] of attributes) {
      if (Array.isArray(size)) constants.push([i, size]);
      else {
        buffer(gl.ARRAY_BUFFER, index);
        gl.enableVertexAttribArray(i);
        if (integral) gl.vertexAttribIPointer(i, size, type, 0, 0);
        else gl.vertexAttribPointer(i, size, type, normalized, 0, 0);
        gl.vertexAttribDivisor(i, divisor);
      }
    }
    if (indices !== null) buffer(gl.ELEMENT_ARRAY_BUFFER, indices);
    const ubos = new Map(blocks.map(([name, index]) => [name, buffer(gl.UNIFORM_BUFFER, index)]));
    function bind({ handle, uniforms, blocks }, values) {
      gl.useProgram(handle);
      for (const [name, slot] of blocks) {
        if (!ubos.has(name)) throw Error(`Missing uniform block ${name}`);
        gl.bindBufferBase(gl.UNIFORM_BUFFER, slot, ubos.get(name));
      }
      for (const { name, loc, type } of uniforms) {
        const v = values[name];
        // ANGLE can retain uniforms that Mesa optimized away, e.g. a
        // detail transform feeding only unused components of a varying.
        if (!v) continue;
        switch (type) {
          case gl.FLOAT: gl.uniform1fv(loc, v); break;
          case gl.FLOAT_VEC2: gl.uniform2fv(loc, v); break;
          case gl.FLOAT_VEC3: gl.uniform3fv(loc, v); break;
          case gl.FLOAT_VEC4: gl.uniform4fv(loc, v); break;
          case gl.FLOAT_MAT3: gl.uniformMatrix3fv(loc, false, v); break;
          case gl.FLOAT_MAT4: gl.uniformMatrix4fv(loc, false, v); break;
          case gl.UNSIGNED_INT: gl.uniform1uiv(loc, v); break;
          default: gl.uniform1iv(loc, v);
        }
      }
    }
    const scratch = {};
    let clipped;
    function submit(values) {
      bind(p, values);
      gl.bindVertexArray(vao);
      for (const [i, uint] of p.defaults) {
        if (uint) gl.vertexAttribI4ui(i, 0, 0, 0, 1);
        else gl.vertexAttrib4f(i, 0, 0, 0, 1);
      }
      for (const [i, v] of constants) gl.vertexAttrib4fv(i, v);
      if (needsClip && p.layout && (batch || clipped === undefined)) {
        clipped = (!batch || oversized(values)) && clip(p, indices, count, scratch);
      }
      if (clipped) {
        bind(p.relay, values);
        gl.bindVertexArray(clipped.vao);
        gl.drawArrays(mode, 0, clipped.count);
      } else if (indices === null) gl.drawArraysInstanced(mode, 0, count, instances);
      else gl.drawElementsInstanced(mode, count, gl.UNSIGNED_INT, 0, instances);
    }
    // A captured draw is also a template: live culling may produce zero,
    // one or many submissions without rebuilding any driver resources.
    ops.push(batch ? () => batch(submit) : () => submit(captured));
    draws.push({ end: ops.length, target: current, program: id, command, vao });
  }
  function clear(bits, rgba, [depth], stencil) {
    gl.clearColor(...rgba);
    gl.clearDepth(depth);
    gl.clearStencil(stencil);
    gl.clear(bits);
  }
  function blit(id, ...args) {
    const source = targets.get(id);
    if (!source) throw Error(`Missing blit source ${id}`);
    ops.push(() => {
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, source.fbo);
      gl.blitFramebuffer(...args);
    });
  }

  // Inspection only: resolve a multisampled intermediate or make the
  // nonlinear depth range visible. Never feed this back into the game.
  let preview;
  function present(pass) {
    if (!pass.id) return;
    flags.forEach(cap => gl.disable(cap));
    gl.colorMask(true, true, true, true);
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, pass.fbo);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, null);
    const { width, height } = frame;
    const { w, h, format, depth } = pass;
    if (!depth && format === gl.RGBA8) {
      gl.blitFramebuffer(0, 0, w, h, 0, 0, width, height, gl.COLOR_BUFFER_BIT, gl.NEAREST);
      return;
    }
    gl.activeTexture(gl.TEXTURE0);
    if (!pass.image) {
      if (depth) throw Error('Cannot preview a depth renderbuffer');
      pass.image = surface(format, w, h);
      pass.resolve = own('Framebuffer');
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, pass.resolve);
      gl.framebufferTexture2D(gl.DRAW_FRAMEBUFFER, color, tex, pass.image, 0);
    }
    if (pass.resolve) {
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, pass.resolve);
      gl.blitFramebuffer(0, 0, w, h, 0, 0, w, h, gl.COLOR_BUFFER_BIT, gl.NEAREST);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, null);
    }
    preview ??= own('Program', linkProgram(gl, [[gl.VERTEX_SHADER, `out vec2 uv;
      void main(){ uv = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2); gl_Position = vec4(uv*2.-1.,0.,1.); }`],
    [gl.FRAGMENT_SHADER, `in vec2 uv; uniform highp sampler2D image; uniform bool depth, srgb; out vec4 result;
      void main(){
        vec4 c = texture(image, uv);
        if (srgb) c.rgb = mix(1.055 * pow(c.rgb, vec3(1./2.4)) - .055, 12.92 * c.rgb,
                              lessThanEqual(c.rgb, vec3(.0031308)));
        result = depth ? vec4(vec3(pow(1.-c.r,0.25)),1.) : c;
      }`]]));
    gl.bindVertexArray(null);
    gl.useProgram(preview);
    gl.bindSampler(0, null);
    gl.bindTexture(tex, pass.image);
    gl.uniform1i(gl.getUniformLocation(preview, 'depth'), depth);
    gl.uniform1i(gl.getUniformLocation(preview, 'srgb'), format === gl.SRGB8_ALPHA8);
    gl.viewport(0, 0, width, height);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    // An ANGLE-only sampler defaults to unit zero. Leaving the preview
    // attached would create a feedback loop when we redraw that target.
    gl.bindTexture(tex, null);
  }
  function render(n = draws.length) {
    const { end, target, program } = draws[n - 1];
    const final = n === draws.length;
    gl.bindFramebuffer(fb, null);
    gl.disable(gl.SCISSOR_TEST);
    gl.colorMask(true, true, true, true);
    gl.clearColor(0, 0, 0, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    for (let i = 0; i < (final ? ops.length : end); i++) ops[i]();
    const output = final ? targets.get(frame.target) : target;
    present(output);
    gl.bindFramebuffer(fb, null);
    check(`rendering through draw ${n}`);
    return { program, target: output.id, width: output.w || frame.width, height: output.h || frame.height };
  }
  try {
    for (const command of frame.commands) {
      const [op, ...args] = command;
      switch (op) {
        case 'link': program(...args); break;
        case 'texture': texture(...args); break;
        case 'target': target(...args); break;
        case 'draw': draw(command); break;
        case 'clear': ops.push(() => clear(...args)); break;
        case 'state': ops.push(() => state(...args)); break;
        case 'blit': blit(...args); break;
        default: throw Error(`Unknown operation ${op}`);
      }
    }
    check('preparing resources');
    const passes = [];
    draws.forEach(({ target }, i) => {
      if (draws[i + 1]?.target === target) return;
      const kind = target.depth ? 'Depth' : target.format === gl.RGBA16F ? 'HDR' : 'Color';
      passes.push({ label: i + 1 === draws.length ? 'Final draw' : `${kind} ${target.id}`, draw: i + 1 });
    });
    const scalar = new Float32Array(1);
    function uniformFloat(index, offset, value) {
      buffer(gl.UNIFORM_BUFFER, index);
      if (typeof value === 'number') {
        scalar[0] = value;
        value = scalar;
      }
      gl.bufferSubData(gl.UNIFORM_BUFFER, offset, value);
    }
    return { render, dispose, passes, draws, programs, textures, uniformFloat };
  } catch (e) {
    dispose();
    throw e;
  }
}
