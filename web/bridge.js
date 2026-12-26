// One instance per same-origin iframe. Load before any game script/listener.
(() => {
  let adapter,
    active = false,
    ready = false,
    frames = 0;
  const keys = new Map(),
    buttons = new Map(),
    pointers = new Map(),
    contexts = [];
  const releases = new WeakSet();
  const id =
    new URLSearchParams(location.search).get("id") ||
    window.frameElement?.dataset.scene ||
    location.pathname
      .split("/")
      .pop()
      .replace(/\.html$/, "");
  // Target the sender's own origin, including an inherited srcdoc origin.
  const notify = (type, extra = {}) =>
    parent.postMessage({ clip: true, id, type, ...extra }, "/");

  window.addEventListener(
    "error",
    (event) =>
      notify("error", {
        message: event.message || "Game resource failed to load",
      }),
    true,
  );
  window.addEventListener("unhandledrejection", (event) =>
    notify("error", { message: String(event.reason) }),
  );

  // Engines sometimes resume on any document gesture. Gate those calls too.
  const NativeAudioContext = window.AudioContext || window.webkitAudioContext;
  if (NativeAudioContext) {
    window.AudioContext = class extends NativeAudioContext {
      constructor(options) {
        super(options);
        contexts.push(this);
        if (!active) super.suspend();
      }
      resume() {
        return active ? super.resume() : Promise.resolve();
      }
      close() {
        // SDL may probe one format, close it, then open another context.
        const index = contexts.indexOf(this);
        if (index !== -1) contexts.splice(index, 1);
        return super.close();
      }
    };
    if (window.webkitAudioContext)
      window.webkitAudioContext = window.AudioContext;
  }
  // This PoC is keyboard/mouse only. Polling bypasses DOM focus isolation.
  Object.defineProperty(navigator, "getGamepads", { value: () => [] });

  function input(event) {
    if (releases.has(event)) return;
    if (event.code === "F1" || event.key === "F1") {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (event.type === "keydown" && !event.repeat) parent.Collage?.toggle();
      return;
    }
    if (!active) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    if (event.type === "keydown") keys.set(event.code, event);
    if (event.type === "keyup") keys.delete(event.code);
    if (event.type === "mousedown") buttons.set(event.button, event);
    if (event.type === "mouseup") buttons.delete(event.button);
    if (event.type === "pointerdown") pointers.set(event.pointerId, event);
    if (event.type === "pointerup" || event.type === "pointercancel")
      pointers.delete(event.pointerId);
  }
  for (const type of [
    "keydown",
    "keyup",
    "keypress",
    "mousedown",
    "mouseup",
    "mousemove",
    "click",
    "dblclick",
    "wheel",
    "pointerdown",
    "pointerup",
    "pointercancel",
    "pointermove",
    "touchstart",
    "touchmove",
    "touchend",
  ]) {
    window.addEventListener(type, input, { capture: true, passive: false });
  }
  function releaseInput() {
    for (const e of keys.values()) {
      const up = new KeyboardEvent("keyup", {
        key: e.key,
        code: e.code,
        keyCode: e.keyCode,
        which: e.which,
        bubbles: true,
      });
      releases.add(up);
      (e.target || document).dispatchEvent(up);
    }
    for (const e of pointers.values()) {
      const cancel = new PointerEvent("pointercancel", {
        pointerId: e.pointerId,
        pointerType: e.pointerType,
        bubbles: true,
      });
      releases.add(cancel);
      (e.target || document).dispatchEvent(cancel);
    }
    for (const e of buttons.values()) {
      const up = new MouseEvent("mouseup", { button: e.button, bubbles: true });
      releases.add(up);
      (e.target || document).dispatchEvent(up);
    }
    keys.clear();
    pointers.clear();
    buttons.clear();
  }
  window.Clip = {
    async install(value) {
      adapter = value;
      await adapter.pause();
      await Promise.all(contexts.map((c) => c.suspend()));
      ready = true;
      notify("ready");
    },
    async setActive(value) {
      if (!ready) throw Error(`${id} is not ready`);
      if (value === active) return;
      if (!value) {
        releaseInput();
        active = false;
        if (document.pointerLockElement) document.exitPointerLock();
        await adapter.pause();
        await Promise.all(contexts.map((c) => c.suspend()));
      } else {
        active = true;
        // Resume in the originating user gesture when possible.
        const audio = Promise.all(contexts.map((c) => c.resume()));
        await adapter.resume();
        await audio;
        window.focus();
        document.querySelector("canvas")?.focus();
      }
    },
    frame() {
      frames++;
    },
    fail(message) {
      notify("error", { message: String(message) });
    },
    snapshot() {
      return {
        id,
        ready,
        active,
        frames,
        heldKeys: [...keys.keys()],
        audio: contexts.map((c) => c.state),
        ...adapter?.snapshot?.(),
      };
    },
  };
})();
