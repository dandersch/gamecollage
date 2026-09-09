// Wrapper around the pinned, unchanged DiabloWeb worker. No WASM patch.
(() => {
  const realNow = performance.now.bind(performance);
  const interval = self.setInterval.bind(self);
  const post = self.postMessage.bind(self);
  let paused = false,
    frozenAt = 0,
    offset = 0,
    frames = 0;
  const clock = () => (paused ? frozenAt : realNow()) - offset;
  Object.defineProperty(performance, "now", { value: clock });
  self.setInterval = (callback, delay, ...args) =>
    interval(() => {
      if (!paused) callback(...args);
    }, delay);
  self.postMessage = (message, ...args) => {
    if (message.action === "render") {
      frames++;
      message.clipTime = clock();
      message.clipFrames = frames;
    }
    post(message, ...args);
  };
  self.addEventListener("message", (event) => {
    const m = event.data;
    if (m.action === "clip-pause") {
      if (m.paused && !paused) {
        frozenAt = realNow();
        paused = true;
      }
      if (!m.paused && paused) {
        offset += realNow() - frozenAt;
        paused = false;
      }
      post({
        action: "clip-ack",
        request: m.request,
        paused,
        frames,
        virtualTime: clock(),
      });
      event.stopImmediatePropagation();
    } else if (
      paused &&
      ["event", "packet", "packetBatch"].includes(m.action)
    ) {
      event.stopImmediatePropagation();
    }
  });
  // The deployed webpack worker embeds its original public path.
  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url, ...args) {
    if (String(url).endsWith("/static/media/DiabloSpawn.9c2373b2.wasm"))
      url = "/games/diablo/DiabloSpawn.wasm";
    return open.call(this, method, url, ...args);
  };
  importScripts("/games/diablo/game.worker.js");
  // Single-player PoC: never contact the upstream multiplayer service.
  self.DApi.use_websocket = (enabled) => {
    if (enabled)
      throw Error("Only Single Player is supported in this collage.");
  };
})();
