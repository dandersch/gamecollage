// Run in the collage, using normal game inputs. Poll native state rather
// than holding keys for a fixed time on machines with different frame rates.
(async () => {
  const frames = [...document.querySelectorAll("iframe")];
  const docs = frames.map(f => f.contentDocument);
  const [first, second] = frames.map(f => f.dataset.scene);
  const win = id => frames.find(f => f.dataset.scene === id).contentWindow;
  const game = id => win(id).Clip.snapshot();
  const assert = (condition, why) => { if (!condition) throw Error(why); };
  async function until(predicate, why) {
    const end = performance.now() + 30000;
    while (!predicate()) {
      assert(performance.now() < end, `${why}: ${JSON.stringify(Collage.snapshot())}`);
      await new Promise(resolve => setTimeout(resolve, 50));
    }
  }
  const active = id => !Collage.snapshot().busy && game(id).active;
  if (location.protocol === "file:") assert(!navigator.onLine, "Expected an offline browser");
  const pairs = window.collectionFile?.pairs ?? await fetch("pairs.json").then(r => r.json());
  const pair = pairs.find(p => p.id === new URLSearchParams(location.search).get("play"));
  for (const { id, route, axis, target, portable, sound } of pair.scenes) {
    await until(() => active(id), `Activate ${id}`);
    if (portable) assert(game(id).atCut, `${id} advanced before the first input`);
    if (sound) assert(game(id).audio.includes("running"), `${id} has no active audio context`);
    await probe(route ?? [{ keys: "W", axis, target }], win(id));
    await until(() => Collage.snapshot().completed.includes(id), `Finish ${id}`);
  }
  assert(!game(first).heldKeys.length, "Held input survived the automatic cut");
  assert(!document.getElementById("auto").checked, "Expected free play");
  for (let n = 0; n < 6; n++) {
    const [from, to] = n % 2 ? [first, second] : [second, first];
    const w = win(from);
    w.dispatchEvent(new w.KeyboardEvent("keydown", { code: "F1", key: "F1", cancelable: true }));
    await until(() => active(to), "F1 switch");
    const prev = game(from), tick = game(to).tick;
    await until(() => game(to).tick > tick + 3 || game(to).over, "Active engine did not advance");
    // A runner can hit an obstacle during the switches. Exercise Try again
    // and require new simulation ticks rather than accepting a stopped game.
    if (game(to).over) {
      assert(game(to).stopped && !game(to).running, "Expected a terminal state");
      win(to).document.querySelector("#play").click();
      const retry = game(to);
      assert(retry.atCut && retry.running && !retry.over, "Retry did not restore the cut");
      await until(() => game(to).tick > retry.tick + 3, "Retry did not advance");
    }
    const after = game(from);
    assert(after.paused && prev.tick === after.tick && prev.frames === after.frames &&
      prev.virtualTime === after.virtualTime, `Inactive ${from} advanced`);
    assert(after.audio.every(a => a === "suspended"), `Inactive ${from} audible`);
    assert(game(to).audio.every(a => a === "running"), `Active ${to} suspended`);
  }
  frames.forEach((frame, i) => {
    assert(frame.contentDocument === docs[i], "Scene reloaded");
    const state = game(frame.dataset.scene), misses = frame.contentWindow.packageTrace?.().misses;
    assert(!state.error && !state.miss && !state.renderErrors && !misses?.length, JSON.stringify({ state, misses }));
  });
  const blocks = frames.flatMap(f => f.contentWindow.performance.getEntriesByType("resource"))
    .filter(e => e.name.includes("/blocks/"));
  const transferred = blocks.reduce((sum, e) => sum + e.transferSize, 0);
  const cached = blocks.filter(e => e.transferSize === 0).length;
  return { completed: Collage.snapshot().completed, switches: 6, blocks: blocks.length, cached, transferred };
})().then(value => window.result = value, error => window.result = { error: error.message });
// The driver waits for result separately; don't hold a CDP evaluation open.
void 0;
