// One checkpoint, one address space. Both engine threads run inside step;
// the only host call is a diagnostic trap for paths outside this slice.
export function machine(module) {
  return new WebAssembly.Instance(module, {host: {
    miss(address) { throw new RangeError(`Uncaptured address 0x${address.toString(16)}`); },
  }}).exports;
}
