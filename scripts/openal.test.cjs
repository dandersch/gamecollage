const { test } = require("node:test");
const assert = require("node:assert/strict");

test("a cut keeps pitch changes, loop position and the remaining tail of a one-shot", async () => {
  const { mixer } = await import("./native/openal.mjs");
  let ms = 0;
  const pcm = new Uint8Array(16000); // One second at 8 kHz, mono, 16 bits.
  const load = state => mixer(state, () => pcm, null, () => ms);
  const live = load({
    buffers: { 1: [0, pcm.length, 8000] },
    sources: {
      1: { buffer: 1, gain: 1, loop: 1, pitch: 1.5, offset: 0.75 },
      2: { buffer: 1, gain: 1, loop: 0, pitch: 2, offset: -1 },
    },
  });
  live.resume();
  ms = 250;
  live.api.alSourcef(1, 0x1003, 0.5); // AL_PITCH, just after the loop wrapped.
  live.api.alSourcePlay(2);
  ms = 500;
  live.pause();
  ms = 3875;
  const cut = live.snapshot();
  assert.equal(cut.sources[1].offset, 0.25);
  assert.equal(cut.sources[2].offset, 0.5);

  const saved = load(cut);
  saved.resume();
  ms += 250;
  const { sources } = saved.snapshot();
  assert.equal(sources[1].offset, 0.375);
  assert.equal(sources[2].offset, -1);
});
