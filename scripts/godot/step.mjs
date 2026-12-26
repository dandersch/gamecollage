import {machine} from '../native/sparse.mjs';

// Header: marker, physics tick, score, live bodies, total spawns, reserved.
// Then five vectors per live body: identity, position, velocity, pivot
// rotation and animated visual position. A removed body leaves no slot.
export const stride = 15;
export const lost = frame => !frame[3] || frame[6] !== 0;

export function start(module, prepare) {
  const guest = machine(module);
  prepare?.(guest);
  const {memory, io, step, wakes} = guest;
  const input = new Uint32Array(memory.buffer, io.value, 1);
  const state = new Float32Array(memory.buffer, io.value + 4, 1023);
  let tick = 70;
  function advance(keys) {
    input[0] = keys;
    step();
    tick += 2;
    const length = 6 + state[3] * stride;
    if (state[0] !== 1234567 || state[1] !== tick || !Number.isInteger(state[3]) || length < 6 || length > state.length)
      throw Error(`Invalid Godot observation at physics tick ${tick}`);
    return state.subarray(0, length);
  }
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
