// Compare WebGL with the original Mesa rasterizer, independently of the
// command-stream checks. Only input masks go to Chromium. Neither the raw
// native frames nor the profiling images are part of the served site.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const [root, url] = process.argv.slice(2);
if (!url) throw Error("usage: node verify-gl.mjs BUILD_DIRECTORY SITE_URL");
const pairs = JSON.parse(readFileSync(join(root, "pairs.json")));
const browser = (...args) => execFileSync("agent-browser", ["--session", `raster-${process.pid}`, ...args], {
  encoding: "utf8", maxBuffer: 16 << 20, timeout: 120000,
});

async function render(id, keys) {
  const { graphics } = await import("./gl.mjs");
  const { restore } = await import("./runtime.mjs");
  const state = await (await fetch("scene.json")).json();
  if (state.scene !== id) throw Error(`Wrong scene: ${state.scene}`);
  const module = await WebAssembly.compileStreaming(fetch("data/game.wasm"));
  const image = new Uint8Array(await (await fetch("data/state.bin")).arrayBuffer());
  const canvas = Object.assign(document.createElement("canvas"), { width: state.width, height: state.height });
  const gl = canvas.getContext("webgl2", { alpha: false, antialias: false, preserveDrawingBuffer: true });
  if (!gl) throw Error("WebGL 2 unavailable");
  const game = restore(module, image, state, { graphics, gl });
  for (const mask of keys) game.step(mask);
  game.snapshot(); // Use the offline player's BGRA readback, not an encoded screenshot.
  gl.getExtension("WEBGL_lose_context")?.loseContext();
  return game.pixels.toBase64();
}

let checked = 0;
try {
  browser("open", "about:blank");
  browser("set", "viewport", "720", "480", "2");
  for (const { id } of pairs.flatMap(pair => pair.scenes)) {
    const evidence = join(root, "private", id);
    if (!JSON.parse(readFileSync(join(evidence, "scene.json"))).gpu) continue;
    const branches = JSON.parse(readFileSync(join(evidence, "reference.json")));
    browser("open", new URL(`${id}/`, url).href);
    browser("wait", "--fn", "!!window.sceneState");
    for (const [i, { keys }] of branches.entries()) {
      const reference = readFileSync(join(evidence, `frame-${i}.bgra`));
      const script = `(${render})(${JSON.stringify(id)}, ${JSON.stringify(keys)})`;
      const actual = Buffer.from(JSON.parse(browser("eval", script)), "base64");
      if (actual.length !== reference.length || !actual.length) throw Error("Wrong frame size");
      let error = 0;
      for (let j = 0; j < actual.length; j++) {
        if (j % 4 !== 3) error += Math.abs(actual[j] - reference[j]);
      }
      // Allow filtering and edge differences, but catch the glossy rail
      // getting darkened by the texture (2.7 levels across the image).
      const mean = error / (actual.length / 4 * 3);
      console.log(`${id} branch ${i}: mean absolute RGB error ${mean.toFixed(3)} / 255`);
      if (mean > 1) throw Error("WebGL frame differs from the native reference");
      checked++;
    }
  }
  if (!checked) throw Error("No OpenGL branches found");
} finally {
  browser("close");
}
