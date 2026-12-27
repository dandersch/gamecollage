// Run only the disposable instrumented module, never the packaged player.
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {start as godot, finished} from '../godot/step.mjs';
import {start as unity, ended as unityEnded} from '../unity/native-step.mjs';
import {checkpoint, CoverageMiss, machine, restore} from './sparse.mjs';

const [, , build, root] = process.argv;
const {game, stage, demo} = JSON.parse(readFileSync(join(build, 'cut.json')));
const module = new WebAssembly.Module(readFileSync(join(root, 'experiment.wasm')));
const start = stage.actions ? godot : (m, prepare, tick) => unity(m, stage.frame.length, prepare, tick);
const ended = stage.actions ? finished : frame => unityEnded(game, frame);
const bytes = f => Buffer.from(f.buffer, f.byteOffset, f.byteLength);
const cases = JSON.parse(readFileSync(0)).map(([message, tick, keys], index) => {
  let offset = 0;
  while (offset < tick && demo[offset] === keys[offset]) offset++;
  return {message, tick, keys, index, offset};
}).sort((a, b) => a.offset - b.offset);

// A narrower policy would stop at the first guess it disallows. Until
// then its execution is identical, so one run measures all four policies.
const policies = [['NOP', 1], ['Either branch', 3], ['Zero bytes', 4], ['Combined', 7]]
  .map(([name, mask]) => ({name, mask, crossed:0, exact:0, drift:0, stopped:0}));
const base = machine(module), shared = start(module), prefix = [];
let excluded = 0;
for (const {message, tick, keys, index, offset} of cases) {
  const ref = readFileSync(join(root, String(index)));
  let at = 0;
  function agrees(frame) {
    if (at >= ref.length) return false;
    const size = ref.readUInt32LE(at);
    at += 4 + size;
    return frame.equals(ref.subarray(at-size, at));
  }
  while (prefix.length < offset) prefix.push(Buffer.from(bytes(shared(demo[prefix.length]))));
  if (shared.guest.used.value) throw Error('Speculation on the recorded demo');
  if (!prefix.every(agrees)) { excluded++; continue; }
  const advance = start(module, restore(checkpoint(base, shared.guest)), offset);
  const {first, used} = advance.guest;
  advance.guest.allowance.value = 0x7fffffff;
  let i = offset, crossed = 0, drift = false, stopped = false;
  for (; i < keys.length; i++) {
    let frame;
    try {
      frame = advance(keys[i]);
    } catch (error) {
      if (i < tick || !(error instanceof CoverageMiss || error instanceof WebAssembly.RuntimeError ||
          /^(Invalid Godot observation|Unity frame)/.test(error.message))) throw error;
      if (!used.value && (i !== tick || error.message !== message)) throw error;
      stopped = true;
      break;
    }
    if (i < tick && used.value) throw Error('Speculation before the original miss');
    if (i === tick && !used.value) throw Error(`Expected a miss at input ${tick+1}`);
    if (!frame.every(Number.isFinite)) { stopped = true; break; }
    if (i === tick) crossed = used.value;
    if (!agrees(bytes(frame))) {
      if (i < tick) break;
      drift = true;
    }
    if (ended(frame)) break;
  }
  if (i < tick) { excluded++; continue; }
  if (used.value && message !== `Uncaptured address 0x${first.value.toString(16)}`)
    throw Error(`Did not reproduce ${message} at input ${tick+1}`);
  for (const p of policies) {
    if (crossed && !(crossed & ~p.mask)) p.crossed++;
    if (stopped || (used.value & ~p.mask)) p.stopped++;
    else if (drift || at !== ref.length) p.drift++;
    else p.exact++;
  }
}
console.log(`${cases.length-excluded} comparable misses, ${excluded} excluded for prior divergence`);
for (const p of policies)
  console.log(`${p.name}: ${p.crossed} crossed, ${p.exact} matched to end, ${p.drift} finished differently, ${p.stopped} stopped`);
