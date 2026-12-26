// The only host call is a diagnostic trap for paths outside this slice.
export function start(module) {
  const {memory, io, step} = new WebAssembly.Instance(module, {host: {
    miss(address) { throw new RangeError(`Uncaptured address 0x${address.toString(16)}`); },
  }}).exports;
  const state = new Float32Array(memory.buffer, io.value, 43);
  let tick = 0;
  return keys => {
    state[0] = (keys & 1) - (keys >> 1 & 1);
    state[1] = (keys >> 2 & 1) - (keys >> 3 & 1);
    step();
    ++tick;
    // The cut runs at the game's fixed rate. A skipped phase can leave
    // plausible poses for several frames, so check each callback directly.
    if (state[24] !== tick || state[25] !== tick || state[26] !== tick || state[27] !== tick)
      throw Error(`Unity frame ${tick}: unexpected callback counts ${state.slice(24,28)}`);
    return state;
  };
}

export const fallen = frame => frame[3] < -.1;

export function compare(module, references) {
  let playable = 0;
  for (const [name, {keys, states}] of Object.entries(references)) {
    const advance = start(module);
    for (let i = 0; i < keys.length; i++) {
      const frame = advance(keys.charCodeAt(i) - 48);
      const words = new Uint32Array(frame.buffer, frame.byteOffset + 8, frame.length - 2);
      const lane = words.findIndex((word, j) => word !== states[i][j]);
      if (lane !== -1) {
        const expected = new Float32Array(new Uint32Array(states[i]).buffer);
        throw Error(`${name} tick ${i}, lane ${lane}: ${frame[lane+2]} vs ${expected[lane]}`);
      }
      playable++;
      if (fallen(frame)) break;
    }
  }
  return playable;
}
