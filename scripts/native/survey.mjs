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
  let steps = 0;
  for (const keys of JSON.parse(readFileSync(0))) {
    const advance = start(module, initial ? prepare : undefined);
    let i = 0;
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
