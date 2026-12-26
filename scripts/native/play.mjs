import { graphics, linkProgram } from "./gl.mjs";
import { replay } from "./replay.mjs";
import { mixer } from "./openal.mjs";
import { restore } from "./runtime.mjs";

// The compiler and the in-game save button use the same player. Include
// the writer itself so even an offline file can make another playable cut.
export function embed(payload) {
  const json = JSON.stringify(payload).replaceAll("<", "\\u003c");
  return [payload.state.gpu?.library ? replay : "", ...(payload.state.gpu ? [linkProgram, graphics] : []), payload.state.openal ? mixer : "",
    restore, play, embed, openScene, `openScene(${json});`].join("\n");
}

async function play(payload) {
  const $ = selector => document.querySelector(selector);
  const shell = $("#screen").outerHTML;
  const prompt = $("#prompt"), canvas = $("#canvas"), notice = $("output");
  async function load(name) {
    if (payload) {
      const stream = new Blob([Uint8Array.fromBase64(payload[name])]).stream();
      return new Uint8Array(await new Response(stream.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer());
    }
    const response = await fetch(`data/${name}`);
    if (!response.ok) throw Error(`Missing ${name}`);
    return new Uint8Array(await response.arrayBuffer());
  }
  const [state, code, image, licenses] = await Promise.all([
    payload ? payload.state : fetch("scene.json").then(r => r.json()),
    load("game.wasm"), load("state.bin"), load("licenses.txt"),
  ]);
  const module = await WebAssembly.compile(code);
  const { scene, width, height } = state;
  const keys = Object.keys(state.keys);
  document.title = `${state.game} · ${state.title}`;
  canvas.setAttribute("aria-label", document.title);
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d", { alpha: false });
  const frame = context.createImageData(width, height);
  let gl;
  if (state.gpu) {
    const surface = Object.assign(document.createElement("canvas"), { width, height });
    gl = surface.getContext("webgl2", { alpha: false, antialias: false, preserveDrawingBuffer: true });
    if (!gl) throw Error("This cut needs WebGL 2");
  }
  const effects = state.effects && await load("effects.bin");
  const audio = (effects || state.openal) && new AudioContext();
  const sounds = new Map(), voices = new Map();
  if (effects) await Promise.all(Object.entries(state.effects).map(async ([name, [begin, end]]) => {
    sounds.set(name, await audio.decodeAudioData(effects.slice(begin, end).buffer));
  }));
  let pending;
  function sound(name, volume, offset = 0) {
    const buffer = sounds.get(name);
    if (!buffer) return console.warn(`Uncaptured effect: ${name}`);
    if (offset >= buffer.duration) return;
    // Retigger a repeated effect rather than mixing it with its own tail.
    voices.get(name)?.source.stop();
    const source = audio.createBufferSource(), gain = audio.createGain();
    source.buffer = buffer;
    gain.gain.value = volume;
    source.connect(gain).connect(audio.destination);
    voices.set(name, { source, volume, start: audio.currentTime - offset });
    source.onended = () => { if (voices.get(name)?.source === source) voices.delete(name); };
    source.start(0, offset);
  }
  function tails() {
    return pending ?? [...voices].map(([name, v]) => [name, v.volume, audio.currentTime - v.start]);
  }
  const route = [], clicks = [];
  let game, mask = 0, animation, next, timer, saving = false;

  function draw() {
    if (gl && game.tick > state.cut) {
      context.drawImage(gl.canvas, 0, 0);
    } else {
      const src = game.pixels, dst = frame.data;
      for (let i = 0; i < src.length; i += 4) {
        dst[i] = src[i + 2];
        dst[i + 1] = src[i + 1];
        dst[i + 2] = src[i];
        dst[i + 3] = 255;
      }
      context.putImageData(frame, 0, 0);
    }
    window.sceneState = { scene, tick: game.tick, ticks: game.ticks, position: [game.metric],
      atCut: game.tick === state.cut, saving };
  }

  function wait(message, stopped = false) {
    cancelAnimationFrame(animation);
    mask = 0;
    clicks.length = 0;
    game.al?.pause();
    if (effects && !stopped) {
      pending = game.tick === state.cut ? state.voices ?? [] : tails();
      for (const { source } of voices.values()) source.stop();
      voices.clear();
    }
    window.sceneState.stopped = stopped;
    $("#save").disabled = stopped || saving;
    prompt.textContent = message;
    prompt.hidden = false;
    prompt.disabled = false;
  }

  function restart() {
    route.length = 0;
    game?.al?.pause();
    game = restore(module, image, state, { graphics: state.gpu && graphics, gl, sound, audio });
    draw();
    wait(state.pointer ? "Click the map to play" : "Press a game key to play");
    canvas.focus();
  }

  function animate(time) {
    // Match the guest's clock (not the monitor refresh rate). Never try
    // to catch up a long interval spent with the browser tab hidden.
    if (time >= next) {
      const input = clicks.shift() ?? mask;
      // Count only simulated frames, including the failing one. Keep the
      // reproduction in memory on the hosted site, never in offline files.
      if (!payload) {
        const last = route.at(-1);
        if (last?.[1] === input) last[0]++;
        else route.push([1, input]);
      }
      try {
        const before = game.ticks;
        game.step(input);
        next = Math.max(next, time - 20) + Math.max(1, game.ticks - before);
        draw();
        if (game.ended) return wait("End of run · R to retry", true);
      } catch (error) {
        wait("Outside this cut · R to retry", true);
        window.sceneState.miss = error.message;
        if (!payload) window.sceneState.repro = route.map(([n, bits]) =>
          [n, state.pointer && bits >>> 31 ? { click: [(bits >>> 15) & 32767, bits & 32767] }
            : keys.filter((key, i) => bits & (1 << i)).join("")]);
        console.warn(error, window.sceneState.repro);
        return;
      }
    }
    animation = requestAnimationFrame(animate);
  }

  function resume() {
    if (window.sceneState.stopped) return restart();
    prompt.hidden = true;
    canvas.focus();
    audio?.resume();
    game.al?.resume();
    if (effects) {
      for (const voice of pending) sound(...voice);
      pending = null;
    }
    next = performance.now();
    animate(next);
  }

  async function pack(bytes) {
    const stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream("gzip"));
    return new Uint8Array(await new Response(stream).arrayBuffer()).toBase64();
  }

  async function save() {
    if (window.sceneState.stopped || saving) return;
    $("#save").disabled = window.sceneState.saving = saving = true;
    clearTimeout(timer);
    notice.hidden = false;
    notice.textContent = "Saving moment…";
    try {
      // Capture synchronously at a present boundary, before compression
      // yields to another input event or animation frame.
      const cut = game.snapshot();
      if (effects) cut.state.voices = tails();
      const data = { state: cut.state, "game.wasm": await pack(code),
        "state.bin": await pack(cut.image), "licenses.txt": await pack(licenses) };
      if (effects) data["effects.bin"] = await pack(effects);
      const file = new Blob([
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
        $("style").outerHTML, "<body>", shell, '<script type="module">\n', embed(data), '<\/script></body></html>',
      ], { type: "text/html" });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(file);
      link.download = `${scene}-${cut.state.cut}.html`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      notice.textContent = `Saved frame ${cut.state.cut} · ${Math.ceil(file.size / 1000)} KB · Play offline`;
    } catch (error) {
      notice.textContent = `Could not save: ${error.message}`;
    } finally {
      window.sceneState.saving = saving = false;
      $("#save").disabled = !!window.sceneState.stopped;
      timer = setTimeout(() => notice.hidden = true, 3200);
    }
  }

  window.saveMoment = save;
  if (!window.Clip) {
    $("header").hidden = $("footer").hidden = false;
    $("strong").textContent = `${document.title} · Frame ${state.cut}`;
    $("footer span").textContent = state.hint;
    $("footer a").href = URL.createObjectURL(new Blob([licenses], { type: "text/plain" }));
    $("#save").onclick = save;
    $("#retry").onclick = restart;
  }
  prompt.onclick = resume;
  if (state.pointer) canvas.addEventListener("click", event => {
    if (window.sceneState.stopped) return;
    // Invert object-fit: contain. Neither the letterbox nor menu chrome
    // outside the recipe's playable rectangle should produce SDL events.
    const rect = canvas.getBoundingClientRect();
    const scale = Math.min(rect.width / width, rect.height / height);
    const x = Math.floor((event.clientX - rect.left - rect.width / 2) / scale + width / 2);
    const y = Math.floor((event.clientY - rect.top - rect.height / 2) / scale + height / 2);
    const [left, top, right, bottom] = state.pointer;
    if (x < left || x >= right || y < top || y >= bottom) return;
    clicks.push((0x80000000 | x << 15 | y) >>> 0);
    if (!prompt.hidden) resume();
  });
  function input(event) {
    const down = event.type === "keydown";
    if (down && (event.altKey || event.metaKey || event.ctrlKey || event.repeat)) return;
    const code = event.code || event.key;
    const arrow = { ArrowLeft: 80, ArrowRight: 79, ArrowUp: 82, ArrowDown: 81 }[code];
    const key = arrow ? keys.find(k => state.keys[k][0] === arrow)
      : code === "Space" ? " " : code.replace(/^Key/, "").toUpperCase();
    if (key === "R" && down) return restart();
    if (key === "M" && down) return save();
    if (key === "P" && down && !window.sceneState.stopped) {
      return prompt.hidden ? wait("Paused · P to resume") : resume();
    }
    const i = keys.indexOf(key);
    if (i < 0 || window.sceneState.stopped) return;
    event.preventDefault();
    if (down) mask |= 1 << i;
    else mask &= ~(1 << i);
    if (down && !prompt.hidden) resume();
  }
  addEventListener("keydown", input);
  addEventListener("keyup", input);
  addEventListener("blur", () => { mask = 0; });
  restart();
}

function openScene(payload) {
  play(payload).catch(error => {
    document.querySelector("#prompt").textContent = error.message;
    window.Clip?.fail(error.message);
  });
}

if (typeof window !== "undefined") openScene();
