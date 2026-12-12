// Feed the upstream folder reader lazy files. Its inline simulator shares
// these exact byte views with rendering, so one trace covers both.
(() => {
  const url = new URL(location.href);
  url.searchParams.set("debug", "1");
  url.searchParams.set("sim", "inline");
  history.replaceState(null, "", url);

  const reads = new Map();
  const misses = [];
  function observe(table, file) {
    const seen = reads.get(file.path);
    const serialOffset = table.serialOffset.bind(table);
    table.serialOffset = (index) => {
      const offset = serialOffset(index);
      if (offset !== null && !seen.has(index)) {
        seen.add(index);
        if (file.ranges && !file.ranges.some(([a, b]) => offset >= a && offset < b)) {
          const miss = `${file.path}:${table.path(index)}`;
          misses.push(miss);
          console.error(`Omitted export read: ${miss}`);
        }
      }
      return offset;
    };
  }

  async function load(file) {
    const path = file.savedLevel ?? file.path;
    const response = await fetch(`data/${path.split("/").map(encodeURIComponent).join("/")}`);
    if (!response.ok) throw Error(`Cannot read ${file.path}: ${response.status}`);
    const buffer = await response.arrayBuffer();
    if (buffer.byteLength !== file.bytes) throw Error(`Wrong size: ${file.path}`);
    if (!reads.has(file.path)) reads.set(file.path, new Set());
    if (!file.ranges) return buffer;

    // UE1 serialized objects can hold absolute offsets. Expand at the original
    // addresses, without copying a single omitted byte from the installation.
    const bytes = new Uint8Array(file.size);
    let cursor = 0;
    for (const [start, end] of file.ranges) {
      bytes.set(new Uint8Array(buffer, cursor, end - start), start);
      cursor += end - start;
    }
    return bytes.buffer;
  }

  window.addEventListener("load", async () => {
    const response = await fetch("scene.json");
    if (!response.ok) throw Error("Cannot load scene.json");
    const { files, libraries, scene } = await response.json();
    window.downloadMoment = () => {
      const bytes = window.captureLevel();
      const link = document.createElement("a");
      link.download = `${scene}.dxs`;
      link.href = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };
    window.packageTrace = () => ({
      scene, misses,
      files: files.filter(f => reads.has(f.path)).map(({ path, sha256 }) => ({
        path, sha256, reads: [...reads.get(path)],
      })),
    });
    const folder = document.getElementById("folder");
    const entries = files.map(file => ({
      name: file.path, savedLevel: file.savedLevel, arrayBuffer: () => load(file),
      observeExports: table => observe(table, file),
    }));
    for (const name of libraries) {
      entries.push({ name, arrayBuffer() { throw Error(`No native library: ${name}`); } });
    }
    document.getElementById("app").classList.add("ui-hidden");
    document.getElementById("show-ui").hidden = true;
    await folder.onchange({ target: { files: entries } });
  });
})();
