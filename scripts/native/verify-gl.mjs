// Compare WebGL with the original Mesa rasterizer, independently of the
// command-stream checks. Only input masks go to Chromium. Neither the raw
// native frames nor the profiling images are part of the served site.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const [root, url] = process.argv.slice(2);
if (!url) throw Error("usage: node verify-gl.mjs BUILD_DIRECTORY SITE_URL");
const pairs = JSON.parse(readFileSync(join(root, "pairs.json")));
const browser = (...args) => execFileSync("agent-browser", ["--session", `raster-${process.pid}`, ...args], {
  encoding: "utf8", maxBuffer: 16 << 20, timeout: 120000,
});

async function* render(id, keys) {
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
  // The streaming path alone can produce the right image. Check that the
  // live game actually submits geometry through reconstructed arrays too.
  let reused = 0, total = 0;
  if (state.gpu.library) {
    const stream = gl.getParameter(gl.VERTEX_ARRAY_BINDING);
    let current = stream;
    const bind = gl.bindVertexArray.bind(gl);
    gl.bindVertexArray = vao => { current = vao; bind(vao); };
    for (const method of ["drawArrays", "drawElements"]) {
      const draw = gl[method].bind(gl);
      gl[method] = (...args) => {
        total++;
        if (current && current !== stream) reused++;
        draw(...args);
      };
    }
  }
  const digest = async bytes => new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)).toHex();
  // Keep a single live game and context across short CDP evaluations.
  // Software rendering a full lap exceeds the per-command timeout.
  const samples = [];
  for (const mask of keys) {
    game.step(mask);
    samples.push([game.ticks, game.watch.map(bytes => bytes.toBase64()),
      await digest(game.submission), game.al ? await digest(game.al.commands) : null]);
    if (samples.length === 200) {
      // Yielding alone leaves the entire GPU queue for the final readback.
      gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
      yield samples.splice(0);
    }
  }
  if (samples.length) yield samples;
  game.snapshot(); // Use the offline player's BGRA readback, not an encoded screenshot.
  gl.getExtension("WEBGL_lose_context")?.loseContext();
  if (state.gpu.library && !reused) throw Error("No reconstructed mesh reached a draw");
  return { pixels: game.pixels.toBase64(), reused, total };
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
    for (const [i, { keys, frames }] of branches.entries()) {
      const reference = readFileSync(join(evidence, `frame-${i}.bgra`));
      browser("eval", `window.branch = (${render})(${JSON.stringify(id)}, ${JSON.stringify(keys)}); void 0`);
      let actual, frame = 0;
      for (;;) {
        const { done, value } = JSON.parse(browser("eval", "window.branch.next()"));
        if (done) {
          if (value.total) console.log(`${id} branch ${i}: ${value.reused}/${value.total} draws reused captured meshes`);
          actual = Buffer.from(value.pixels, "base64");
          break;
        }
        for (const [ticks, spans, graphics, sound] of value) {
          const [clock, state, draw, audio = null] = frames[++frame];
          const hash = createHash("sha256");
          for (const span of spans) hash.update(span, "base64");
          const where = `${id} branch ${i} frame ${frame}`;
          if (ticks !== clock || hash.digest("hex") !== state) {
            throw Error(`${where}: game state or clock differs`);
          }
          if (graphics !== draw) throw Error(`${where}: graphics commands differ`);
          if (sound !== audio) throw Error(`${where}: OpenAL commands differ`);
        }
      }
      if (frame !== keys.length) throw Error("Missing browser frames");
      if (actual.length !== reference.length || !actual.length) throw Error("Wrong frame size");
      let error = 0;
      for (let j = 0; j < actual.length; j++) {
        if (j % 4 !== 3) error += Math.abs(actual[j] - reference[j]);
      }
      // Allow filtering and edge differences, but catch the glossy rail
      // getting darkened by the texture (2.7 levels across the image).
      const mean = error / (actual.length / 4 * 3);
      console.log(`${id} branch ${i}: ${frame} states matched, mean absolute RGB error ${mean.toFixed(3)} / 255`);
      if (mean > 1) throw Error("WebGL frame differs from the native reference");
      checked++;
    }
  }
  if (!checked) throw Error("No OpenGL branches found");
} finally {
  browser("close");
}
