// Authoring only. Run against private full pages and collect the union of
// guest loads. Compare the resulting poses with the stripped player later.
import {createHash} from 'node:crypto';
import {readFileSync, writeFileSync} from 'node:fs';
import {deflateSync} from 'node:zlib';

// At a frame boundary the main thread has returned and the worker is
// parked. The x86 tracer needs both register sets, its scratch stack and
// only the pages which differ from the private starting image.
function bookmark(guest, initial, {stack, registers}) {
  const {memory, image, io} = guest;
  const saved = prefix => registers.map(name => String(guest[prefix+name].value));
  const compress = bytes => deflateSync(bytes, {level:1}).toString('base64');
  const dirty = {};
  for (let i = 0; i < initial.length; i += 4096) {
    const page = Buffer.from(memory.buffer, image.value+i, 4096);
    if (!page.equals(initial.subarray(i, i+4096))) dirty[i/4096] = compress(page);
  }
  return [saved(''), saved('saved_'), compress(Buffer.from(memory.buffer, stack, io.value+4096-stack)), dirty];
}

export function probe(module, start, finished, pages, mask) {
  const initial = pages && readFileSync(pages);
  const used = initial && new Uint32Array(initial.length / 4);
  const digest = createHash('sha256');
  const missing = [];
  let loads;
  function prepare({memory, image, reads, valid}) {
    if ((reads ?? valid).value - image.value !== initial.length) throw Error('Checkpoint size mismatch');
    // A live repair replays the released module with its validity checks
    // intact. Restore even the unobserved bytes on the authoring machine:
    // a partial write must not zero the rest of a dirty page on x86.
    new Uint8Array(memory.buffer, image.value, initial.length).set(initial);
    if (reads) loads = new Uint32Array(memory.buffer, reads.value, used.length);
  }
  const batch = JSON.parse(readFileSync(0));
  const {routes = batch, demo, save, verify, known, widths} = batch;
  const marks = [], prefixes = [], discoveries = [];
  const ranges = new Map(), hints = new Map(), branches = new Map();
  if (known) new Uint8Array(used.buffer).set(readFileSync(known));
  // Walk a known-good run once. Fork a fresh guest (including the read
  // mask and parked worker) wherever the player's buttons diverge.
  const cases = routes.map((keys, index) => {
    let offset = 0;
    while (demo && offset < keys.length && keys[offset] === demo[offset]) offset++;
    return {keys, index, offset:offset < 45 ? 0 : offset};
  }).sort((a,b) => a.offset - b.offset);
  let steps = 0, shared, tick = 0;
  function fork(guest) {
    const source = shared.guest;
    new Uint8Array(guest.memory.buffer).set(new Uint8Array(source.memory.buffer));
    for (const [key, g] of Object.entries(source)) {
      if (g instanceof WebAssembly.Global && guest[key].value !== g.value) guest[key].value = g.value;
    }
    if (guest.reads) loads = new Uint32Array(guest.memory.buffer, guest.reads.value, used.length);
  }
  for (const {keys, index, offset} of cases) {
    if (offset) shared ??= start(module, initial ? prepare : undefined);
    while (tick < offset) {
      const frame = shared(demo[tick++]);
      if (finished(frame) && tick < keys.length) throw Error('Demo ended before the branch');
      digest.update(frame);
      steps++;
    }
    const advance = start(module, offset ? fork : initial ? prepare : undefined, offset);
    const prefix = save && advance.guest.valid ? [] : null;
    const {memory, reads, lookups} = advance.guest;
    const slots = known && lookups && new BigUint64Array(memory.buffer, reads.value + initial.length, 3*lookups.value);
    let i = offset;
    const expected = verify?.[index];
    try {
      for (; i < keys.length; i++) {
        // Index backwards so even a long recording can label the last
        // 240 takeover frames. 255 marks reads in the common prefix.
        if (known) advance.guest.stamp.value = Math.min(255, keys.length-i);
        const frame = advance(keys[i]);
        if (!frame.every(Number.isFinite)) throw Error(`Invalid pose at ${i}`);
        // Only combine observations of the same instruction, base and
        // bound. A single load PC can serve many independent tables.
        if (slots) for (let j = 0; j < slots.length; j += 3) {
          const count = Number(slots[j]);
          if (!count) continue;
          slots[j] = 0n;
          const slot = Number(slots[j+2]);
          if (count > 16384 || slot >= count) continue;
          const base = String(slots[j+1]);
          const key = `${j}:${base}:${count}`;
          const range = ranges.get(key);
          if (range) {
            range[3] = Math.min(range[3], slot);
            range[4] = Math.max(range[4], slot);
          } else if (ranges.size < 4096) ranges.set(key, [j/3, base, count, slot, slot]);
          // A changed hold may also reach a neighboring slot. Only use
          // its address to schedule practice, never to supply its value.
          if (widths && hints.size < 16384) {
            for (const neighbor of [slot-1, slot+1]) {
              if (neighbor < 0 || neighbor >= count) continue;
              const addr = slots[j+1] + BigInt(widths[j/3]*neighbor);
              if (!hints.has(addr)) hints.set(addr, [String(addr), index, i]);
            }
          }
        }
        if (expected?.[i] && Buffer.from(frame.buffer, frame.byteOffset, frame.byteLength).toString('base64') !== expected[i])
          throw Error(`Resumed x86 disagrees with Wasm at frame ${i}`);
        prefix?.push([...new Uint32Array(frame.buffer, frame.byteOffset, frame.length)]);
        digest.update(frame);
        steps++;
        if (finished(frame)) break;
      }
      if (expected && Object.keys(expected).some(tick => tick > i || tick < offset))
        throw Error('Wasm skipped a frame traced on x86');
    } catch (e) {
      if (!(e instanceof RangeError)) throw e;
      missing.push([e.message, i, keys]);
    }
    if (save) {
      marks[index] = bookmark(advance.guest, initial, save);
      prefixes[index] = prefix;
    } else if (known) {
      // A loop may pass the same predicate thousands of times. Report
      // one witness per site and worker, not a log of every comparison.
      if (advance.guest.branches) {
        const {branches: at, branchCount} = advance.guest;
        const entries = new Float32Array(memory.buffer, at.value, branchCount.value*2);
        for (let j = 0; j < entries.length; j += 2) {
          const gap = entries[j], age = entries[j+1];
          if (!age || !Number.isFinite(gap)) continue;
          const best = branches.get(j);
          if (!best) branches.set(j, [j, gap, gap, 1, index, keys.length-age]);
          else {
            best[2] = Math.max(best[2], gap);
            best[3]++;
            if (gap < best[1]) {
              best[1] = gap;
              best[4] = index;
              best[5] = keys.length-age;
            }
          }
        }
      }
      // Address formation is not a read. Keep a route to each predicted
      // field, separate from the actual read mask, even on a later trap.
      if (advance.guest.hints) {
        const entries = new BigUint64Array(memory.buffer, advance.guest.hints.value, 4096*2);
        for (let j = 0; j < entries.length && hints.size < 16384; j += 2) {
          const age = Number(entries[j+1]);
          if (age && age < 255 && !hints.has(entries[j]))
            hints.set(entries[j], [String(entries[j]), index, keys.length-age]);
        }
      }
      // A stamp records the last frame that loaded this byte. Count a
      // byte once per worker, then restore the ordinary 00/ff read mask.
      const hits = new Uint32Array(256);
      for (let j = 0; j < used.length; j++) {
        const fresh = loads[j] & ~used[j];
        if (!fresh) continue;
        for (let shift = 0; shift < 32; shift += 8) {
          const stamp = fresh >>> shift & 255;
          if (!stamp) continue;
          used[j] |= 255 << shift;
          hits[stamp]++;
        }
      }
      for (let age = 1; age < 255; age++) {
        if (hits[age]) discoveries.push([index, keys.length-age, hits[age]]);
      }
    } else if (initial) for (let j = 0; j < used.length; j++) used[j] |= loads[j];
  }
  if (initial && !save) writeFileSync(mask, used);
  console.log(JSON.stringify({missing, steps, marks, prefixes, discoveries, ranges:[...ranges.values()],
    hints:[...hints.values()], branches:[...branches.values()], digest:digest.digest('hex')}));
}
