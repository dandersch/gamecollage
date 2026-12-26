import {machine} from '../native/sparse.mjs';

// Header: marker, physics tick, score, live bodies, total spawns, reserved.
// Then five vectors per live body: identity, position, velocity, pivot
// rotation and animated visual position. A removed body leaves no slot.
export const stride = 15;
export const lost = frame => !frame[3] || frame[6] !== 0;

export function observe(state, frame, stage, sound) {
  const bodies = {};
  for (let i = 6; i < frame.length; i += stride) {
    const id = frame[i];
    bodies[id] = {id, controlled:id === 0, scripts:{},
      position:{x:frame[i+3], y:frame[i+4], z:frame[i+5]}, vy:frame[i+7],
      rotation:[frame[i+9], frame[i+10], frame[i+11]],
      pivot:[frame[i+12], frame[i+13], frame[i+14]]};
  }
  if (frame[2] > state.score) sound?.(5);
  else if (lost(frame)) sound?.(2);
  else if (bodies[0].vy > 0 && state.entities?.[0]?.vy <= 0) sound?.(3);
  state.entities = bodies;
  state.score = frame[2];
  state.spawned = frame[4];
}

export function start(module, prepare, offset = 0) {
  const guest = machine(module, prepare);
  const {memory, io, step, wakes} = guest;
  const input = new Uint32Array(memory.buffer, io.value, 1);
  const state = new Float32Array(memory.buffer, io.value + 4, 1023);
  let tick = 70 + offset*2;
  function advance(keys) {
    input[0] = keys;
    step();
    tick += 2;
    const length = 6 + state[3] * stride;
    if (state[0] !== 1234567 || state[1] !== tick || !Number.isInteger(state[3]) || length < 6 || length > state.length)
      throw Error(`Invalid Godot observation at physics tick ${tick}`);
    return state.subarray(0, length);
  }
  advance.guest = guest;
  advance.frame = () => state.subarray(0, 6 + state[3]*stride);
  advance.wakes = wakes;
  return advance;
}

export function compare(module, routes) {
  let steps = 0, wakes = 0;
  for (const [name, {keys, states}] of Object.entries(routes)) {
    const advance = start(module);
    for (let i = 0; i < keys.length; ++i) {
      const frame = advance(keys[i]);
      const words = new Uint32Array(frame.buffer, frame.byteOffset, frame.length);
      const diff = words.findIndex((v, j) => v !== states[i][j]);
      if (diff !== -1 || words.length !== states[i].length)
        throw Error(`${name}, step ${i+1}, word ${diff}: ${words[diff]} vs ${states[i][diff]}`);
      steps++;
    }
    if (!advance.wakes.value) throw Error(`${name}: no physics jobs`);
    wakes += advance.wakes.value;
  }
  return {steps, wakes};
}
