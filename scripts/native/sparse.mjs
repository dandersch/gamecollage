// One checkpoint, one address space. Both engine threads run inside step;
// the only host call is a diagnostic trap for paths outside this slice.
export function machine(module, prepare) {
  const guest = new WebAssembly.Instance(module, {host: {
    miss(address) { throw new RangeError(`Uncaptured address 0x${address.toString(16)}`); },
  }}).exports;
  prepare?.(guest);
  return guest;
}

// A step returns at a System V call boundary. No SIMD register or flag is
// live across it. Both guest stacks are in linear memory, but the parked
// worker's stack pointer, thread-local base and saved registers are not.
export async function freeze(module, guest, tick) {
  if (!guest.saved_mxcsr) throw Error('Rebuild the slice with worker register exports');
  const base = machine(module);
  const registers = {};
  for (const [name, g] of Object.entries(guest)) {
    if (g instanceof WebAssembly.Global && g.value !== base[name].value) registers[name] = String(g.value);
  }
  // Never mutate the running instance. XOR against a fresh one so that
  // unchanged areas compress to zeros, even for a save made from a save.
  const delta = new Uint32Array(base.memory.buffer), current = new Uint32Array(guest.memory.buffer);
  for (let i = 0; i < delta.length; i++) delta[i] ^= current[i];
  const stream = new Blob([delta]).stream().pipeThrough(new CompressionStream('gzip'));
  const packed = new Uint8Array(await new Response(stream).arrayBuffer());
  return {tick, registers, delta:packed.toBase64()};
}

export async function thaw({registers, delta}) {
  const stream = new Blob([Uint8Array.fromBase64(delta)]).stream().pipeThrough(new DecompressionStream('gzip'));
  const words = new Uint32Array(await new Response(stream).arrayBuffer());
  return guest => {
    const memory = new Uint32Array(guest.memory.buffer);
    if (memory.length !== words.length) throw Error('Save does not match the compiled address space');
    for (let i = 0; i < words.length; i++) memory[i] ^= words[i];
    for (const [name, value] of Object.entries(registers)) {
      const g = guest[name];
      g.value = typeof g.value === 'bigint' ? BigInt(value) : Number(value);
    }
  };
}
