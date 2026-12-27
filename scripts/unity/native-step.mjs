import {machine, relocate} from '../native/sparse.mjs';

// Two input axes, one slot per body or trigger, audio cues, camera and phase counters.
export const stride = 12, cameraWords = 11;

export function start(module, length, prepare, tick = 0, {rigid, posePages} = {}) {
  const guest = machine(module, prepare);
  if (posePages) rigid = rigid.map(i => relocate(guest, posePages, i*4)/4);
  const {memory, io, step, wakes} = guest;
  tick += guest.origin?.value ?? 0;
  const state = new Float32Array(memory.buffer, io.value, length);
  // Keep the raw exchange intact for comparisons. Append the same live
  // memory words after a step and after restoring a checkpoint.
  const data = rigid && new Float32Array(memory.buffer);
  const poses = rigid && new Float32Array(length + rigid.length);
  function frame() {
    if (!rigid) return state;
    poses.set(state);
    for (let i = 0; i < rigid.length; i++) poses[length+i] = data[rigid[i]];
    return poses;
  }
  function advance(keys) {
    // Three horizontal values per bank: -1..1 released, 3..5 held.
    state[0] = (keys & 1) - (keys >> 1 & 1) + ((keys & 16) >> 2);
    state[1] = (keys >> 2 & 1) - (keys >> 3 & 1);
    step();
    ++tick;
    // The cut runs at the game's fixed rate. A skipped phase can leave
    // plausible poses for several frames, so check each callback directly.
    if (state.subarray(-4).some(n => n !== tick))
      throw Error(`Unity frame ${tick}: unexpected callback counts ${state.slice(-4)}`);
    return frame();
  }
  advance.guest = guest;
  advance.frame = frame;
  advance.wakes = wakes;
  return advance;
}

export const fallen = frame => frame[3] < -.1;
export const ended = (game, frame) => game === 'rocket' ? frame[18] >= 2 :
  game.startsWith('unity-') ? frame.at(-5) === -1 : game === 'native' && fallen(frame);

export function compare(module, references) {
  let playable = 0, wakes = 0;
  for (const [name, {keys, states}] of Object.entries(references)) {
    const advance = start(module, states[0].length + 2);
    for (let i = 0; i < keys.length; i++) {
      const frame = advance(keys.charCodeAt(i) - 48);
      const words = new Uint32Array(frame.buffer, frame.byteOffset + 8, frame.length - 2);
      const lane = words.findIndex((word, j) => word !== states[i][j]);
      if (lane !== -1) {
        const expected = new Float32Array(new Uint32Array(states[i]).buffer);
        throw Error(`${name} tick ${i}, lane ${lane}: ${frame[lane+2]} vs ${expected[lane]}`);
      }
      playable++;
    }
    if (!advance.wakes.value) throw Error(`${name}: worker never ran`);
    wakes += advance.wakes.value;
  }
  return {steps:playable, wakes};
}
