// Do not renumber exports or relocate serialized data. UE1 lazy arrays store
// absolute offsets. Each range is half-open, in original package coordinates.
export function retained(size, exports, reads, name, imports) {
  const seen = new Set(reads);
  if (!seen.size) return [[0, size]];
  for (const index of seen) {
    if (!Number.isInteger(index) || index < 0 || index >= exports.length) {
      throw Error(`Invalid export ${index} in ${name}`);
    }
  }

  const media = new Set(["Texture", "LodMesh", "Mesh", "Sound", "TextBuffer"]);
  const removed = [...exports].filter((entry, index) => {
    if (seen.has(index) || !entry.serialSize || !media.has(entry.className)) return false;
    const path = `${name}.${entry.path}`.toLowerCase();
    if (imports.has(path)) return false;
    // Fonts, actor skins and sound cues vary with viewport, route and RNG.
    if (/^deusexui\.(font|icons\.|userinterface\.(?!image))/.test(path)) return false;
    if (/^(deusexsounds|infoportraits|dxfonts)\./.test(path)) return false;
    if (/^deusexcharacters\.skins\./.test(path)) return false;
    return true;
  });
  removed.sort((a, b) => a.serialOffset - b.serialOffset);
  const ranges = [];
  let cursor = 0;
  for (const entry of removed) {
    const start = entry.serialOffset, end = start + entry.serialSize;
    if (start < cursor || end > size) throw Error(`Invalid export extent in ${name}`);
    if (start > cursor) ranges.push([cursor, start]);
    cursor = end;
  }
  if (cursor < size) ranges.push([cursor, size]);
  return ranges;
}
