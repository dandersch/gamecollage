import {machine, relocate} from '../native/sparse.mjs';

// Header: marker, physics tick, score, live bodies, total spawns, reserved.
// Then five vectors per live body: identity, position, velocity, pivot
// rotation and animated visual position. A removed body leaves no slot.
export const stride = 15;
export function lost(frame) {
  if (frame[0] === 1234569) return !!frame[8];
  if (frame[0] === 1234568) return frame[3] <= 0 || frame[10] < -5;
  return !frame[3] || frame[6] !== 0;
}

export function finished(frame) {
  return lost(frame) || (frame[0] === 1234568 && [15,18,21,24].every(i => frame[i] < 0));
}

// A speculative frame must be safe to render. The rooftop actor list and
// the FPS effect list can grow or shrink independently of the opening pose.
export function renderable(frame, stage) {
  if (frame[0] !== stage.frame[0]) return false;
  if (stage.slots !== undefined) return frame.length === stage.frame.length;
  if (!stage.weapons) return Number.isInteger(frame[3]);
  const effects = 15 + stage.enemies*3 + 12*(1 + stage.world.filter(p => p.slot !== undefined).length);
  if (!stage.weapons[frame[4]] || frame.length < effects || (frame.length-effects) % 15) return false;
  for (let i = effects; i < frame.length; i += 15) {
    if (!stage.sprites[frame[i]]?.images[frame[i+1]]) return false;
  }
  return true;
}

export function observe(state, frame, stage, sound) {
  if (frame[0] === 1234569) {
    // The live matrix buffer is overwritten on the next step. Keep a copy
    // of just the mixer channels to detect one-shots between paints.
    const channels = frame.slice(21 + stage.slots*12, frame[2]);
    if (sound) for (let i = 0; i < channels.length; i += 3) {
      const id = channels[i];
      if (id >= 0 && !stage.loops[id] && (state.channels[i] !== id || state.channels[i+1] !== channels[i+1]))
        sound(id, channels[i+1], 10**(channels[i+2]/20));
    }
    state.channels = channels;
    state.pose = frame;
    state.entities = [{controlled:true, position:{x:frame[3], y:frame[4], z:frame[5]}}];
    state.score = frame[7];
    return;
  }
  if (frame[0] === 1234568) {
    // Health, weapon and cooldown; audio cue, pitch and footstep pause;
    // camera pose, then one health vector per original drone slot.
    state.pose = frame;
    state.health = frame[3];
    state.entities = [{controlled:true, position:{x:frame[9], y:frame[10], z:frame[11]}}];
    state.score = 0;
    for (let i = 0; i < stage.enemies; i++) if (frame[15 + 3*i] < 0) state.score++;
    if (frame[6]) sound?.(frame[6]-1, frame[7], 10**(-10/20));
    return;
  }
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

export function start(module, prepare, offset = 0, {poseWords, poseFlags = [], posePages} = {}) {
  const guest = machine(module, prepare);
  if (posePages) {
    poseWords = poseWords.map(i => relocate(guest, posePages, i*4)/4);
    poseFlags = poseFlags.map(([slot, address, live]) => [slot, relocate(guest, posePages, address), live]);
  }
  const {memory, io, step, wakes} = guest;
  offset += guest.origin?.value ?? 0;
  const input = new Uint32Array(memory.buffer, io.value, 1);
  const state = new Float32Array(memory.buffer, io.value + 4, 1023);
  const length = () => state[0] === 1234567 ? 6 + state[3]*stride : state[2];
  const floats = poseWords && new Float32Array(memory.buffer);
  const bytes = poseWords && new Uint8Array(memory.buffer);
  function frame() {
    const raw = state.subarray(0, length());
    if (!poseWords) return raw;
    // Presentation only: retain the matrices with each timeline entry,
    // without modifying the guest's exchange page or observation length.
    const result = new Float32Array(raw.length + poseWords.length);
    result.set(raw);
    for (let i = 0; i < poseWords.length; i++) result[raw.length+i] = floats[poseWords[i]];
    for (const [slot, address, live] of poseFlags) {
      if (bytes[address] !== live) result.fill(0, slot, slot+12);
    }
    return result;
  }
  function advance(keys) {
    input[0] = keys;
    step();
    const arena = state[0] === 1234567;
    const tick = (35 + ++offset) * (arena ? 2 : 1);
    const n = length();
    const minimum = arena ? 6 : state[0] === 1234568 ? 39 : state[0] === 1234569 ? 21 : Infinity;
    if (state[1] !== tick || !Number.isInteger(n) || n < minimum || n > state.length)
      throw Error(`Invalid Godot observation at physics tick ${tick}`);
    return frame();
  }
  advance.guest = guest;
  advance.frame = frame;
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
