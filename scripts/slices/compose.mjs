import { copyFileSync, cpSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { gzipSync } from "node:zlib";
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
    if (scene.unity) {
      // A single Unity cut already contains its runtime, Wasm and resources.
      // Keep it self-contained, including when the user saves it again.
      const html = readFileSync(join(dir, "index.html"), "utf8");
      const cut = html.match(/<script id="data" type="application\/json">(.*?)<\/script>/s);
      const credits = html.match(/<script id="credits" type="text\/plain">(.*?)<\/script>/s);
      if (!cut || !credits || JSON.parse(cut[1]).game !== scene.entry) throw Error(`Wrong Unity cut: ${scene.id}`);
      scene.cover = scene.portable = true;
      scene.bytes = Buffer.byteLength(html);
      scenes.set(scene.id, { dir, files: [], html, credits: credits[1] });
      continue;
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
    if (scene.unity) continue;
    scene.bytes = scenes.get(scene.id).files.reduce((total, path) => total + archive.get(path).bytes, 0);
  }
}
for (const [id, { dir, files, html: standalone }] of scenes) {
  if (standalone) {
    mkdirSync(join(out, id));
    copyFileSync(join(dir, "cover.webp"), join(out, id, "cover.webp"));
    writeFileSync(join(out, id, "index.html"), standalone.replace("<body>", `<body>
      <script src="../bridge.js"></script><script src="../frame.js"></script>`));
    continue;
  }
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

// A file:// page can't fetch neighboring modules or blocks. Embed the
// same player and compressed payload used by a single moment, inside
// same-origin srcdoc frames so the normal switch and pause logic still runs.
if (pairs.every(pair => pair.scenes.every(scene => scene.portable))) {
  const { embed } = await import("../native/play.mjs");
  const text = name => readFileSync(join(out, name), "utf8");
  const bridge = `${text("bridge.js")}\n${text("frame.js")}`;
  const frames = {}, covers = {}, licenses = new Set();
  for (const [id, { dir, files, html, credits }] of scenes) {
    covers[id] = `data:image/webp;base64,${readFileSync(join(dir, "cover.webp"), "base64")}`;
    if (html) {
      frames[id] = html.replace("<body>", () => `<body><script>${bridge}</script>`);
      licenses.add(credits);
      continue;
    }
    const payload = { state: JSON.parse(text(`${id}/scene.json`)) };
    for (const file of files) {
      const name = relative(join(dir, "data"), file);
      const bytes = readFileSync(file);
      if (name === "licenses.txt") licenses.add(bytes.toString());
      payload[name] = gzipSync(bytes).toString("base64");
    }
    frames[id] = readFileSync(join(dir, "index.html"), "utf8").replace(
      '<script type="module" src="play.mjs"></script>',
      () => `<script>${bridge}</script><script type="module">${embed(payload)}</script>`);
  }
  const data = JSON.stringify({ pairs, covers, frames, licenses: [...licenses].join("\n\n") }).replaceAll("<", "\\u003c");
  const html = text("index.html")
    .replace('<link rel="stylesheet" href="style.css" />', () => `<style>${text("style.css")}</style>`)
    .replace('<script src="player.js" type="module"></script>',
      () => `<script type="module">window.collectionFile = ${data};\n${text("player.js")}</script>`);
  writeFileSync(join(out, "collection.html"), html);
}
