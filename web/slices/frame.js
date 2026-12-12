// Both of these builds simulate on the page's animation frame. Run this
// before either engine caches the scheduler or clock. No workers tick a game.
(() => {
  const realFrame = requestAnimationFrame.bind(window);
  const realNow = performance.now.bind(performance);
  const epoch = Date.now() - realNow();
  let frozen = null, idle = 0, pending = false, serial = 0;
  const now = () => (frozen ?? realNow()) - idle;
  Object.defineProperty(performance, "now", { value: now });
  Date.now = () => Math.floor(epoch + now());

  const callbacks = new Map();
  function schedule() {
    if (pending || frozen !== null || !callbacks.size) return;
    pending = true;
    realFrame(time => {
      pending = false;
      if (frozen !== null) return;
      Clip.frame();
      for (const id of [...callbacks.keys()]) {
        const callback = callbacks.get(id);
        if (!callback) continue;
        callbacks.delete(id);
        callback(time - idle);
      }
    });
  }
  window.requestAnimationFrame = callback => {
    callbacks.set(++serial, callback);
    schedule();
    return serial;
  };
  window.cancelAnimationFrame = id => callbacks.delete(id);

  let conversation = null;
  function state() {
    if (window.sceneState) return window.sceneState;
    const s = window.deusExViewer?.status();
    if (!s?.ready) return;
    if (s.mode !== "play" || !s.gameplay?.player) {
      throw Error(document.querySelector("#notes")?.textContent || "Play mode unavailable");
    }
    return {
      scene: s.map, tick: s.frame, position: s.gameplay.player.position, conversation,
      error: s.runtimeError, renderErrors: s.renderErrors.length,
    };
  }

  let warm = 0;
  async function boot() {
    const failure = document.querySelector("#status-notice")?.textContent;
    if (failure) return Clip.fail(failure);
    if (document.querySelector("#gate-title")?.textContent.startsWith("Could not")) {
      return Clip.fail(document.querySelector("#gate-message").textContent);
    }
    const sample = state();
    if (sample?.error) return Clip.fail(sample.error);
    // Let Godot's opening camera interpolation settle before freezing.
    if (sample?.position && (window.sceneState ? sample.tick >= 48 : ++warm >= 3)) {
      if (window.deusExViewer) {
        const observe = async () => {
          const probe = await deusExViewer.conversationProbe();
          conversation = probe?.conPlay?.con ?? null;
        };
        await observe();
        setInterval(() => { if (frozen === null) observe(); }, 150);
      }
      Clip.install({
        pause() { frozen = realNow(); },
        resume() {
          idle += realNow() - frozen;
          frozen = null;
          schedule();
        },
        snapshot: () => ({ paused: frozen !== null, virtualTime: now(), ...state() }),
      });
    } else realFrame(boot);
  }
  realFrame(boot);
})();
