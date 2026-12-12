import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { gzipSync } from "node:zlib";

const hash = data => createHash("sha256").update(data).digest();
const gear = Uint32Array.from({ length: 256 }, (_, i) => hash(Buffer.from([i])).readUInt32LE());

// Cut on content, not absolute offsets. Inserting a resource near the start
// of a pack then leaves most later boundaries intact. The rolling hash loses
// all history after 32 bytes; use its high 16 bits as the boundary signal.
function* chunks(data) {
  let start = 0;
  while (start < data.length) {
    let end = Math.min(start + 16384, data.length), rolling = 0;
    const limit = Math.min(start + 524288, data.length);
    while (end < limit) {
      rolling = (rolling << 1) + gear[data[end++]];
      if (!(rolling >>> 16)) break;
    }
    yield data.subarray(start, end);
    start = end;
  }
}

// Group only chunks with exactly the same readers. Opening one file never
// requires an unrelated file's bytes, even when another scene shares parts.
export function packFiles(paths, destination) {
  const unique = new Map(), files = new Map();
  for (const path of paths) {
    const data = readFileSync(path);
    files.set(path, { size: data.length, bytes: 0, parts: {} });
    let offset = 0;
    for (const chunk of chunks(data)) {
      const id = hash(chunk).toString("hex");
      if (!unique.has(id)) unique.set(id, { chunk, readers: new Map() });
      const { readers } = unique.get(id);
      if (!readers.has(path)) readers.set(path, []);
      readers.get(path).push(offset);
      offset += chunk.length;
    }
  }

  mkdirSync(destination);
  const groups = Map.groupBy(unique.values(), ({ readers }) => JSON.stringify([...readers.keys()]));
  for (const group of groups.values()) {
    let start = 0;
    while (start < group.length) {
      let size = 0, end = start;
      while (end < group.length && size < 4 * 1024 * 1024) size += group[end++].chunk.length;
      const batch = group.slice(start, end);
      const packed = gzipSync(Buffer.concat(batch.map(b => b.chunk)), { level: 4 });
      const key = hash(packed).toString("hex");
      writeFileSync(join(destination, `${key}.bin`), packed);
      let source = 0;
      for (const { chunk, readers } of batch) {
        for (const [path, offsets] of readers) {
          const file = files.get(path);
          if (!file.parts[key]) {
            file.parts[key] = [];
            file.bytes += packed.length;
          }
          for (const offset of offsets) file.parts[key].push([source, offset, chunk.length]);
        }
        source += chunk.length;
      }
      start = end;
    }
  }
  return files;
}
