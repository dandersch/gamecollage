// Native Neverball's existing JS audio ABI; no engine source modifications.
(() => {
  const status = document.getElementById("status");
  // SDL turns blur into FOCUS_LOST, which opens Neverball's pause menu.
  // Focus moving within our host is a clip switch, not a native pause request.
  // Register before the module installs SDL listeners; real tab/window blur
  // while playing still keeps Neverball's upstream pause behavior.
  window.addEventListener(
    "blur",
    (event) => {
      if (!Clip.snapshot().active || parent.document.hasFocus()) {
        event.stopImmediatePropagation();
      }
    },
    true,
  );
  const realNow = performance.now.bind(performance);
  let frozenAt = null,
    offset = 0,
    module,
    paused = false;
  // SDL_GetTicks uses performance.now. Remove inactive time even for <1s switches.
  Object.defineProperty(performance, "now", {
    value: () => (frozenAt ?? realNow()) - offset,
  });
  let context,
    effects,
    music,
    track,
    trackGain,
    trackName,
    musicGeneration = 0;
  const buffers = new Map();
  async function decode(name, data) {
    if (!buffers.has(name)) buffers.set(name, context.decodeAudioData(data));
    return buffers.get(name);
  }
  function fade(value, seconds) {
    if (!trackGain) return;
    trackGain.gain.cancelScheduledValues(context.currentTime);
    trackGain.gain.setValueAtTime(trackGain.gain.value, context.currentTime);
    trackGain.gain.linearRampToValueAtTime(
      value,
      context.currentTime + seconds,
    );
  }
  window.Neverball = {
    audioCanPlayOgg: true,
    audioInit() {
      context = new AudioContext();
      effects = context.createGain();
      music = context.createGain();
      effects.connect(context.destination);
      music.connect(context.destination);
    },
    audioVolume(s, m) {
      effects.gain.value = s;
      music.gain.value = m;
    },
    audioQuit() {
      context?.close();
    },
    async audioPlay(name, data, volume) {
      const buffer = await decode(name, data);
      const source = context.createBufferSource(),
        gain = context.createGain();
      source.buffer = buffer;
      gain.gain.value = volume;
      source.connect(gain);
      gain.connect(effects);
      source.onended = () => gain.disconnect();
      source.start();
    },
    async audioMusicFadeTo(name, data, seconds) {
      if (name === trackName && track) {
        fade(1, seconds);
        return;
      }
      const generation = ++musicGeneration;
      const buffer = await decode(name, data);
      if (generation !== musicGeneration) return;
      track?.stop();
      trackGain?.disconnect();
      track = context.createBufferSource();
      track.buffer = buffer;
      track.loop = true;
      trackName = name;
      trackGain = context.createGain();
      trackGain.gain.value = 0;
      track.connect(trackGain);
      trackGain.connect(music);
      track.start();
      fade(1, seconds);
    },
    audioMusicFadeIn(t) {
      fade(1, t);
    },
    audioMusicFadeOut(t) {
      fade(0, t);
    },
    audioMusicStop() {
      musicGeneration++;
      track?.stop();
      track = null;
      trackName = null;
    },
    refreshReplays() {},
    quit() {
      Clip.fail("Neverball exited. Reload the host to start a new session.");
    },
  };
  async function boot() {
    let warmFrames = 0,
      warmed,
      skipImmediateFrame = false;
    const warmup = new Promise((resolve) => {
      warmed = resolve;
    });
    module = await Neverball_createEmscriptenModule({
      canvas: document.getElementById("canvas"),
      locateFile: (name) => "/games/neverball/" + name,
      print: console.log,
      printErr: console.warn,
      onAbort: (reason) => Clip.fail(reason),
      preMainLoop() {
        // resumeMainLoop invokes one iteration synchronously. Let the host
        // finish switching before doing the next expensive WebGL render.
        if (skipImmediateFrame) {
          skipImmediateFrame = false;
          return false;
        }
      },
      postMainLoop: () => {
        Clip.frame();
        if (++warmFrames === 3) warmed();
      },
      setStatus: (text) => {
        status.textContent = text;
      },
    });
    module.FS.mkdir("/neverball");
    module.FS.mkdir("/neverball/Downloads");
    const response = await fetch("/games/neverball/set-easy.zip");
    if (!response.ok) throw Error("Could not load Neverball Easy assets");
    module.FS.writeFile(
      "/neverball/Downloads/set-easy.zip",
      new Uint8Array(await response.arrayBuffer()),
    );
    module.FS.writeFile(
      "/neverball/Downloads/installed-packages.txt",
      "package set-easy\nfilename set-easy.zip\n",
    );
    module.callMain(["--level", "map-easy/easy.sol"]);
    // Compile shaders and render before declaring the resident game ready.
    await warmup;
    status.textContent = "";
    await Clip.install({
      pause() {
        if (paused) return;
        module.pauseMainLoop();
        frozenAt = realNow();
        paused = true;
      },
      resume() {
        if (!paused) return;
        offset += realNow() - frozenAt;
        frozenAt = null;
        paused = false;
        skipImmediateFrame = true;
        module.resumeMainLoop();
      },
      snapshot() {
        return {
          paused,
          virtualTime: performance.now(),
          heapBytes: module.HEAPU8.length,
        };
      },
    });
  }
  boot().catch((error) => {
    status.textContent = String(error);
    Clip.fail(error);
  });
})();
