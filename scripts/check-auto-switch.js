// Run in the host via agent-browser eval after entering the collage.
// Synthetic counter readings exercise the observer without writing game memory.
(async () => {
  const checkbox = document.getElementById("auto-switch");
  const status = document.getElementById("auto-switch-status");
  const doom = document.getElementById("doom").contentWindow;
  const fetchOriginal = window.fetch;
  const heap = doom.HEAP32;
  const original = doom.Module.postMainLoop;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const assert = (ok, message) => {
    if (!ok) throw Error(message);
  };
  const set = async (checked) => {
    checkbox.checked = checked;
    await checkbox.onchange();
  };
  try {
    assert(
      !checkbox.checked && !checkbox.disabled,
      "Default off and enabled after start",
    );
    await Collage.activate("doom");
    await doom.Clip.setActive(false);
    let count = 5;
    doom.HEAP32 = new Proxy(heap, {
      get(target, key) {
        if (key === String(0xec2f4 >>> 2)) return count;
        const value = Reflect.get(target, key, target);
        return typeof value === "function" ? value.bind(target) : value;
      },
    });
    const hook = () => {};
    doom.Module.postMainLoop = hook;
    await set(true);
    assert(status.textContent.startsWith("On"), "Hash verification and enable");
    doom.Module.postMainLoop();
    await sleep(50);
    assert(Collage.snapshot().current === "doom", "Historical kills ignored");
    count = 0;
    doom.Module.postMainLoop();
    await sleep(50);
    assert(Collage.snapshot().current === "doom", "Level reset ignored");
    count = 1;
    doom.Module.postMainLoop();
    assert(Collage.snapshot().current === "doom", "Switch must be deferred");
    await sleep(500);
    assert(
      Collage.snapshot().current === "neverball",
      "Kill switches to Neverball",
    );
    await set(false);
    assert(doom.Module.postMainLoop === hook, "Disable restores hook");
    await Collage.activate("doom");
    await doom.Clip.setActive(false);
    await set(true);
    count++;
    doom.Module.postMainLoop();
    await set(false);
    await sleep(50);
    assert(
      Collage.snapshot().current === "doom",
      "Disable cancels queued switch",
    );
    let release;
    window.fetch = () =>
      new Promise((resolve) => {
        release = resolve;
      });
    const pending = set(true);
    await set(false);
    release(new Response("different build"));
    await pending;
    assert(
      !checkbox.checked && status.textContent === "Off",
      "Disable cancels pending verification",
    );
    window.fetch = async () => new Response("different build");
    await set(true);
    assert(
      !checkbox.checked &&
        status.textContent.includes("Unsupported Doom build"),
      "Reject wrong binary",
    );
    assert(doom.Module.postMainLoop === hook, "Mismatch leaves hook untouched");
    return "PASS: default off, hash guard, enable, baseline/reset, deferred trigger, disable, queued/pending cancellation";
  } finally {
    await set(false);
    window.fetch = fetchOriginal;
    doom.HEAP32 = heap;
    doom.Module.postMainLoop = original;
    await doom.Clip.setActive(Collage.snapshot().current === "doom");
  }
})();
