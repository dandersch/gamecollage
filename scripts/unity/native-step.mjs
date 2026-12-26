// The only host call is a diagnostic trap for paths outside this slice.
export function start(module) {
  const {memory, io, step} = new WebAssembly.Instance(module, {host: {
    miss(address) { throw new RangeError(`Uncaptured address 0x${address.toString(16)}`); },
  }}).exports;
  const state = new Float32Array(memory.buffer, io.value, 24);
  return keys => {
    state[0] = (keys & 1) - (keys >> 1 & 1);
    state[1] = (keys >> 2 & 1) - (keys >> 3 & 1);
    step();
    return state;
  };
}

export const fallen = frame => frame[3] < -.1;

export function compare(module, references) {
  let total = 0, playable = 0, drift = 0;
  for (const [name, {keys, states}] of Object.entries(references)) {
    const advance = start(module);
    let ended = false;
    for (let i = 0; i < keys.length; i++) {
      const frame = advance(keys.charCodeAt(i) - 48);
      const words = new Uint32Array(frame.buffer, frame.byteOffset + 8, 20);
      const lane = words.findIndex((word, j) => word !== states[i][j]);
      if (lane !== -1) {
        const expected = new Float32Array(new Uint32Array(states[i]).buffer);
        const message = `${name} tick ${i}, lane ${lane}: ${frame[lane+2]} vs ${expected[lane]}`;
        if (!ended) throw Error(message);
        console.warn('After the fall:', message);
        drift++;
      }
      if (!ended) playable++;
      ended ||= fallen(frame);
      total++;
    }
  }
  return {total, playable, drift};
}
