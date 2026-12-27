// Find rigid transforms in the stripped simulation, not the rendering
// process. The only common coordinates are the world axes and game ticks.
import {readFileSync} from 'node:fs';
import {start} from './native-step.mjs';

const {ticks, views, routes, length, opening, moving, models} = JSON.parse(readFileSync(0));
const module = new WebAssembly.Module(readFileSync(process.argv[2]));
const {memory, image, valid} = start(module, length).guest;
const initial = new Float32Array(memory.buffer);
const mask = new Uint8Array(memory.buffer, valid.value);
const layouts = [-4, 3, 4]; // XYZW before XYZ, or after packed/padded XYZ

function present(word) {
  const byte = word*4 - image.value;
  return byte >= 0 && word*4 < valid.value && ((mask[byte >> 3] >> (byte & 7)) & 15) === 15;
}

function basis([x,y,z,w]) {
  return [1-2*(y*y+z*z), 2*(x*y+z*w), 2*(x*z-y*w),
          2*(x*y-z*w), 1-2*(x*x+z*z), 2*(y*z+x*w),
          2*(x*z+y*w), 2*(y*z-x*w), 1-2*(x*x+y*y)];
}

function transform(m, camera = false) {
  // Remove per-mesh scale and undo the GL camera's flipped forward axis.
  const axes = [0,4,8].flatMap(i => {
    const axis = m.slice(i, i+3);
    const scale = Math.hypot(...axis) * (camera && i === 8 ? -1 : 1);
    return axis.map(x => x/scale);
  });
  return {xyz:m.slice(12,15), axes};
}

const distance = (a,b) => Math.hypot(...a.map((v,i) => v-b[i]));
function locate({xyz, axes}) {
  const matches = [];
  // Independent launches settle slightly differently. Stay below the
  // separation between a body origin and its offset collision shapes.
  for (let p = image.value/4; p < valid.value/4; p++) {
    if (!(Math.abs(initial[p]-xyz[0]) < .0003 && distance(xyz, initial.subarray(p,p+3)) < .0003)) continue;
    for (const delta of layouts) {
      const q = p+delta, words = [p,p+1,p+2,q,q+1,q+2,q+3];
      if (!words.every(present)) continue;
      const rotation = initial.subarray(q,q+4);
      if (Math.abs(Math.hypot(...rotation)-1) < .0001 && distance(axes, basis(rotation)) < .03)
        matches.push({words, delta, xyz, moved:false, samples:0, movingSamples:0, history:[]});
    }
  }
  return matches;
}

const cameras = views.map(m => transform(m, true));
const draws = models.map(row => row.map(m => transform(m)));
const groups = opening.map((m,i) => ({slot:i, copies:locate(transform(m))}));
const eye = {copies:locate(cameras[0])};
const tracks = [...groups, eye];
for (const [route, keys] of routes.entries()) {
  const step = start(module, length);
  const data = new Float32Array(step.guest.memory.buffer);
  for (let t = 1; t <= keys.length; t++) {
    step(keys.charCodeAt(t-1)-48);
    const sample = route ? -1 : ticks.indexOf(t);
    for (const track of tracks) for (const copy of track.copies) {
      const pose = copy.words.map(i => data[i]);
      const q = pose.slice(3);
      if (!pose.every(Number.isFinite) || Math.abs(Math.hypot(...q)-1) > .0001) copy.invalid = true;
      const moved = distance(copy.xyz, pose) > .001;
      copy.moved ||= moved;
      copy.history.push(...pose);
      if (sample < 0) continue;
      const row = track === eye ? [cameras[sample]] : draws[sample];
      if (row.some(m => distance(m.xyz, pose) < .001 && distance(m.axes, basis(q)) < .03)) {
        copy.samples++;
        if (moved) copy.movingSamples++;
      }
    }
  }
}

// After contact, two desktop launches can take different paths. Require
// repeated GPU agreement before they diverge and real motion on at least
// one route. Siblings untouched in the filmed route must move under input.
for (const group of tracks) {
  const required = group === eye || moving[group.slot];
  group.copies = group.copies.filter(c => !c.invalid && c.moved && (!required || c.samples >= 3));
  if (required && !group.copies.length) throw Error(`Missing live transform: ${group.slot ?? 'camera'}`);
}
const bodies = groups.filter(g => g.copies.length);
// An adjacent object's quaternion can also match at rest. Infer one
// layout shared by the whole rigid array; the camera can use another.
// When both neighbors fit, require the winner to have at least as many
// matching GPU samples on every body. A tie or conflicting evidence fails.
const candidates = layouts.filter(d => bodies.every(g => g.copies.some(c => c.delta === d)));
const shared = candidates.filter(d => bodies.every(({copies}) => {
  const best = Math.max(...copies.filter(c => candidates.includes(c.delta)).map(c => c.samples));
  return copies.some(c => c.delta === d && c.samples === best);
}));
if (shared.length !== 1) throw Error('No unique shared rigid-body layout');
function select(copies) {
  // Reject a stale cache even if it followed the live object up to impact.
  // Copies that disagree after steering need an absolute majority.
  const match = copies.find(a => copies.filter(b => a === b ||
    a.history.every((v,i) => Math.abs(v-b.history[i]) < 1e-5)).length > copies.length/2);
  if (!match) throw Error('Ambiguous rigid motion');
  return match;
}
const slots = bodies.map(({slot,copies}) => ({slot, ...select(copies.filter(c => c.delta === shared[0]))}));
// A moving platform can start before the player. Find the first body that
// the two held inputs displace in opposite directions relative to coasting.
// The opening camera's right axis tells us which key to put on each side.
const span = routes[0].length;
const right = cameras[0].axes.slice(0,3);
const holds = ['1','2'].map(key => routes.indexOf(key.repeat(span)));
if (holds.includes(-1)) throw Error('Missing held-input calibration');
for (const body of slots) {
  body.response = Infinity;
  for (let i = 0; i < span*7; i += 7) {
    const [a,b] = holds.map(r => right.reduce((d,v,j) =>
      d + v * (body.history[r*span*7+i+j] - body.history[i+j]), 0));
    if (Math.min(Math.abs(a),Math.abs(b)) > .001 && a*b < 0) {
      body.response = i;
      body.reversed = a < 0;
      break;
    }
  }
}
slots.sort((a,b) => a.response-b.response);
if (!Number.isFinite(slots[0]?.response) || slots[0].response === slots[1]?.response || slots[0].movingSamples < 3)
  throw Error('No unique steering response matching the GPU');
const camera = select(eye.copies);
if (camera.movingSamples < 3) throw Error('Insufficient camera motion');
const words = [...slots, camera].flatMap(c => c.words);
if (new Set(words).size !== words.length) throw Error('Overlapping rigid transforms');
process.stdout.write(JSON.stringify({slots:slots.map(s => s.slot), words, reversed:slots[0].reversed}));
