// DiabloWeb's DApi worker protocol, without its React launcher.
(() => {
  const canvas = document.getElementById("canvas"),
    status = document.getElementById("status");
  const context = canvas.getContext("2d");
  const audio = new AudioContext(),
    sounds = new Map();
  const worker = new Worker("/diablo-worker.js");
  let paused = false,
    virtualTime = 0,
    workerFrames = 0,
    request = 0,
    ready = false,
    loaded = false;
  let currentSave = null;
  let preset = null;
  const pending = new Map();
  function setPaused(value) {
    return new Promise((resolve, reject) => {
      const id = ++request;
      const timeout = setTimeout(() => {
        pending.delete(id);
        reject(Error("Diablo worker pause timed out"));
      }, 10000);
      pending.set(id, (message) => {
        clearTimeout(timeout);
        resolve(message);
      });
      worker.postMessage({ action: "clip-pause", paused: value, request: id });
    });
  }
  function soundEntry(buffer) {
    return {
      buffer,
      gain: audio.createGain(),
      pan: audio.createStereoPanner(),
      source: null,
      generation: 0,
    };
  }
  function stop(sound) {
    if (!sound) return;
    sound.generation++;
    sound.source?.stop();
    sound.source?.disconnect();
    sound.source = null;
  }
  const soundAPI = {
    create_sound_raw(id, data, length, channels, rate) {
      const buffer = audio.createBuffer(channels, length, rate);
      for (let i = 0; i < channels; i++)
        buffer
          .getChannelData(i)
          .set(data.subarray(i * length, (i + 1) * length));
      sounds.set(id, soundEntry(Promise.resolve(buffer)));
    },
    create_sound(id, data) {
      // Decode failures are silent, not unhandled runtime failures.
      const buffer = audio
        .decodeAudioData(data.slice().buffer)
        .catch((error) => {
          console.warn("Diablo sound decode", error);
          return null;
        });
      sounds.set(id, soundEntry(buffer));
    },
    duplicate_sound(id, source) {
      if (sounds.has(source))
        sounds.set(id, soundEntry(sounds.get(source).buffer));
    },
    play_sound(id, volume, pan, loop) {
      const sound = sounds.get(id);
      if (!sound) return;
      stop(sound);
      const generation = sound.generation;
      sound.gain.gain.value = 2 ** (volume / 1000);
      sound.pan.pan.value = 1 - 2 / (1 + 2 ** (pan / 1000));
      sound.buffer.then((buffer) => {
        if (!buffer || sound.generation !== generation) return;
        const source = audio.createBufferSource();
        source.buffer = buffer;
        source.loop = !!loop;
        source
          .connect(sound.gain)
          .connect(sound.pan)
          .connect(audio.destination);
        sound.source = source;
        source.start();
      });
    },
    set_volume(id, volume) {
      const sound = sounds.get(id);
      if (sound) sound.gain.gain.value = 2 ** (volume / 1000);
    },
    stop_sound(id) {
      stop(sounds.get(id));
    },
    delete_sound(id) {
      const sound = sounds.get(id);
      stop(sound);
      sound?.gain.disconnect();
      sound?.pan.disconnect();
      sounds.delete(id);
    },
  };
  function render(batch) {
    for (const image of batch.images) {
      const pixels = context.createImageData(image.w, image.h);
      pixels.data.set(image.data);
      context.putImageData(pixels, image.x, image.y);
    }
    context.save();
    if (batch.clip) {
      const c = batch.clip;
      context.beginPath();
      context.rect(c.x0, c.y0, c.x1 - c.x0, c.y1 - c.y0);
      context.clip();
    }
    context.font = "bold 13px Times New Roman";
    for (const t of batch.text) {
      context.fillStyle = `#${t.color.toString(16).padStart(6, "0")}`;
      context.fillText(t.text, t.x, t.y + 22);
    }
    context.restore();
  }
  worker.onmessage = ({ data: m }) => {
    switch (m.action) {
      case "clip-ack":
        paused = m.paused;
        virtualTime = m.virtualTime;
        workerFrames = m.frames;
        pending.get(m.request)?.(m);
        pending.delete(m.request);
        break;
      case "render":
        render(m.batch);
        Clip.frame();
        virtualTime = m.clipTime;
        workerFrames = m.clipFrames;
        preset?.frame(virtualTime, ready && Clip.snapshot().active);
        if (loaded && !ready) {
          ready = true;
          status.textContent = "";
          Clip.install({
            pause: () => setPaused(true),
            resume: () => setPaused(false),
            snapshot: () => ({
              paused,
              virtualTime,
              workerFrames,
              currentSave,
              preset: preset?.snapshot() ?? { state: "none" },
            }),
          }).catch((e) => Clip.fail(e));
        }
        break;
      case "loaded":
        loaded = true;
        break;
      case "audio":
        soundAPI[m.func]?.(...m.params);
        break;
      case "audioBatch":
        for (const item of m.batch) soundAPI[item.func]?.(...item.params);
        break;
      case "current_save":
        currentSave = m.name;
        break;
      case "progress":
        if (!ready) status.textContent = `Diablo · ${m.text}`;
        break;
      case "failed":
      case "error":
        Clip.fail(m.error);
        break;
      case "exit":
        Clip.fail("Diablo exited. Reload to start again.");
        break;
      // Native files remain in the resident worker Map; no disk persistence needed.
      case "fs":
      case "keyboard":
      case "cursor":
        break;
    }
  };
  worker.onerror = (event) => Clip.fail(event.message);
  const call = (func, ...params) =>
    worker.postMessage({ action: "event", func, params });
  // Stop the one-time menu attempt if the user takes over. Synthetic preset
  // events go straight to the worker and never pass through these listeners.
  for (const type of ["keydown", "mousedown"])
    canvas.addEventListener(type, () => preset?.cancel());
  const mods = (e) =>
    Number(e.shiftKey) | (Number(e.ctrlKey) << 1) | (Number(e.altKey) << 2);
  for (const [type, action] of [
    ["mousemove", 0],
    ["mousedown", 1],
    ["mouseup", 2],
  ]) {
    canvas.addEventListener(type, (e) => {
      e.preventDefault();
      const r = canvas.getBoundingClientRect();
      const x = Math.max(
        0,
        Math.min(639, Math.floor(((e.clientX - r.left) * 640) / r.width)),
      );
      const y = Math.max(
        0,
        Math.min(479, Math.floor(((e.clientY - r.top) * 480) / r.height)),
      );
      call("DApi_Mouse", action, [1, 4, 2][e.button] || 1, mods(e), x, y);
    });
  }
  canvas.addEventListener("keydown", (e) => {
    e.preventDefault();
    call("DApi_Key", 0, mods(e), e.keyCode);
    if (e.key.length === 1) call("DApi_Char", e.key.charCodeAt(0));
    else if (["Enter", "Backspace"].includes(e.key))
      call("DApi_Char", e.keyCode);
  });
  canvas.addEventListener("keyup", (e) => {
    e.preventDefault();
    call("DApi_Key", 1, mods(e), e.keyCode);
  });
  fetch("/games/diablo/spawn.mpq")
    .then((r) => {
      if (!r.ok) throw Error("Cannot load Diablo shareware archive");
      return r.arrayBuffer();
    })
    .then(async (data) => {
      const save = await StartupSave.load("diablo", "spawn0.sv");
      const files = new Map([["spawn.mpq", new Uint8Array(data)]]);
      if (save) {
        files.set("spawn0.sv", save);
        preset = StartupSave.diabloContinue(() => {
          call("DApi_Key", 0, 0, 13);
          call("DApi_Key", 1, 0, 13);
        });
      }
      worker.postMessage(
        {
          action: "init",
          spawn: true,
          offscreen: false,
          mpq: null,
          files,
        },
        [data],
      );
    })
    .catch((e) => Clip.fail(e));
})();
