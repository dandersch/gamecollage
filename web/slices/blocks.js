// Install before the engine. Intercept only the named, whole-file GETs.
// Everything else (including the engine's own renderer modules) is native.
window.installArchive = files => {
  const nativeFetch = window.fetch.bind(window);
  const paths = new Map(Object.entries(files).map(([path, file]) => [new URL(path, location.href).href, file]));
  window.archiveLoaded = 0;
  window.fetch = async (input, options) => {
    const url = typeof input === "string" && new URL(input, location.href).href;
    const file = paths.get(url);
    if (!file || options) return nativeFetch(input, options);
    const output = new Uint8Array(file.size);
    const parts = Object.entries(file.parts);
    async function load() {
      while (parts.length) {
        const [key, copies] = parts.pop();
        const response = await nativeFetch(`../blocks/${key}.bin`, { cache: "force-cache" });
        if (!response.ok) throw Error(`Cannot read ${input}: ${response.status}`);
        const compressed = await response.arrayBuffer();
        const stream = new Response(compressed).body.pipeThrough(new DecompressionStream("gzip"));
        const bytes = new Uint8Array(await new Response(stream).arrayBuffer());
        for (const [from, to, size] of copies) {
          output.set(new Uint8Array(bytes.buffer, from, size), to);
        }
        window.archiveLoaded += compressed.byteLength;
      }
    }
    await Promise.all(Array.from({ length: Math.min(4, parts.length) }, load));
    const type = input.endsWith(".wasm") ? "application/wasm" : "application/octet-stream";
    return new Response(output, { headers: { "Content-Type": type, "Content-Length": String(file.size) } });
  };
};
