// Correlate the stripped simulation directly with sampled GL submissions.
// The two processes share inputs and ticks, never pointers or draw order.
import {readFileSync} from 'node:fs';
import {machine} from './sparse.mjs';

const {keys, ticks, layouts, groups, views, fov} = JSON.parse(readFileSync(0));
const guest = machine(new WebAssembly.Module(readFileSync(process.argv[2])));
const {memory, io, image, valid} = guest;
const bytes = Buffer.from(memory.buffer), floats = new Float32Array(memory.buffer);
const pages = bytes.subarray(image.value, valid.value);
const bitmap = Buffer.from(bytes.subarray(valid.value, valid.value + Math.ceil(pages.length/8)));
const input = new Uint32Array(memory.buffer, io.value, 1);
const columns = layouts.columns3;

function present(at) {
  const i = at - image.value;
  return i >= 0 && i < pages.length && (bitmap[i >> 3] & (1 << (i & 7)));
}

function locate(matrix, view = false) {
  const matches = [];
  for (const layout of Object.values(layouts)) {
    if (layout.length < 12) continue;
    // A renderer can re-orthonormalize a camera by a few float ulps.
    // Anchor on its exact translation and check all nine axes below.
    const xyz = view && layout.indexOf(14) === layout.indexOf(12)+2 && matrix.slice(12,15).some(Boolean);
    const pattern = Buffer.from(new Float32Array((xyz ? [12,13,14] : layout).map(i => matrix[i])).buffer);
    for (let i = pages.indexOf(pattern); i !== -1; i = pages.indexOf(pattern, i+1)) {
      const at = image.value + i - (xyz ? layout.indexOf(12)*4 : 0);
      // Zeros from stripping are not evidence, even for identity matrices.
      if (i % 4 || !layout.every((_, j) => [0,1,2,3].every(k => present(at+4*j+k)))) continue;
      const words = columns.map(j => at/4 + layout.indexOf(j));
      matches.push({at, words, history:[]});
    }
  }
  return matches;
}

// Only retain a small neighborhood of candidate transforms. An object may
// be hidden with its transform intact, or freed and overwritten entirely.
const radius = 512;
const tracks = groups.map(samples => samples[0].map(matrix => locate(matrix)));
let cameras = views[0].flatMap((matrix, i) => locate(matrix, true).map(m => ({...m, i, error:0})));
let lenses = [];
const zoom = fov.some(v => v !== fov[0]);
if (zoom) {
  for (let w = image.value/4; w < valid.value/4; w++) {
    if (Math.abs(floats[w] - fov[0]) < 1e-5 && [0,1,2,3].every(j => present(w*4+j))) lenses.push(w);
  }
}

let tick = 0;
for (const [i, target] of ticks.entries()) {
  if (target > keys.length || (i ? target <= tick : target !== 0)) throw Error('Invalid GPU sample tick');
  while (tick < target) {
    input[0] = keys[tick++];
    guest.step();
  }
  cameras = cameras.filter(c => c.words.every((w,j) => {
    const delta = Math.abs(floats[w] - views[i][c.i][columns[j]]);
    c.error += delta;
    return delta <= (j < 9 ? 1e-6 : 0);
  }));
  if (!cameras.length) throw Error(`No matching camera at tick ${tick}`);
  lenses = lenses.filter(w => Math.abs(floats[w]-fov[i]) < 1e-5);
  for (const [g, group] of tracks.entries()) {
    const poses = groups[g][i];
    for (const matches of group) for (const {words, at, history} of matches) {
      const index = poses.findIndex(m => words.every((w,j) => floats[w] === m[columns[j]]));
      history.push({index, data:Buffer.from(bytes.subarray(at-radius, at+radius))});
    }
  }
}

const {words, i:camera} = cameras.sort((a,b) => a.error-b.error)[0];
if (cameras.some(c => c.i !== camera) || new Set(views.map(v => v[camera].join())).size < 3)
  throw Error('Ambiguous or stationary camera');
if (zoom && !lenses.length) throw Error('No matching field of view');

function select(group, samples) {
  const remaining = samples.map(row => new Set(row.keys()));
  const candidates = group.map(matches => {
    // Discard stale copies. Surviving copies must explain the same sequence
    // of draws, including absences. Do not guess between distinct motions.
    const scores = matches.map(m => m.history.filter(h => h.index >= 0).length);
    const best = Math.max(...scores);
    if (best < 3) throw Error('Too few matching samples for a moving or disappearing draw');
    const copies = matches.filter((m,i) => scores[i] === best);
    const history = copies[0].history;
    for (const [i, {index}] of history.entries()) {
      if (copies.some(c => c.history[i].index !== index) || (index >= 0 && !remaining[i].delete(index)))
        throw Error(`Ambiguous object at tick ${ticks[i]}`);
    }
    return copies;
  });
  for (const [i, row] of remaining.entries()) if (row.size) throw Error(`Unbound draw at tick ${ticks[i]}`);
  if (samples.every(row => row.length === group.length)) return candidates.map(([{words}]) => ({words}));

  // Learn one relative lifetime test across all copies of this geometry,
  // including siblings that never disappear. Exclude the matrix itself.
  const flags = candidates.map(copies => {
    const options = new Map();
    for (const {at, words, history} of copies) for (let d = -radius; d < radius; d++) {
      if (d >= 0 && d < 64 || !present(at+d)) continue;
      const value = history[0].data[radius+d];
      if (value && history.every(h => (h.data[radius+d] === value) === (h.index >= 0)))
        options.set(`${d}:${value}`, {words, flag:[at+d, value]});
    }
    return options;
  });
  const key = [...flags[0].keys()].find(k => flags.every(f => f.has(k)));
  if (!key) throw Error('No shared lifetime flag for disappearing geometry');
  return flags.map(f => f.get(key));
}

const models = tracks.flatMap((group, i) => select(group, groups[i]));
process.stdout.write(JSON.stringify({models, camera, words, lens:lenses[0]}));
