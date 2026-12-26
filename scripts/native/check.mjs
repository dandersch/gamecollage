// A fresh Wasm instance per branch, including branches excluded from profiling.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { graphics } from "./gl.mjs";
import { restore } from "./runtime.mjs";

const [dir, evidence, mode = "verify", count] = process.argv.slice(2);
const state = JSON.parse(readFileSync(join(dir, "scene.json")));
const hash = bytes => createHash("sha256").update(bytes).digest("hex");
const path = join(evidence, "coverage.bin");
const coverage = mode === "explore" ? readFileSync(path) : new Uint8Array(0x100000);
const traps = mode === "profile" ? new Set() : null;

// There is a 15 MiB gap below the first x86 mapping. Use the top 4 MiB
// for pure library results. Never consult native helpers during verification.
const labels = [...(state.labels ?? [])];
function rasterize(font, text, color) {
  const known = labels.find(l => l.font === font && l.text === text && l.color === color);
  if (known) return [known, readFileSync(join(evidence, `${known.src}.bitmap`))];
  const last = labels.at(-1);
  const src = last ? last.src + last.size : 12 << 20;
  const raw = execFileSync(join(evidence, "..", "label"), [join(evidence, `${font}.font`), String(src), String(color), text]);
  const entry = { font, text, color, src, rgba: raw.readUInt32LE(), w: raw.readUInt32LE(4), h: raw.readUInt32LE(8),
    size: Math.ceil((raw.length - 12) / 4096) * 4096 };
  labels.push(entry);
  writeFileSync(join(evidence, `${src}.bitmap`), raw.subarray(12));
  writeFileSync(join(evidence, "labels.json"), JSON.stringify(labels));
  return [entry, raw.subarray(12)];
}

const effects = new Set(Object.keys(state.effects ?? {}));
async function load(dir) {
  const module = await WebAssembly.compile(readFileSync(join(dir, "data/game.wasm")));
  const image = readFileSync(join(dir, "data/state.bin"));
  const initial = JSON.parse(readFileSync(join(dir, "scene.json")));
  const learn = initial.profile && mode !== "verify";
  function sound(name) {
    if (!learn && !Object.hasOwn(initial.effects ?? {}, name)) throw Error(`Uncaptured effect: ${name}`);
    if (effects.has(name)) return;
    effects.add(name);
    writeFileSync(join(evidence, "effects.json"), JSON.stringify([...effects]));
  }
  return cut => restore(module, cut?.image ?? image, cut?.state ?? initial,
    { graphics, sound, traps, rasterize: learn && initial.gpu && rasterize });
}

function collect(game) {
  const tags = game.coverage;
  for (let j = 0; j < tags.length; j++) coverage[j] = Math.max(coverage[j], tags[j]);
}

function probe(game, plan) {
  let frames = 0;
  for (const [until, mask] of plan) {
    while (!game.ended && (until === null || game.ticks < state.ticks + until)) {
      game.step(mask);
      game.submission; // Include the host's final framebuffer read.
      frames++;
      if (until === null) break; // Exactly one frame, regardless of clock granularity.
    }
  }
  return frames;
}

const fresh = await load(dir);
if (mode === "explore") {
  // Keep the native test routes sealed. Instead, probe the candidate with
  // idling, sustained keys and deterministic chords of varying durations.
  const n = Object.keys(state.keys).length;
  let seed = 1, explored = 0, full;
  const random = max => Math.floor((seed = seed * 16807 % 2147483647) * max / 2147483647);
  const gaps = [];
  for (let i = 0; i <= n + 32; i++) {
    const plan = [];
    if (state.pointer && i) {
      // One click or key tap per burst, separated by release frames.
      // A sustained SDL key does not generate OS auto-repeat events.
      const [left, top, right, bottom] = state.pointer;
      for (let t = 0; t < 4000; t += 250) {
        const x = left + random(right - left), y = top + random(bottom - top);
        const key = i <= n ? i - 1 : random(n);
        const mask = i <= n || random(3) === 0 ? 1 << key : (0x80000000 | x << 15 | y) >>> 0;
        plan.push([null, mask], [t + 250, 0]);
      }
    } else if (i <= n) {
      plan.push([90000, i ? 1 << (i - 1) : 0]);
    } else {
      for (let t = 0; t < 15000;) {
        t = Math.min(t + 100 + random(1400), 15000);
        plan.push([t, (1 << random(n)) | (1 << random(n))]);
      }
    }
    try {
      explored += probe(fresh(), plan);
    } catch (error) {
      // Re-run the *whole* failing path, not just up to the first miss.
      // If the full lift also fails, this is not a repairable omission.
      full ??= await load(evidence);
      const game = full();
      explored += probe(game, plan);
      collect(game);
      gaps.push({ plan, reason: error.message });
    }
  }
  if (gaps.length) {
    writeFileSync(path, coverage);
    writeFileSync(join(evidence, "gaps.json"), JSON.stringify(gaps));
    console.log(`Found ${gaps.length} incomplete paths; first: ${gaps[0].reason}`);
  } else {
    console.log(`Ran ${explored} frames on ${n + 33} additional input branches without a miss`);
  }
} else {
  const checks = JSON.parse(readFileSync(join(evidence, "reference.json")));
  let steps = 0, waits = 0, contentions = 0;
  for (const [i, { keys, frames }] of checks.entries()) {
    if (mode === "profile" && i >= Number(count)) break;
    let game = fresh();
    for (const [j, [ticks, data, pixels, audio, barriers]] of frames.entries()) {
      try {
        if (j) game.step(keys[j - 1]);
        if (state.workers && game.generations !== barriers) throw Error(`Barrier count: ${game.generations} instead of ${barriers}`);
        waits += game.waits;
        contentions += game.contentions;
        // On a GPU the new instance doesn't submit a draw until the next
        // frame. Check the previous command stream before resetting it.
        if (state.gpu && hash(game.submission) !== pixels) throw Error(j ? "Graphics commands differ" : "Frame differs");
        if (j && state.openal && hash(game.al.commands) !== audio) throw Error("OpenAL commands differ");
        // Re-cut twice, including while holding inputs.
        if (mode === "verify" && (j === Math.floor(keys.length / 3) || j === Math.floor(2 * keys.length / 3))) {
          const cut = game.snapshot();
          game = fresh({ image: cut.image, state: JSON.parse(JSON.stringify(cut.state)) });
        }
        if (game.tick !== state.cut + j) throw Error(`Wrong frame: ${game.tick}`);
        if (game.ticks !== ticks) throw Error(`Clock: ${game.ticks} instead of ${ticks}`);
        if (hash(Buffer.concat(game.watch)) !== data) throw Error("Game state differs");
        if (!state.gpu && hash(game.pixels) !== pixels) throw Error("Frame differs");
      } catch (error) {
        throw Error(`Branch ${i}, frame ${j}: ${error.message}`, { cause: error });
      }
    }
    steps += keys.length;
    if (mode === "profile") collect(game);
  }
  if (mode === "profile") {
    writeFileSync(path, coverage);
    writeFileSync(join(evidence, "traps.json"), JSON.stringify([...traps]));
  }
  const output = (state.gpu ? "graphics submissions" : "frames") + (state.openal ? ", OpenAL commands" : "");
  console.log(`Matched ${steps} post-cut ${output}, game objects and clock (${mode})`);
  // Unlike barrier generations, these counts depend on the schedule.
  if (state.workers) console.log(`Cooperative playback: ${waits} condition waits, ${contentions} contended acquisitions`);
}
