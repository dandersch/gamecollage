import { createHash } from "node:crypto";
import { copyFileSync, cpSync, mkdirSync, readFileSync, readdirSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { basename, dirname, join, resolve } from "node:path";
import { parsePackage } from "../../.cache/deus-ex-web/src/unreal/package.mjs";
import { retained } from "./unreal.mjs";

const engine = resolve(import.meta.dirname, "../../.cache/deus-ex-web");
const [root, scene, output, ...traces] = process.argv.slice(2);
if (!output) throw Error("usage: node deus.mjs GAME MAP OUTPUT [TRACE.json ...]");
const profile = !traces.length;
const observed = new Map();
for (const trace of traces) {
  const capture = JSON.parse(readFileSync(trace));
  if (capture.scene !== scene) throw Error(`Wrong map in ${trace}`);
  for (const file of capture.files) {
    const prev = observed.get(file.path);
    if (prev && prev.sha256 !== file.sha256) throw Error(`Different versions of ${file.path}`);
    if (prev) prev.reads.push(...file.reads);
    else observed.set(file.path, file);
  }
}

const libraries = [], files = [];
let sourceBytes = 0, sourceCount = 0;
for (const dir of ["Maps", "Textures", "System", "Sounds", "Music"]) {
  for (const entry of readdirSync(join(root, dir), { withFileTypes: true })) {
    if (!entry.isFile()) continue;
    const path = `${dir}/${entry.name}`;
    if (dir === "System" && /\.dll$/i.test(path)) libraries.push(path);
    if (!/\.(u|utx|dx|unr|uax|umx|ini|int)$/i.test(path)) continue;
    const size = statSync(join(root, path)).size;
    sourceBytes += size;
    sourceCount++;
    if (dir === "Maps" && path !== `Maps/${scene}.dx`) continue;
    if (!profile && !observed.has(path)) continue;
    files.push({ path, size });
  }
}
if (!files.some(f => f.path === `Maps/${scene}.dx`)) throw Error(`Missing map: ${scene}`);
if (files.length !== observed.size && !profile) throw Error("Trace refers to missing files");
const map = parsePackage(readFileSync(join(root, "Maps", `${scene}.dx`)));
const imports = new Set([...map.imports].map(entry => entry.path.toLowerCase()));

// A fresh destination prevents old packages or profile links surviving a rebuild.
mkdirSync(output);
cpSync(join(engine, "dist"), output, { recursive: true });
copyFileSync(join(engine, "LICENSE"), join(output, "LICENSE"));
copyFileSync(join(import.meta.dirname, "deus-web.js"), join(output, "deus-web.js"));
const index = join(output, "index.html");
writeFileSync(index, readFileSync(index, "utf8").replace("<head>", '<head>\n  <script src="deus-web.js"></script>'));

let outputBytes = 0;
for (const file of files) {
  const source = resolve(root, file.path);
  const target = join(output, "data", file.path);
  mkdirSync(dirname(target), { recursive: true });
  const bytes = readFileSync(source);
  file.sha256 = createHash("sha256").update(bytes).digest("hex");
  if (profile) {
    symlinkSync(source, target);
    file.bytes = bytes.length;
  } else {
    const trace = observed.get(file.path);
    if (trace.sha256 !== file.sha256) throw Error(`Stale trace: ${file.path}`);
    let data = bytes;
    if (/\.(u|utx|uax)$/i.test(file.path)) {
      const pkg = parsePackage(bytes);
      const name = basename(file.path).replace(/\.[^.]+$/, "");
      const ranges = retained(bytes.length, pkg.exports, trace.reads, name, imports);
      if (ranges.length !== 1 || ranges[0][1] !== bytes.length) {
        file.ranges = ranges;
        data = Buffer.concat(ranges.map(([start, end]) => bytes.subarray(start, end)));
      }
    }
    writeFileSync(target, data);
    file.bytes = data.length;
  }
  outputBytes += file.bytes;
}
writeFileSync(join(output, "scene.json"), JSON.stringify({ scene, profile, sourceBytes, sourceCount, outputBytes, files, libraries }));
console.log(`${scene}: ${files.length}/${sourceCount} files, ${outputBytes}/${sourceBytes} bytes`);
