// Authoring only. Run against private full pages and collect the union of
// guest loads. Compare the resulting poses with the stripped player later.
import {createHash} from 'node:crypto';
import {readFileSync, writeFileSync} from 'node:fs';

export function probe(module, start, finished, pages, mask) {
  const initial = pages && readFileSync(pages);
  const used = initial && new Uint32Array(initial.length / 4);
  const digest = createHash('sha256');
  const missing = [];
  let loads;
  function prepare({memory, image, reads}) {
    if (reads.value - image.value !== initial.length) throw Error('Checkpoint size mismatch');
    new Uint8Array(memory.buffer, image.value, initial.length).set(initial);
    loads = new Uint32Array(memory.buffer, reads.value, used.length);
  }
  const batch = JSON.parse(readFileSync(0));
  const {routes = batch, demo} = batch;
  // Walk a known-good run once. Fork a fresh guest (including the read
  // mask and parked worker) wherever the player's buttons diverge.
  const cases = routes.map(keys => {
    let offset = 0;
    while (demo && offset < keys.length && keys[offset] === demo[offset]) offset++;
    return {keys, offset:offset < 45 ? 0 : offset};
  }).sort((a,b) => a.offset - b.offset);
  let steps = 0, shared, tick = 0;
  function fork(guest) {
    const source = shared.guest;
    new Uint8Array(guest.memory.buffer).set(new Uint8Array(source.memory.buffer));
    for (const [key, g] of Object.entries(source)) {
      if (g instanceof WebAssembly.Global && guest[key].value !== g.value) guest[key].value = g.value;
    }
    if (initial) loads = new Uint32Array(guest.memory.buffer, guest.reads.value, used.length);
  }
  for (const {keys, offset} of cases) {
    if (offset) shared ??= start(module, initial ? prepare : undefined);
    while (tick < offset) {
      const frame = shared(demo[tick++]);
      if (finished(frame) && tick < keys.length) throw Error('Demo ended before the branch');
      digest.update(frame);
      steps++;
    }
    const advance = start(module, offset ? fork : initial ? prepare : undefined, offset);
    let i = offset;
    try {
      for (; i < keys.length; i++) {
        const frame = advance(keys[i]);
        if (!frame.every(Number.isFinite)) throw Error(`Invalid pose at ${i}`);
        digest.update(frame);
        steps++;
        if (finished(frame)) break;
      }
    } catch (e) {
      if (!(e instanceof RangeError)) throw e;
      missing.push([e.message, i, keys]);
    }
    if (initial) for (let j = 0; j < used.length; j++) used[j] |= loads[j];
  }
  if (initial) writeFileSync(mask, used);
  console.log(JSON.stringify({missing, steps, digest:digest.digest('hex')}));
}
