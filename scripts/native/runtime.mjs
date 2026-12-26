import { mixer } from "./openal.mjs";

// Same imports for the build-time comparison and the browser. No filesystem,
// emulator, game-specific calls or input recording are available at playback.
export function restore(module, image, state, { graphics, gl, rasterize, sound, audio, traps }) {
  const { width, height } = state;
  const keys = Object.values(state.keys);
  let { ticks, held, pixels, cut } = state, want = 0;
  const main = { registers: {} }, contexts = state.workers && [main, ...structuredClone(state.workers)];
  let current = main, generations = 0, waits = 0, contentions = 0;
  const locks = new Map(), conditions = new Map(), blocked = new Set();

  // The head owns the mutex. Hand it directly to the next waiter so a
  // thread that unlocks and immediately locks again cannot jump the queue.
  function acquire(mutex, thread) {
    const queue = locks.get(mutex);
    if (queue) {
      if (queue[0] === thread) throw Error("Recursive mutex lock");
      queue.push(thread);
      blocked.add(thread);
      contentions++;
      return 1;
    }
    locks.set(mutex, [thread]);
    blocked.delete(thread);
    return 0;
  }
  function park(cond, mutex, thread) {
    const group = conditions.get(cond) ?? { mutex, queue: [] };
    if (group.mutex !== mutex) throw Error("Inconsistent condition mutex");
    conditions.set(cond, group);
    group.queue.push(thread);
    blocked.add(thread);
  }
  for (const [cond, mutex, slot] of state.conditions ?? []) park(cond, mutex, contexts[slot]);
  function wake(cond, count) {
    const group = conditions.get(cond);
    if (!group) return;
    // A signal is not a permit. Only existing waiters can move, and they
    // still have to acquire the mutex before returning from cond_wait.
    for (const thread of group.queue.splice(0, count)) acquire(group.mutex, thread);
    if (!group.queue.length) conditions.delete(cond);
  }
  let button = false;
  const converted = state.bpp === 2 && new Uint8Array(width * height * 4);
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
  function data(p, size) {
    const start = touch(p, size);
    return bytes.subarray(start, start + size);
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
  const recycled = structuredClone(state.recycled ?? {});
  const output = { ...state.output };
  let motion = state.motion ?? 1;
  const labels = [...(state.labels ?? [])];
  function label(font, p, color) {
    const text = string(p);
    const known = labels.find(l => l.font === font && l.text === text && l.color === color);
    if (known) return known;
    // Only a build-time full lift has access to the native library. The
    // shipped slice includes the resulting surfaces as ordinary mappings.
    if (!rasterize) throw Error(`Uncaptured label: ${text}`);
    const [entry, raw] = rasterize(font, text, color);
    const start = entry.src;
    limit = Math.min(limit, start);
    if (heap > limit || start + raw.length > state.regions[0][2]) throw Error("Label cache exhausted");
    bytes.set(raw, start);
    bytes.fill(1, start >>> 12, (start + raw.length + 4095) >>> 12);
    labels.push(entry);
    return entry;
  }
  // The HUD promotes floats to double. At an exact half, printf rounds to
  // even while Number.toFixed rounds away from zero.
  function fixed(x, digits) {
    const scale = 10 ** digits;
    if (Math.abs(x * scale) % 2 === 0.5) x = Math.trunc(x * scale) / scale;
    return x.toFixed(digits);
  }
  // Rounding Math.sin to float is not the same as calling sinf. A one-bit
  // change here can alter the next collision. Evaluate the guest libm's
  // single-precision polynomial on the nearest quadrant, in double precision.
  function sincosf(angle) {
    if (angle === 0) return [angle, 1];
    if (Math.abs(angle) >= 120) angle = Math.atan2(Math.sin(angle), Math.cos(angle));
    const q = Math.round(angle * (2 / Math.PI));
    const x = angle - q * (Math.PI / 2), t = x * x;
    const sin = x * (1 + t * (-0.16666654943701084 + t * (0.008332178146138854 - t * 0.00019517298981385725)));
    const cos = 1 + t * (-0.49999999725108224 + t * (0.041666623324344516
      + t * (-0.001388676379437604 + t * 0.000024390450703564542)));
    const values = [sin, cos, -sin, -cos];
    return [values[q & 3], values[(q + 1) & 3]];
  }
  // The guest's logf also rounds differently from a double log. Split x
  // into 2^k * c * (1+r) using libm's 16 bins of [1/c, log(c)]. Only
  // the small remainder needs the polynomial. Wasm rounds the result to f32.
  const logBits = new DataView(new ArrayBuffer(4));
  const logBins = [
    [1.398907162146528, -0.33569133332882284], [1.3403141896637998, -0.2929040563774074],
    [1.286432210124115, -0.2518726580937369], [1.2367150214269895, -0.21245868807117255],
    [1.1906977166711752, -0.17453945183745634], [1.1479821020556429, -0.1380057072319758],
    [1.1082251448272158, -0.10275976698545139], [1.0711297413057381, -0.06871392447020525],
    [1.036437278977283, -0.0357891387398228], [1, 0],
    [0.9492859795739057, 0.05204517742929496], [0.8951049428609004, 0.11081431298787942],
    [0.8476821620351103, 0.1652495223695143], [0.8050314851692001, 0.21687389031699977],
    [0.7664671008843108, 0.2659635028121397], [0.731428603316328, 0.3127556664073557],
  ];
  const lib = {
    memcpy: copy, memmove: copy,
    malloc(size) {
      const n = Math.ceil((size + 4) / 16) * 16;
      if (recycled[n]?.length) return recycled[n].pop();
      const p = heap;
      heap += n + 16;
      if (size < 0 || heap > limit) throw Error("Scene heap exhausted");
      bytes.fill(1, p >>> 12, (heap + 4095) >>> 12);
      words[(p + 12) >>> 2] = n;
      return p + 16;
    },
    free(p) {
      // Captured objects still belong to the original allocator.
      if (p >= heapBase + 16 && p < heap) (recycled[read(p - 4)] ??= []).push(p);
    },
    calloc(count, size) {
      const n = count * size;
      return lib.memset(lib.malloc(n), 0, n);
    },
    realloc(p, size) {
      if (!p) return lib.malloc(size);
      if (p < heapBase + 16 || p >= heap) throw Error("Cannot resize a captured allocation");
      const out = size ? lib.malloc(size) : 0;
      if (out) copy(out, p, Math.min(read(p - 4), size));
      lib.free(p);
      return out;
    },
    rand() {
      // glibc's default 31-word additive generator. Keep the cursor and
      // the evolving table in guest memory so both survive another cut.
      const p = touch(state.random, 128) >>> 2;
      if (words[p] % 5 !== 3 || words[p] >= 155) throw Error("Unsupported rand state");
      const rear = Math.floor(words[p] / 5), front = (rear + 3) % 31;
      words[p] = ((rear + 1) % 31) * 5 + 3;
      return (words[p + 1 + front] += words[p + 1 + rear]) >>> 1;
    },
    // Replay output goes to a write-only sink, never to the user's disk.
    // There is no preference directory. Games can still open a relative
    // filename, e.g. to store a ghost after completing a lap.
    SDL_GetPrefPath() { return 0; },
    fopen(path, mode) {
      if (!string(path) || !/^wb?$/.test(string(mode))) throw Error("Expected a write-only file");
      const file = lib.malloc(1);
      output[file] = 0;
      return file;
    },
    fclose(file) {
      if (!(file in output)) throw Error("Unknown file");
      delete output[file];
      lib.free(file);
      return 0;
    },
    fwrite(p, size, count, file) {
      touch(p, size * count);
      output[file] = (output[file] ?? 0) + size * count;
      return count;
    },
    ftell(file) {
      if (!(file in output)) throw Error("Unknown file");
      return output[file];
    },
    fseek(file, offset, origin) {
      if (!(file in output) || origin || offset < 0) throw Error("Unsupported seek");
      output[file] = offset;
      return 0;
    },
    access(p, mode) {
      if (mode !== 0) throw Error("Unsupported access mode");
      return state.paths.some(path => lib.strcmp(p, path) === 0) ? 0 : -1;
    },
    feof() { return 0; },
    memset(p, value, length) {
      const start = touch(p, length);
      bytes.fill(value, start, start + length);
      return p;
    },
    strcat(dst, src) {
      copy(dst + lib.strlen(dst), src, lib.strlen(src) + 1);
      return dst;
    },
    strcmp(a, b) {
      for (;; a++, b++) {
        const x = bytes[touch(a, 1)], y = bytes[touch(b, 1)];
        if (!x || x !== y) return x - y;
      }
    },
    strcasecmp(a, b) { return lib.strncasecmp(a, b, Infinity); },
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
    strdup(p) {
      const n = lib.strlen(p) + 1;
      return copy(lib.malloc(n), p, n);
    },
    strchr(p, c) {
      const i = data(p, lib.strlen(p) + 1).indexOf(c & 255);
      return i < 0 ? 0 : p + i;
    },
    strrchr(p, c) {
      const i = data(p, lib.strlen(p) + 1).lastIndexOf(c & 255);
      return i < 0 ? 0 : p + i;
    },
    strcspn(p, reject) {
      const chars = data(reject, lib.strlen(reject));
      let n = 0;
      while (bytes[touch(p + n, 1)] && !chars.includes(bytes[touch(p + n, 1)])) n++;
      return n;
    },
    strstr(p, needle) {
      const haystack = data(p, lib.strlen(p)), search = data(needle, lib.strlen(needle));
      for (let i = 0; i <= haystack.length - search.length; i++) {
        if (search.every((c, j) => c === haystack[i + j])) return p + i;
      }
      return 0;
    },
    __cxa_guard_acquire(p) { return +!bytes[touch(p, 1)]; },
    __cxa_guard_release(p) { bytes[touch(p, 1)] = 1; },
    __cxa_atexit() { return 0; }, // A scene never runs process teardown.
    __dynamic_cast(p, source, target) {
      // Itanium ABI: follow public bases from the complete object. A
      // virtual base's displacement comes from the subobject's vtable.
      const table = pointer(p);
      const top = p + Number(view.getBigInt64(touch(table - 16, 8), true));
      let result = 0, found = false;
      function visit(type, address) {
        if (type === source && address === p) found = true;
        if (type === target) {
          if (result && result !== address) throw Error("Ambiguous base class");
          result = address;
        }
        const kind = string(pointer(pointer(pointer(type) - 8) + 8));
        if (kind === "N10__cxxabiv117__class_type_infoE") return;
        if (kind === "N10__cxxabiv120__si_class_type_infoE") return visit(pointer(type + 16), address);
        if (kind !== "N10__cxxabiv121__vmi_class_type_infoE") throw Error(`Unsupported RTTI: ${kind}`);
        for (let i = 0; i < read(type + 20); i++) {
          const base = type + 24 + 16 * i, flags = view.getBigInt64(touch(base + 8, 8), true);
          if (!(flags & 2n)) continue;
          let offset = Number(flags >> 8n);
          if (flags & 1n) offset = Number(view.getBigInt64(touch(pointer(address) + offset, 8), true));
          visit(pointer(base), address + offset);
        }
      }
      visit(pointer(table - 8), top);
      if (!found) throw Error("Nonpublic cast source");
      return result;
    },
    strtol(p, end, base) {
      if (end || base !== 10) throw Error("Expected a decimal integer");
      return Number.parseInt(string(p), 10) || 0;
    },
    __ctype_b_loc() { return state.classes; },
    __ctype_toupper_loc() { return state.upper; },
    __sprintf_chk(p, flag, size, format, a, b, c, d, e, x) {
      return lib.__snprintf_chk(p, size, flag, size, format, a, b, x, c, d, e);
    },
    __vsnprintf_chk(p, max, flag, size, format, args) {
      // System V va_list: gp_offset, fp_offset, overflow and register area.
      let offset = read(args), stack = pointer(args + 8);
      const area = pointer(args + 16);
      function next() {
        if (offset < 48) {
          offset += 8;
          return pointer(area + offset - 8);
        }
        stack += 8;
        return pointer(stack - 8);
      }
      const values = Array.from(string(format).matchAll(/%[^%]/g), next);
      return lib.__snprintf_chk(p, max, flag, size, format, values[0], values[1], undefined, ...values.slice(2));
    },
    dcgettext(domain, message) { return message; },
    __snprintf_chk(p, max, flag, size, format, a, b, x, c, d, e) {
      const fmt = string(format).replaceAll("%i", "%d");
      if ((max >>> 0) > (size >>> 0)) throw Error("Invalid printf size");
      let text;
      if (/^(?:[^%]|%s|%(?:0?2)?d)+$/.test(fmt)) {
        const args = [a, b, c, d, e];
        text = fmt.replace(/%s|%(?:0?2)?d/g, spec => {
          const arg = args.shift();
          if (arg === undefined) throw Error(`Missing argument: ${fmt}`);
          if (spec === "%s") return string(arg);
          return String(arg | 0).padStart(spec === "%d" ? 0 : 2, spec === "%02d" ? "0" : " ");
        });
      } else if (/^%\.[0-9]f[^%]*$/.test(fmt)) text = fixed(x, Number(fmt[2])) + fmt.slice(4);
      else if (fmt === "%d:%05.2f") text = `${a | 0}:${fixed(x, 2).padStart(5, "0")}`;
      else if (fmt === "%-11s- %s") text = `${string(a).padEnd(11)}- ${string(b)}`;
      else throw Error(`Unsupported format: ${fmt}`);
      const n = Math.min(max - 1, text.length);
      p = touch(p, n + 1);
      for (let i = 0; i < n; i++) bytes[p + i] = text.charCodeAt(i);
      if (max) bytes[p + n] = 0;
      return text.length;
    },
    SDL_GetTicks() { return ticks += state.tickStep ?? 1; },
    SDL_Delay(n) { ticks += n; },
    // SDL owns the opaque format handle. The guest passes it back for
    // individual RGB565 conversions without accessing the struct.
    SDL_AllocFormat(format) {
      if (format !== 0x15151002) throw Error("Unsupported SDL pixel format");
      return format;
    },
    SDL_MapRGB(format, r, g, b) {
      if (format !== 0x15151002) throw Error("Expected RGB565");
      return ((r & 248) << 8) | ((g & 252) << 3) | ((b & 255) >> 3);
    },
    SDL_FreeFormat() {},
    SDL_GetScancodeName(code) {
      const key = keys.find(([c]) => code === c);
      if (!key) throw Error(`Unknown scancode: ${code}`);
      return key[2];
    },
    SDL_EventState(type, mode) {
      if (type !== 0x400) throw Error(`Unsupported event state: ${type}`);
      const previous = motion;
      if (mode === 0 || mode === 1) motion = mode;
      return previous;
    },
    SDL_GetMouseState(x, y) {
      if (x || y) throw Error("Mouse coordinates unavailable");
      return +button;
    },
    SDL_PollEvent(p) {
      if (keys.length <= 30 && want >>> 30) {
        if (!p) return 1;
        p = touch(p, 56);
        bytes.fill(0, p, p + 56);
        if (want >>> 31) {
          button = !button;
          words.set([button ? 0x401 : 0x402, ticks, 0, 0, 0x10001 | (+button << 8),
            (want >>> 15) & 32767, want & 32767], p >>> 2);
        } else {
          words.set([0x303, ticks, 0, want & 255], p >>> 2);
        }
        if (!button) want = held;
        return 1;
      }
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
    TTF_RenderUTF8_Blended(font, p, color) { return label(font, p, color >>> 0).src; },
    TTF_SizeUTF8(font, p, w, h) {
      const size = label(font, p, 0xffffffff);
      if (w) words[touch(w, 4) >>> 2] = size.w;
      if (h) words[touch(h, 4) >>> 2] = size.h;
      return 0;
    },
    SDL_ConvertSurface(src, format) {
      const entry = labels.find(item => item.src === src);
      const masks = [0xff, 0xff00, 0xff0000, 0xff000000];
      if (!entry || masks.some((m, i) => read(format + 20 + i * 4) !== m)) throw Error("Unsupported conversion");
      return entry.rgba;
    },
    SDL_FreeSurface(p) {
      if (p && !labels.some(item => item.src === p || item.rgba === p)) throw Error("Unknown surface");
    },
    SDL_LowerBlit: blit,
    SDL_UpdateTexture(texture, rect, src, pitch) {
      if (rect || pitch !== width * (state.bpp ?? 4)) throw Error("Expected a full-frame texture");
      pixels = src;
      return 0;
    },
    pthread_barrier_wait(p) {
      if (!state.barriers?.[p]) throw Error("Unknown pthread barrier");
      current.barrier = p;
      return 0;
    },
    pthread_mutex_lock(p) { return acquire(p, current); },
    pthread_mutex_unlock(p) {
      // glibc's normal mutex unlock clears even an already-clear lock
      // (the stock Simutrans freelist issues two unlocks when freeing).
      const queue = locks.get(p);
      if (!queue) return 0;
      if (queue[0] !== current) throw Error("Mutex unlock by non-owner");
      queue.shift();
      if (queue.length) blocked.delete(queue[0]);
      else locks.delete(p);
      return 0;
    },
    pthread_cond_wait(cond, mutex) {
      if (!contexts || locks.get(mutex)?.[0] !== current) throw Error("Invalid condition wait");
      park(cond, mutex, current);
      waits++;
      return lib.pthread_mutex_unlock(mutex);
    },
    pthread_cond_signal(p) { wake(p, 1); },
    pthread_cond_broadcast(p) { wake(p, Infinity); },
    // The display call itself is the yield point compiled into the module.
    SDL_PumpEvents() {}, SDL_GetModState() { return 0; }, SDL_IsTextInputActive() { return 0; },
    SDL_ShowCursor() { return 1; },
    SDL_SetRelativeMouseMode() { return 0; }, SDL_SetWindowGrab() {}, SDL_WarpMouseInWindow() {},
    SDL_LockSurface() { return 0; }, SDL_UnlockSurface() {},
    SDL_LockAudio() {}, SDL_UnlockAudio() {},
    SDL_RenderClear() { return 0; }, SDL_RenderCopy() { return 0; }, SDL_SetRenderTarget() { return 0; },
  };
  // libstdc++ operator new(size_t) and sized delete(void *, size_t).
  lib._Znwm = lib._Znam = lib.malloc;
  lib._ZdlPvm = lib._ZdaPv = lib.free;
  const gpu = state.gpu && graphics(state.gpu, data, gl, lib);
  const al = state.openal && mixer(state.openal, data, audio, () => ticks);
  const api = {
    playSound(p, gain) {
      const name = string(p);
      if (!Number.isFinite(gain)) throw Error(`Invalid volume for ${name}`);
      sound?.(name, Math.max(0, Math.min(1, gain)));
    },
    sin: Math.sin, cos: Math.cos, acos: Math.acos, asin: Math.asin, atan2: Math.atan2, pow: Math.pow,
    sinf: x => sincosf(x)[0], cosf: x => sincosf(x)[1], sqrtf: Math.sqrt,
    logf(x) {
      if (!(x > 0) || !Number.isFinite(x)) return Math.log(x);
      const shift = x < 2 ** -126 ? 23 : 0; // Normalize subnormals first.
      logBits.setFloat32(0, x * 2 ** shift);
      const bits = logBits.getUint32(0) - 0x3f330000; // First bin starts at 179/256.
      const k = (bits >> 23) - shift;
      const [inv, log] = logBins[(bits >>> 19) & 15];
      const r = x * 2 ** -k * inv - 1, t = r * r;
      return k * Math.LN2 + log + r + t * (-0.4999997485802103 + r * 0.333456765744066 - t * 0.25089342214237154);
    },
    fmod: (x, y) => x % y, fmodf: (x, y) => x % y,
    sincos(x, s, c) {
      view.setFloat64(touch(s, 8), Math.sin(x), true);
      view.setFloat64(touch(c, 8), Math.cos(x), true);
    },
    sincosf(x, s, c) {
      const [sin, cos] = sincosf(x);
      view.setFloat32(touch(s, 4), sin, true);
      view.setFloat32(touch(c, 4), cos, true);
    },
    ...gpu?.api,
    ...al?.api,
  };
  const calls = {};
  for (const { module: ns, name } of WebAssembly.Module.imports(module)) {
    if (ns === "api" && !Object.hasOwn(api, name)) {
      traps?.add(name);
      api[name] = () => { throw Error(`Unsupported API call: ${name}`); };
    }
    if (ns !== "lib") continue;
    if (!Object.hasOwn(lib, name)) {
      traps?.add(name);
      calls[name] = () => { throw Error(`Unsupported library call: ${name}`); };
    } else {
      // Wasm exposes i64 as BigInt. All recorded user addresses fit in
      // 53 bits and the implemented scalar library arguments fit in 32.
      calls[name] = state.arch === "amd64" ? (...args) => BigInt(lib[name](...args.map(Number)) ?? 0) : lib[name];
    }
  }
  const { memory, pc, frame, project, ...regs } = new WebAssembly.Instance(module, { host, lib: calls, api }).exports;
  const registers = Object.entries(regs);
  // Busy frames can switch hundreds of times. Keep live registers as
  // BigInts and only convert them to decimal strings for portable saves.
  function save(context) {
    context.pc = pc.value;
    for (const [name, reg] of registers) context.registers[name] = reg.value;
  }
  function snapshotRegisters(values) {
    return Object.fromEntries(Object.entries(values).map(([name, value]) => [name, String(value)]));
  }
  function resume(context) {
    pc.value = context.pc;
    for (const [name, reg] of registers) reg.value = BigInt(context.registers[name] ?? 0);
  }
  if (state.registers) resume(state);

  // All yield points pop the guest return PC before leaving Wasm.
  // No JS or Wasm stack survives a switch. The guest stacks, framebuffer
  // and all heap objects stay in one memory throughout the frame.
  function schedule() {
    let active = 0, presented = false;
    generations = waits = contentions = 0;
    const runnable = c => !c.barrier && !blocked.has(c) && !(c === main && presented);
    for (;;) {
      current = contexts[active];
      frame();
      save(current);
      const waiting = current.barrier;
      if (waiting) {
        const group = contexts.filter(c => c.barrier === waiting);
        if (group.length === state.barriers[waiting]) {
          for (const c of group) c.barrier = 0;
          current.registers.r0 = -1n; // PTHREAD_BARRIER_SERIAL_THREAD
          generations++;
        }
      } else if (!blocked.has(current)) {
        if (active) throw Error("Invalid threaded present");
        presented = true;
      }
      // Finish parking released workers even if main presents first.
      let next = active;
      do {
        next = (next + 1) % contexts.length;
        if (runnable(contexts[next])) break;
      } while (next !== active);
      if (!runnable(contexts[next])) {
        if (!presented) throw Error("Guest thread deadlock");
        if (locks.size) throw Error("Mutex held across present");
        resume(main);
        return;
      }
      active = next;
      resume(contexts[active]);
    }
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
  gpu?.prepare();
  // The browser starts its voices on the first user gesture instead.
  if (!audio) al?.resume();
  function address([p, , indirect, skip]) {
    const field = (indirect ? pointer(p) : p) + skip;
    return indirect === 2 ? pointer(field) : field;
  }
  function sample([name, offset, scale = 1, type]) {
    const range = state.watch[name];
    if (offset < 0 || offset + 4 > range[1] || offset % 4 || !scale) throw Error(`Bad metric: ${name}`);
    const p = address(range) + offset;
    if (type === "sum-i8") {
      const size = range[1] - offset;
      return new Int8Array(memory.buffer, touch(p, size), size).reduce((sum, x) => sum + x, 0) / scale;
    }
    return (type === "f32" ? view.getFloat32(touch(p, 4), true) : read(p) | 0) / scale;
  }
  return {
    get watch() {
      return Object.values(state.watch).map(range => {
        const size = range[1], p = touch(address(range), size);
        return bytes.subarray(p, p + size);
      });
    },
    coverage: bytes.subarray(0, heapBase),
    al,
    get tick() { return cut; },
    get ticks() { return ticks; },
    get generations() { return generations; },
    get waits() { return waits; },
    get contentions() { return contentions; },
    get ended() { return state.ended ? !!sample(state.ended) : !!state.playing && !sample(state.playing); },
    get metric() { return sample(state.metric); },
    get pixels() {
      if (!pixels) throw Error("No frame submitted");
      if (converted) {
        // SDL2's RGB565 -> ARGB8888 blitter expands red and blue from
        // five bits and adds the green contributions from both bytes.
        const src = new Uint16Array(memory.buffer, touch(pixels, width * height * 2), width * height);
        for (let i = 0; i < src.length; i++) {
          const c = src[i], g = (c >> 5) & 63;
          converted[4 * i] = (c & 31) * 255 / 31;
          converted[4 * i + 1] = g * 4 + Math.floor(g / 24);
          converted[4 * i + 2] = (c >> 11) * 255 / 31;
          converted[4 * i + 3] = 255;
        }
        return converted;
      }
      return data(pixels, width * height * 4);
    },
    get submission() { return gpu && cut > state.cut ? gpu.commands : this.pixels; },
    step(mask) {
      want = mask;
      if (!gpu) pixels = 0;
      al?.begin();
      try { contexts ? schedule() : frame(); }
      catch (e) { throw Error(`${e.message} (PC ${hex(pc.value)})`, { cause: e }); }
      gpu?.present();
      cut++;
    },
    snapshot() {
      // At Present there is no outstanding Wasm stack or host callback.
      // Copy only live mappings, in the same format as the initial cut.
      if (gl && cut > state.cut) gpu.readback(this.pixels);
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
      save(main);
      return { image, state: { ...state, registers: snapshotRegisters(main.registers), pc: pc.value, cut, ticks, held, pixels, heap, motion,
        workers: contexts?.slice(1).map(c => ({ ...c, registers: snapshotRegisters(c.registers) })),
        conditions: contexts && Array.from(conditions, ([cond, group]) =>
          group.queue.map(c => [cond, group.mutex, contexts.indexOf(c)])).flat(),
        recycled: structuredClone(recycled), output: { ...output }, gpu: gpu?.snapshot(), openal: al?.snapshot() } };
    },
  };
}
