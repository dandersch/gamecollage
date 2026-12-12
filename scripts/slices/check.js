// Run in the collage, using normal game inputs. Poll native state rather
// than holding keys for a fixed time on machines with different frame rates.
(async () => {
  const frames = [...document.querySelectorAll("iframe")];
  const docs = frames.map(f => f.contentDocument);
  const [first, second] = frames.map(f => f.id);
  const win = id => document.getElementById(id).contentWindow;
  const game = id => win(id).Clip.snapshot();
  const assert = (condition, why) => { if (!condition) throw Error(why); };
  async function until(predicate, why) {
    const end = performance.now() + 30000;
    while (!predicate()) {
      assert(performance.now() < end, `${why}: ${JSON.stringify(Collage.snapshot())}`);
      await new Promise(resolve => setTimeout(resolve, 50));
    }
  }
  function send(id, type, code = "KeyW") {
    const w = win(id), keyCode = code === "F1" ? 112 : code.charCodeAt(3);
    w.document.querySelector("#canvas, #scene").dispatchEvent(new w.KeyboardEvent(type, {
      code, key: code === "F1" ? code : code[3].toLowerCase(), keyCode,
      which: keyCode, bubbles: true, cancelable: true,
    }));
  }
  async function walk(id, predicate, ...codes) {
    if (!codes.length) codes.push("KeyW");
    for (const code of codes) send(id, "keydown", code);
    try { await until(() => predicate(game(id)), `Walk in ${id}`); }
    finally { for (const code of codes) send(id, "keyup", code); }
  }
  const active = id => !Collage.snapshot().busy && game(id).active;
  const cut = () => active(second);
  if (first === "training") {
    await walk(first, s => s.position[0] > -243);
    const w = win(first), canvas = w.document.querySelector("#scene");
    for (const type of ["pointerdown", "pointerup"]) {
      canvas.dispatchEvent(new w.PointerEvent(type, { button: 2, bubbles: true,
        clientX: canvas.clientWidth / 2, clientY: canvas.clientHeight / 2 }));
    }
    await until(() => w.deusExViewer.status().gameplay.doors.movers
      .some(m => m.name === "DeusExMover16" && m.alpha === 1), "Open the Training door");
  }
  await walk(first, cut);
  assert(!game(first).heldKeys.length, "Held input survived the automatic cut");
  if (second === "island") {
    // The initial camera faces diagonally across the L-shaped dock. Follow
    // the two legs, then stop and let Paul approach instead of running past.
    await walk(second, s => s.position[0] > -2610 || s.conversation, "KeyW", "KeyD");
    await walk(second, s => s.position[1] < 9190 || s.conversation, "KeyW", "KeyA");
    await until(() => Collage.snapshot().completed.length === 2, "Meet Paul");
  } else await walk(second, () => Collage.snapshot().completed.length === 2);
  assert(!document.getElementById("auto").checked, "Expected free play");
  for (let n = 0; n < 6; n++) {
    const [from, to] = n % 2 ? [first, second] : [second, first];
    send(from, "keydown", "F1");
    await until(() => active(to), "F1 switch");
    const prev = game(from), tick = game(to).tick;
    await until(() => game(to).tick > tick + 3, "Active engine did not advance");
    const after = game(from);
    assert(after.paused && prev.tick === after.tick && prev.frames === after.frames &&
      prev.virtualTime === after.virtualTime, `Inactive ${from} advanced`);
    assert(after.audio.every(a => a === "suspended"), `Inactive ${from} audible`);
    assert(game(to).audio.every(a => a === "running"), `Active ${to} suspended`);
  }
  frames.forEach((frame, i) => {
    assert(frame.contentDocument === docs[i], "Scene reloaded");
    const state = game(frame.id), misses = frame.contentWindow.packageTrace?.().misses;
    assert(!state.error && !state.renderErrors && !misses?.length, JSON.stringify({ state, misses }));
  });
  return { completed: Collage.snapshot().completed, switches: 6 };
})().then(value => window.result = value, error => window.result = { error: error.message });
// The driver waits for result separately; don't hold a CDP evaluation open.
void 0;
