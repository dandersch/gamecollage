// Same imports for the build-time comparison and the browser. No filesystem,
// emulator, game-specific calls or input recording are available at playback.
export function restore(module, image, state) {
  const { width, height } = state;
  const keys = Object.values(state.keys);
  let { ticks, held, pixels, cut } = state, want = 0;
  const hex = n => `0x${(n >>> 0).toString(16)}`;
  const host = {
    unsupported(pc) { throw Error(`Unsupported instruction at ${hex(pc)}`); },
    missing(p) { throw Error(`Missing memory page at ${hex(p & ~4095)}`); },
    high(a, b) { return (BigInt.asUintN(64, a) * BigInt.asUintN(64, b)) >> 64n; },
  };

  // Project a native pointer only at dereference time. A pointer stored in
  // an SDL surface, a heap object or a return value stays a guest address.
  // Mark host accesses too: guest code may never read a palette directly.
  function touch(p, size) {
    if (!size) return 0;
    if (project) p = project(BigInt(p));
    if (size < 0 || p + size > bytes.length) throw Error("Invalid guest memory access");
    for (let i = p >>> 12; i <= (p + size - 1) >>> 12; i++) {
      if (!bytes[i]) host.missing(i << 12);
      bytes[i] = 2;
    }
    return p;
  }
  function read(p) {
    return words[touch(p, 4) >>> 2];
  }
  function pointer(p) {
    return Number(view.getBigUint64(touch(p, 8), true));
  }
  function copy(to, from, length) {
    const src = touch(from, length);
    bytes.copyWithin(touch(to, length), src, src + length);
    return to;
  }
  function string(p) {
    const start = touch(p, 1);
    return new TextDecoder().decode(bytes.subarray(start, start + lib.strlen(p)));
  }

  // SDL2 LP64 surface layout. The original renderer writes indexed pixels.
  // Reproduce SDL's INDEX8 -> RGB888 conversion, including subrect pitches.
  const palette = new Uint32Array(256);
  function blit(src, rect, dst, dest) {
    const format = pointer(src + 8), out = pointer(dst + 8);
    if (read(format) !== 0x13000801 || read(out) !== 0x16161804) throw Error("Unsupported blit");
    const colors = touch(pointer(pointer(format + 8) + 8), 1024);
    for (let i = 0; i < 256; i++) {
      const c = words[(colors >>> 2) + i];
      palette[i] = ((c & 255) << 16) | (c & 0xff00) | ((c >>> 16) & 255);
    }
    const w = read(rect + 8), h = read(rect + 12);
    const stride = read(src + 24), pitch = read(dst + 24);
    let from = touch(pointer(src + 32) + read(rect + 4) * stride + read(rect), (h - 1) * stride + w);
    let to = touch(pointer(dst + 32) + read(dest + 4) * pitch + read(dest) * 4, (h - 1) * pitch + w * 4);
    for (let y = 0; y < h; y++, from += stride, to += pitch) {
      for (let x = 0; x < w; x++) words[(to >>> 2) + x] = palette[bytes[from + x]];
    }
    return 0;
  }

  // New objects need not reuse Linux allocator addresses. Allocate in the
  // gap between the coverage map and the first captured mapping.
  const heapBase = 0x100000;
  let heap = state.heap ?? heapBase, limit = state.regions?.[0]?.[2] ?? Infinity;
  const lib = {
    memcpy: copy, memmove: copy,
    calloc(count, size) {
      const p = heap;
      heap += Math.ceil(count * size / 16) * 16;
      if (heap > limit) throw Error("Scene heap exhausted");
      bytes.fill(1, p >>> 12, (heap + 4095) >>> 12);
      return p;
    },
    memset(p, value, length) {
      const start = touch(p, length);
      bytes.fill(value, start, start + length);
      return p;
    },
    strcmp(a, b) {
      for (;; a++, b++) {
        const x = bytes[touch(a, 1)], y = bytes[touch(b, 1)];
        if (!x || x !== y) return x - y;
      }
    },
    strncasecmp(a, b, n) {
      const lower = c => c >= 65 && c <= 90 ? c + 32 : c;
      for (let i = 0; i < n; i++) {
        const x = bytes[touch(a + i, 1)], y = bytes[touch(b + i, 1)];
        if (!x || lower(x) !== lower(y)) return lower(x) - lower(y);
      }
      return 0;
    },
    strlen(p) {
      const start = touch(p, 1), end = bytes.indexOf(0, start);
      if (end === -1) throw Error("Unterminated string");
      touch(p, end - start + 1);
      return end - start;
    },
    strtol(p, end, base) {
      if (end || base !== 10) throw Error("Expected a decimal integer");
      return Number.parseInt(string(p), 10) || 0;
    },
    __ctype_b_loc() { return state.classes; },
    __ctype_toupper_loc() { return state.upper; },
    __snprintf_chk(p, max, flag, size, format, a, b) {
      const fmt = string(format);
      if ((max >>> 0) > (size >>> 0)) throw Error("Invalid printf size");
      let text;
      if (fmt === "%d") text = String(a | 0);
      else if (fmt === "%-11s- %s") text = `${string(a).padEnd(11)}- ${string(b)}`;
      else throw Error(`Unsupported format: ${fmt}`);
      const n = Math.min(max - 1, text.length);
      p = touch(p, n + 1);
      for (let i = 0; i < n; i++) bytes[p + i] = text.charCodeAt(i);
      if (max) bytes[p + n] = 0;
      return text.length;
    },
    SDL_GetTicks() { return ++ticks; },
    SDL_Delay(n) { ticks += n; },
    SDL_GetScancodeName(code) {
      const key = keys.find(([c]) => code === c);
      if (!key) throw Error(`Unknown scancode: ${code}`);
      return key[2];
    },
    SDL_PollEvent(p) {
      const diff = held ^ want;
      if (!diff || !p) return Number(!!diff);
      const bit = diff & -diff;
      const [code, sym] = keys[31 - Math.clz32(bit)];
      const down = !!(want & bit);
      held ^= bit;
      p = touch(p, 56);
      bytes.fill(0, p, p + 56);
      words.set([down ? 0x300 : 0x301, ticks, 0, +down, code, sym], p >>> 2);
      return 1;
    },
    SDL_SetPaletteColors(p, colors, first, count) {
      copy(pointer(p + 8) + first * 4, colors, count * 4);
      return 0;
    },
    SDL_LowerBlit: blit,
    SDL_UpdateTexture(texture, rect, src, pitch) {
      if (rect || pitch !== width * 4) throw Error("Expected a full-frame texture");
      pixels = src;
      return 0;
    },
    // There is no SDL queue, window, text input or GPU target. Presenting
    // the full texture is the yield point compiled into the Wasm module.
    SDL_PumpEvents() {}, SDL_GetModState() { return 0; }, SDL_IsTextInputActive() { return 0; },
    SDL_LockSurface() { return 0; }, SDL_UnlockSurface() {},
    SDL_RenderClear() { return 0; }, SDL_RenderCopy() { return 0; }, SDL_SetRenderTarget() { return 0; },
  };
  const calls = {};
  for (const { module: ns, name } of WebAssembly.Module.imports(module)) {
    if (ns !== "lib") continue;
    if (!Object.hasOwn(lib, name)) {
      calls[name] = () => { throw Error(`Unsupported library call: ${name}`); };
    } else {
      // Wasm exposes i64 as BigInt. All recorded user addresses fit in
      // 53 bits and the implemented scalar library arguments fit in 32.
      calls[name] = state.arch === "amd64" ? (...args) => BigInt(lib[name](...args.map(Number)) ?? 0) : lib[name];
    }
  }
  const { memory, pc, frame, project, ...regs } = new WebAssembly.Instance(module, { host, lib: calls }).exports;
  if (state.registers) {
    pc.value = state.pc;
    for (const [name, reg] of Object.entries(regs)) reg.value = BigInt(state.registers[name]);
  }
  const bytes = new Uint8Array(memory.buffer), words = new Uint32Array(memory.buffer), view = new DataView(memory.buffer);
  const header = new DataView(image.buffer, image.byteOffset, image.byteLength);
  const ranges = [];
  for (let pos = 0; pos < image.length;) {
    const start = header.getUint32(pos, true), size = header.getUint32(pos + 4, true);
    pos += 8;
    if (start < heapBase || (start | size) & 4095 || pos + size > image.length) {
      throw Error("Bad guest memory range");
    }
    // A previous cut's heap can grow. Don't count it as a fixed mapping
    // that would block the next allocation or duplicate it on every cut.
    if (start !== heapBase || heap === heapBase) {
      limit = Math.min(limit, start);
      ranges.push([start, size]);
    }
    bytes.set(image.subarray(pos, pos + size), start);
    bytes.fill(1, start >>> 12, (start + size) >>> 12);
    pos += size;
  }
  function address([p, , indirect, skip]) {
    return (indirect ? pointer(p) : p) + skip;
  }
  function sample([name, offset, scale = 1]) {
    const range = state.watch[name];
    if (offset < 0 || offset + 4 > range[1] || offset % 4 || !scale) throw Error(`Bad metric: ${name}`);
    return (read(address(range) + offset) | 0) / scale;
  }
  return {
    get watch() {
      return Object.values(state.watch).map(range => {
        const size = range[1], p = touch(address(range), size);
        return bytes.subarray(p, p + size);
      });
    },
    coverage: bytes.subarray(0, heapBase),
    get tick() { return cut; },
    get ticks() { return ticks; },
    get ended() { return !!state.playing && !sample(state.playing); },
    get metric() { return sample(state.metric); },
    get pixels() {
      if (!pixels) throw Error("No frame submitted");
      const size = width * height * 4, start = touch(pixels, size);
      return bytes.subarray(start, start + size);
    },
    step(mask) {
      want = mask;
      pixels = 0;
      try { frame(); }
      catch (e) { throw Error(`${e.message} (PC ${hex(pc.value)})`, { cause: e }); }
      cut++;
    },
    snapshot() {
      // At Present there is no outstanding Wasm stack or host callback.
      // Copy only live mappings, in the same format as the initial cut.
      const spans = ranges.slice();
      if (heap > heapBase) spans.push([heapBase, Math.ceil((heap - heapBase) / 4096) * 4096]);
      const image = new Uint8Array(spans.reduce((n, [, size]) => n + 8 + size, 0));
      const header = new DataView(image.buffer);
      let pos = 0;
      for (const [start, size] of spans) {
        header.setUint32(pos, start, true);
        header.setUint32(pos + 4, size, true);
        image.set(bytes.subarray(start, start + size), pos + 8);
        pos += 8 + size;
      }
      const registers = Object.fromEntries(Object.entries(regs).map(([name, reg]) => [name, String(reg.value)]));
      return { image, state: { ...state, registers, pc: pc.value, cut, ticks, held, pixels, heap } };
    },
  };
}
