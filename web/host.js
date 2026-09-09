(() => {
  const ids = ["doom", "neverball", "quake", "diablo"];
  const frames = Object.fromEntries(
    ids.map((id) => [id, document.getElementById(id)]),
  );
  const ready = new Set();
  let current = null,
    busy = false,
    started = false,
    failed = false;
  const logs = [];
  const $ = (id) => document.getElementById(id);
  const api = (id) => frames[id].contentWindow.Clip;
  const controls = {
    doom: "DOOM · W/S move · A/D strafe · O/P turn · Space fire · E use · Shift run · Esc menu",
    neverball:
      "NEVERBALL · Mouse or arrow keys tilt · Click / Enter start · Esc menu · F1 switch",
    quake:
      "QUAKE · W/S move · A/D strafe · Arrows turn · Ctrl fire · Space jump · Click to capture mouse · Esc menu",
    diablo:
      "DIABLO · Single Player · Left click move/attack · Right click spell · I inventory · C character · 1–8 belt · Esc menu · Free play only",
  };
  function render() {
    for (const id of ids) {
      const on = id === current;
      frames[id].classList.toggle("active", on);
      frames[id].inert = !on;
      frames[id].setAttribute("aria-hidden", String(!on));
      document
        .querySelector(`[data-game="${id}"]`)
        .classList.toggle("active", on);
      $(id + "-state").textContent = on
        ? "● Live"
        : ready.has(id)
          ? "Ⅱ Resident / paused"
          : "Loading…";
    }
    $("controls").textContent = current
      ? controls[current]
      : $("controls").textContent;
    $("runtime-status").textContent = started
      ? `${ids.length} resident · 1 active · ${ids.length - 1} frozen`
      : "All runtimes ready";
  }
  async function activate(id) {
    if (busy || !started || id === current) return;
    busy = true;
    const from = current;
    const t0 = performance.now();
    try {
      if (from) await api(from).setActive(false);
      current = id;
      render();
      await api(id).setActive(true);
      const hostMs = performance.now() - t0;
      // A paint opportunity, NOT an input-to-photon measurement.
      requestAnimationFrame(() => {
        const nextFrameMs = performance.now() - t0;
        if (from) {
          const record = {
            from,
            to: id,
            hostMs,
            nextFrameMs,
            at: new Date().toISOString(),
          };
          logs.push(record);
          if (logs.length > 200) logs.shift();
          console.info("[collage switch]", record);
          $("latency").textContent =
            `${hostMs.toFixed(1)} / ${nextFrameMs.toFixed(1)} ms`;
          $("count").textContent = logs.length;
          $("log").textContent = logs
            .slice(-8)
            .reverse()
            .map(
              (l) =>
                `${l.from} → ${l.to}  ${l.hostMs.toFixed(1)} ms host / ${l.nextFrameMs.toFixed(1)} ms rAF`,
            )
            .join("\n");
        }
      });
    } catch (error) {
      ChallengeMode.stop();
      $("loading").textContent = String(error);
      $("curtain").hidden = false;
      $("runtime-status").textContent = "Runtime error — reload to restart";
      console.error(error);
    } finally {
      busy = false;
    }
  }
  window.Collage = {
    toggle: () => activate(ids[(ids.indexOf(current) + 1) % ids.length]),
    activate,
    logs,
    snapshot: () => ({
      current,
      busy,
      started,
      games: ids.map((id) => api(id)?.snapshot()),
    }),
  };
  window.addEventListener("message", (e) => {
    const m = e.data;
    if (
      e.origin !== location.origin ||
      !m?.clip ||
      !ids.includes(m.id) ||
      e.source !== frames[m.id].contentWindow
    )
      return;
    if (m.type === "error") {
      ChallengeMode.stop();
      failed = true;
      started = false;
      current = null;
      render();
      $("curtain").hidden = false;
      $("start").disabled = true;
      $("start").textContent = "Runtime stopped — reload to restart";
      $("switch").disabled = true;
      document.querySelectorAll(".game").forEach((b) => (b.disabled = true));
      for (const id of ready) api(id).setActive(false).catch(console.error);
      for (const id of ids) $(id + "-state").textContent = "Stopped";
      $("loading").textContent = `${m.id}: ${m.message}`;
      $("runtime-status").textContent = "Runtime error";
      return;
    }
    if (m.type !== "ready" || failed) return;
    ready.add(m.id);
    $(m.id + "-state").textContent = "Ⅱ Resident / paused";
    $("loading").textContent = `${ready.size} / ${ids.length} runtimes ready`;
    if (ready.size === ids.length) {
      $("start").disabled = false;
      $("start").textContent = "Enter the collage →";
      $("loading").textContent = "Ready. Click to enable game audio.";
      render();
    }
  });
  $("start").onclick = () => {
    started = true;
    $("curtain").hidden = true;
    $("switch").disabled = false;
    document.querySelectorAll(".game").forEach((b) => (b.disabled = false));
    activate("doom");
    ChallengeMode.start();
  };
  $("switch").onclick = () => window.Collage.toggle();
  document
    .querySelectorAll("[data-game]")
    .forEach((b) => (b.onclick = () => activate(b.dataset.game)));
  window.addEventListener("keydown", (e) => {
    if (e.key === "F1") {
      e.preventDefault();
      if (!e.repeat) window.Collage.toggle();
    }
  });
})();
