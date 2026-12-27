// One checkpoint, one address space. Both engine threads run inside step;
// the only host call is a diagnostic trap for paths outside this slice.
export class CoverageMiss extends RangeError {}

export function machine(module, prepare) {
  const guest = new WebAssembly.Instance(module, {host: {
    miss(address) { throw new CoverageMiss(`Uncaptured address 0x${address.toString(16)}`); },
  }}).exports;
  prepare?.(guest);
  return guest;
}

// Resolve once when the guest opens, never in the rendering loop. Pose
// indices belong to the calibration image, even after repeated repairs.
export function relocate(guest, {image, pages}, address) {
  const offset = address - image;
  return guest.page(BigInt(pages[offset >>> 12])) + (offset & 4095);
}

// A step returns at a System V call boundary. No SIMD register or flag is
// live across it. Both guest stacks are in linear memory, but the parked
// worker's stack pointer, thread-local base and saved registers are not.
export function checkpoint(base, guest) {
  if (!guest.saved_mxcsr) throw Error('Rebuild the slice with worker register exports');
  const registers = {};
  for (const [name, g] of Object.entries(guest)) {
    if (g instanceof WebAssembly.Global && g.value !== base[name].value) registers[name] = String(g.value);
  }
  // Skip equal words before compression. A timeline keeps many of these
  // checkpoints in memory, all relative to the same pristine module.
  const initial = new Uint32Array(base.memory.buffer), current = new Uint32Array(guest.memory.buffer);
  const data = [initial.length];
  let last = 0;
  for (let i = 0; i < initial.length; i++) {
    if (initial[i] === current[i]) continue;
    data.push(i-last, current[i]);
    last = i;
  }
  return {registers, words:new Uint32Array(data)};
}

export function restore({registers, words}) {
  return guest => {
    const memory = new Uint32Array(guest.memory.buffer);
    if (memory.length !== words[0]) throw Error('Save does not match the compiled address space');
    for (let i = 1, at = 0; i < words.length; i += 2) {
      at += words[i];
      memory[at] = words[i+1];
    }
    for (const [name, value] of Object.entries(registers)) {
      const g = guest[name];
      g.value = typeof g.value === 'bigint' ? BigInt(value) : Number(value);
    }
  };
}

export async function freeze(module, guest, tick) {
  const {registers, words} = checkpoint(machine(module), guest);
  const stream = new Blob([words]).stream().pipeThrough(new CompressionStream('gzip'));
  const packed = new Uint8Array(await new Response(stream).arrayBuffer());
  return {tick, registers, delta:packed.toBase64()};
}

export async function thaw({registers, delta}) {
  const stream = new Blob([Uint8Array.fromBase64(delta)]).stream().pipeThrough(new DecompressionStream('gzip'));
  const words = new Uint32Array(await new Response(stream).arrayBuffer());
  return restore({registers, words});
}
