// Evaluated by the build driver in a standalone browser tab. These samples
// come from the running simulation, not from the input or rendering layer.
window.sample = (game = window) => {
  if (game.sceneState?.error) throw Error(game.sceneState.error);
  if (game.sceneState) return game.sceneState;
  const state = game.deusExViewer?.status();
  if (!state?.ready) return null;
  if (state.mode !== "play" || state.runtimeError || state.renderErrors.length) {
    throw Error(JSON.stringify([state.mode, state.runtimeError, state.renderErrors]));
  }
  return {
    scene: state.map, tick: state.frame, position: state.gameplay.player.position,
    triangles: state.triangles, textures: state.textures,
  };
};
// Use simulation milestones rather than wall-clock key durations. In
// particular, movement per frame changes with software rendering speed.
window.probe = async (steps = [{ keys: "W", ticks: 45 }], game = window) => {
  const read = () => sample(game);
  const start = read();
  const canvas = game.document.querySelector("#scene, #canvas") ?? game.document.querySelector("canvas");
  canvas.focus();
  const send = (type, k) => canvas.dispatchEvent(new game.KeyboardEvent(type, {
    code: k === " " ? "Space" : `Key${k}`, key: k.toLowerCase(), keyCode: k.charCodeAt(0), which: k.charCodeAt(0),
    bubbles: true, cancelable: true,
  }));
  const path = [];
  for (const step of steps) {
    const { keys = "", ticks, axis, target, use, conversation } = step;
    const from = read(), deadline = performance.now() + 45000;
    let done;
    if (use) {
      for (const type of ["pointerdown", "pointerup"]) {
        canvas.dispatchEvent(new game.PointerEvent(type, { button: 2, bubbles: true,
          clientX: canvas.clientWidth / 2, clientY: canvas.clientHeight / 2 }));
      }
      done = () => game.deusExViewer.status().gameplay.doors.movers.some(m => m.name === use && m.alpha === 1);
    } else if (conversation) {
      done = async () => (await game.deusExViewer.conversationProbe())?.conPlay?.con === conversation;
    } else if (ticks > 0) {
      done = () => read().tick >= from.tick + ticks;
    } else if (Number.isFinite(target) && [0, 1, 2].includes(axis)) {
      const direction = Math.sign(target - from.position[axis]);
      done = () => (read().position[axis] - target) * direction >= 0;
    } else throw Error(`Unknown step: ${JSON.stringify(step)}`);

    if (step.click) {
      const rect = canvas.getBoundingClientRect();
      const scale = Math.min(rect.width / canvas.width, rect.height / canvas.height);
      const [x, y] = step.click;
      canvas.dispatchEvent(new game.MouseEvent("click", { bubbles: true,
        clientX: rect.left + rect.width / 2 + (x - canvas.width / 2) * scale,
        clientY: rect.top + rect.height / 2 + (y - canvas.height / 2) * scale }));
    }
    for (const key of keys) send("keydown", key);
    try {
      while (!await done()) {
        if (game.Clip && !game.Clip.snapshot().active) return; // Automatic cut during a held input.
        if (performance.now() > deadline) throw Error(`Unreachable step: ${JSON.stringify({ step, from, at: read() })}`);
        await new Promise(requestAnimationFrame);
      }
    } finally {
      for (const key of keys) send("keyup", key);
    }
    path.push({ step, at: read() });
  }
  return { start, end: read(), path };
};
void 0;
