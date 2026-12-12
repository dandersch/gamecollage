import { copyFileSync, cpSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { packFiles } from "./blocks.mjs";

const [root, out, recipe = join(import.meta.dirname, "pairs.json")] = process.argv.slice(2);
if (!out) throw Error("usage: node compose.mjs SCENES NEW_DESTINATION [RECIPE.json]");
const web = resolve(import.meta.dirname, "../../web");
const pairs = JSON.parse(readFileSync(recipe));
const scenes = new Map();
for (const pair of pairs) {
  if (pair.scenes.length !== 2) throw Error("Each collage needs two scenes");
  for (const scene of pair.scenes) {
    if (!/^[a-z0-9-]+$/.test(scene.id)) throw Error(`Invalid id: ${scene.id}`);
    const dir = resolve(root, scene.id);
    const entries = readdirSync(dir, { recursive: true, withFileTypes: true });
    if (entries.some(f => f.isSymbolicLink())) {
      throw Error(`Refusing to publish links in ${scene.id}`);
    }
    const godot = scene.entry.startsWith("res://");
    const report = JSON.parse(readFileSync(join(dir, godot ? "godot.pck.json" : "scene.json")));
    if (report.profile || report.scene !== scene.entry) throw Error(`Wrong build: ${scene.id}`);
    if ((scene.moment || scene.approach) && !(godot ? report.spawn : report.files.some(f => f.savedLevel))) {
      throw Error(`Missing moment: ${scene.id}`);
    }
    delete scene.moment; // The original save path belongs only in the local recipe.
    delete scene.pack;
    delete scene.approach;
    scene.cover = readdirSync(dir).includes("cover.webp");
    const files = entries.filter(f => f.isFile()).map(f => join(f.parentPath, f.name))
      .filter(path => ["godot.pck", "godot.wasm"].includes(relative(dir, path)) || path.startsWith(join(dir, "data/")));
    scenes.set(scene.id, { dir, files });
  }
}

mkdirSync(out);
cpSync(join(web, "slices"), out, { recursive: true });
copyFileSync(join(web, "bridge.js"), join(out, "bridge.js"));
const archive = packFiles([...scenes.values()].flatMap(scene => scene.files), join(out, "blocks"));
for (const pair of pairs) {
  for (const scene of pair.scenes) {
    scene.bytes = scenes.get(scene.id).files.reduce((total, path) => total + archive.get(path).bytes, 0);
  }
}
for (const [id, { dir, files }] of scenes) {
  cpSync(dir, join(out, id), { recursive: true, filter: path => !archive.has(path) });
  const index = Object.fromEntries(files.map(path => [
    relative(dir, path).split("/").map(encodeURIComponent).join("/"), archive.get(path),
  ]));
  writeFileSync(join(out, id, "archive.js"), `installArchive(${JSON.stringify(index)});`);
  const target = join(out, id, "index.html");
  const html = readFileSync(target, "utf8");
  if (html.includes("deus-web.js")) {
    copyFileSync(join(out, "source.html"), join(out, id, "source.html"));
    copyFileSync(join(out, "style.css"), join(out, id, "style.css"));
  }
  writeFileSync(target, html.replace("<head>", `<head>
    <script src="../bridge.js"></script>
    <script src="../blocks.js"></script>
    <script src="archive.js"></script>
    <script src="../frame.js"></script>`));
}
writeFileSync(join(out, "pairs.json"), JSON.stringify(pairs));
