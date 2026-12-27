// The graphical process and the stripped simulation do not share addresses.
// Relocate complete transforms by value, using the same inputs in both.
import {readFileSync} from 'node:fs';
import {machine} from './sparse.mjs';

const {keys, ticks, layouts, tracks} = JSON.parse(readFileSync(0));
const guest = machine(new WebAssembly.Module(readFileSync(process.argv[2])));
const {memory, io, image, valid} = guest;
const bytes = Buffer.from(memory.buffer);
const initial = Buffer.from(bytes);
const input = new Uint32Array(memory.buffer, io.value, 1);
const columns = layouts.columns3;

function locate(matrix, formats) {
  const matches = [];
  for (const format of formats) {
    const layout = layouts[format];
    if (layout.length < 12) continue;
    const pattern = Buffer.from(new Float32Array(layout.map(i => matrix[i])).buffer);
    const pages = bytes.subarray(image.value, valid.value);
    for (let at = pages.indexOf(pattern); at !== -1; at = pages.indexOf(pattern, at+1)) {
      if (at % 4) continue;
      // Zeros from stripping are not evidence. Every word must also be
      // readable before the first step, not just after a guest store.
      const words = columns.map(i => at/4 + layout.indexOf(i));
      if (words.every(w => ((initial[valid.value + (w >> 1)] >> ((w & 1)*4)) & 15) === 15))
        matches.push(words.map(w => w + image.value/4));
    }
  }
  return matches;
}

const floats = new Float32Array(memory.buffer);
let tick = 0;
for (const [i, target] of ticks.entries()) {
  if (target > keys.length || target <= tick) throw Error('Invalid GPU sample tick');
  while (tick < target) {
    input[0] = keys[tick++];
    guest.step();
  }
  for (const track of tracks) {
    const matrix = track.samples[i];
    if (!i) track.matches = locate(matrix, track.formats);
    track.matches = track.matches.filter(words => words.every((w,j) => floats[w] === Math.fround(matrix[columns[j]])));
    if (!track.matches.length) throw Error(`No persistent stripped transform at tick ${tick}`);
  }
}

const results = tracks.map(({matches}) => {
  const words = matches[0];
  const pose = words.map(w => initial.readFloatLE(w*4));
  if (!matches.every(copy => copy.every((w,j) => initial.readFloatLE(w*4) === pose[j])))
    throw Error('Candidate transforms disagree at the opening');
  return {words, pose};
});
process.stdout.write(JSON.stringify(results));
