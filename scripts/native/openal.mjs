// OpenAL sources and Unity one-shots both use a separate gain stage per
// voice. Multiple contacts can play the same sample on a single tick.
export function playBuffer(audio, buffer, { pitch, gain, loop, offset = 0 }) {
  const node = audio.createBufferSource(), volume = audio.createGain();
  node.buffer = buffer;
  node.loop = !!loop;
  node.playbackRate.value = pitch;
  volume.gain.value = gain;
  node.connect(volume).connect(audio.destination);
  node.start(0, offset);
  return { node, volume };
}

// One Web Audio node per playing OpenAL source. The compiler runs the same
// commands without speakers and touches samples only when a voice needs them.
export function mixer(initial, data, audio, clock) {
  const { sources, buffers } = structuredClone(initial);
  const samples = new Map(), playing = new Map();
  const events = new Uint32Array(4096 * 3), values = new Float32Array(events.buffer);
  let count = 0;
  const now = () => audio ? audio.currentTime : clock() / 1000;

  function stop(source) {
    playing.get(source)?.node?.stop();
    playing.delete(source);
  }
  function start(source) {
    stop(source);
    const { buffer } = source;
    const [p, bytes, rate] = buffers[buffer];
    if (!samples.has(buffer)) {
      const raw = data(p, bytes);
      const clip = audio?.createBuffer(1, bytes / 2, rate);
      if (clip) {
        const pcm = new Int16Array(raw.buffer, raw.byteOffset, bytes / 2), channel = clip.getChannelData(0);
        for (let i = 0; i < pcm.length; ++i) channel[i] = pcm[i] / 32768;
      }
      samples.set(buffer, clip);
    }
    const voice = audio && playBuffer(audio, samples.get(buffer), source);
    playing.set(source, { ...voice, time: now(), duration: bytes / (2 * rate) });
  }

  // Integrate the previous pitch up to the instant it changes. Wall time
  // would also advance while the collage has suspended this scene's audio.
  function advance(source) {
    const voice = playing.get(source);
    if (!voice) return;
    const t = now();
    source.offset += (t - voice.time) * source.pitch;
    voice.time = t;
    if (source.loop) source.offset %= voice.duration;
    else if (source.offset >= voice.duration) {
      source.offset = -1;
      playing.delete(source);
    }
  }
  function command(id, property, value = 0) {
    const source = sources[id];
    if (!source || count >= events.length) throw Error(`Invalid OpenAL command on source ${id}`);
    events[count++] = id;
    events[count++] = property;
    values[count++] = value;
    if (property === 0x1012) {
      source.offset = 0;
      start(source);
    } else if (property === 0x1011 || property === 0x1014) {
      source.offset = -1;
      stop(source);
    } else if (property === 0x1003 || property === 0x100a) {
      advance(source);
      const pitch = property === 0x1003;
      source[pitch ? "pitch" : "gain"] = value;
      const voice = playing.get(source);
      if (voice?.node) (pitch ? voice.node.playbackRate : voice.volume.gain).value = value;
    } else throw Error(`Unsupported OpenAL property: ${property}`);
  }
  return {
    api: {
      alSourcef: command,
      alSourcePlay(id) { command(id, 0x1012); },
      alSourceStop(id) { command(id, 0x1014); },
      alSourceRewind(id) { command(id, 0x1011); },
    },
    begin() { count = 0; },
    get commands() { return new Uint8Array(events.buffer, 0, count * 4); },
    resume() {
      for (const source of Object.values(sources)) if (source.offset >= 0) start(source);
    },
    pause() {
      for (const source of playing.keys()) {
        advance(source);
        stop(source);
      }
    },
    snapshot() {
      for (const source of playing.keys()) advance(source);
      return structuredClone({ sources, buffers });
    },
  };
}
