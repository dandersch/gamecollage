// Evaluated by the build driver in a standalone browser tab. These samples
// come from the running simulation, not from the input or rendering layer.
window.sample = () => {
  if (window.sceneState) return sceneState;
  const state = window.deusExViewer?.status();
  if (!state?.ready) return null;
  if (state.mode !== "play" || state.runtimeError || state.renderErrors.length) {
    throw Error(JSON.stringify([state.mode, state.runtimeError, state.renderErrors]));
  }
  return {
    scene: state.map, tick: state.frame, position: state.gameplay.player.position,
    triangles: state.triangles, textures: state.textures,
  };
};
window.probe = async () => {
  const start = sample();
  const canvas = document.querySelector("#scene, #canvas");
  const send = type => canvas.dispatchEvent(new KeyboardEvent(type, {
    code: "KeyW", key: "w", keyCode: 87, which: 87, bubbles: true, cancelable: true,
  }));
  send("keydown");
  try {
    while (sample().tick < start.tick + 45) await new Promise(requestAnimationFrame);
  } finally {
    send("keyup");
  }
  return { start, end: sample() };
};
void 0;
