// Select a frame from a verified desktop recording. Only the checkpoint,
// never the observations used to validate it, goes into the player.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {start as godot} from '../godot/step.mjs';
import {start as unity} from '../unity/native-step.mjs';
import {freeze, thaw} from './sparse.mjs';

const [, , dir, route, raw] = process.argv;
const read = file => readFileSync(join(dir, file));
const {game, stage, ticks} = JSON.parse(read('cut.json'));
const refs = JSON.parse(read('references.json'));
if (!Object.hasOwn(refs, route)) throw Error(`Choose a route: ${Object.keys(refs).join(', ')}`);
const {keys, states} = refs[route];
assert.equal(keys.length, states.length, 'Truncated reference');
const tick = Number(raw);
if (!/^\d+$/.test(raw) || tick >= Math.min(ticks, states.length))
  throw Error(`${route}: select a starting frame from 0 to ${Math.min(ticks, states.length)-1}`);

const module = await WebAssembly.compile(read('step.wasm'));
const packed = game === 'squash' || game === 'blaster';
const start = (prepare, offset) => packed ? godot(module, prepare, offset) : unity(module, stage.frame.length, prepare, offset);
let advance = start();
let saved;
for (let i = 0; i < states.length; ++i) {
  if (i === tick) {
    saved = await freeze(module, advance.guest, tick);
    const restored = start(await thaw(saved), tick);
    assert.equal(restored.wakes.value, advance.wakes.value);
    assert.deepEqual(restored.frame(), advance.frame());
    advance = restored;
  }
  const frame = advance(packed ? keys[i] : keys.charCodeAt(i) - 48);
  const observed = packed ? frame : frame.subarray(2);
  const words = new Uint32Array(observed.buffer, observed.byteOffset, observed.length);
  assert.deepEqual([...words], states[i], `${game} ${route} frame ${i+1}`);
}
console.error(`${game} ${route}: ${tick} frames to cut, ${states.length-tick} verified after restore`);
process.stdout.write(JSON.stringify(saved));
