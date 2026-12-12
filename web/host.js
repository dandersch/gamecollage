(() => {
  const n64 = window.N64_GAMES || [];
  const ids = ["doom", "quake", "diablo"];
  for (const game of n64) {
    if (!/^n64-[a-z0-9-]+$/.test(game.id) || ids.includes(game.id))
      throw Error("N64 entries need unique n64-* IDs");
    if (typeof game.title !== "string" || !game.rom?.startsWith("/games/"))
      throw Error("N64 entries need a title and /games/ ROM URL");
    ids.push(game.id);
    const button = document.createElement("button");
    button.className = "game";
    button.dataset.game = game.id;
    button.disabled = true;
    button.append(document.createTextNode(game.title + " "));
    const state = document.createElement("span");
    state.className = "state";
    state.id = game.id + "-state";
    state.textContent = "Loading…";
    button.append(state);
    document.querySelector("nav").append(button);
    const frame = document.createElement("iframe");
    frame.id = game.id;
    frame.title = game.title;
    frame.allow = "autoplay";
    frame.tabIndex = -1;
    frame.inert = true;
    document.querySelector(".stage").prepend(frame);
  }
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
  const shared = new URLSearchParams(location.search).get("moment");
  if (shared !== null) $("challenge-mode").checked = false;
  const doom = frames.doom.contentWindow;
  const link = $("moment-url");
  const status = $("moment-status");
  let moment;

  function setMoment(bytes, id) {
    moment = bytes;
    link.value = `${location.origin}/?moment=${id}`;
    link.hidden = true;
    $("restart").hidden = $("copy").hidden = false;
  }
  $("capture").onclick = async () => {
    $("capture").disabled = true;
    status.textContent = "Saving…";
    try {
      const bytes = doom.Doom.capture();
      doom.focus();
      const response = await fetch("/moments", {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: bytes,
      });
      if (!response.ok) throw Error("Save failed. Try again.");
      setMoment(bytes, await response.text());
      status.textContent = "Saved for this session";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      $("capture").disabled = false;
    }
  };
  $("copy").onclick = async () => {
    try {
      await navigator.clipboard.writeText(link.value);
      status.textContent = "Link copied";
      if (current === "doom") doom.focus();
    } catch {
      link.hidden = false;
      link.select();
      status.textContent = "Copy the selected link";
    }
  };
  $("restart").onclick = () => {
    $("challenge-mode").checked = false;
    ChallengeMode.start();
    doom.Doom.restore(moment);
    status.textContent = "Restarted · free play";
  };
  $("diagnostics").ontoggle = () => {
    const lumps = doom.Module?.lumps;
    if (lumps)
      $("trace").textContent =
        `Doom · ${lumps.length} unique WAD entries since boot or restart`;
  };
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
    $("moments").hidden = current !== "doom";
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
      ? controls[current] ||
        "N64 · WASD stick · X A · C B · Z trigger · Q/E L/R · IJKL C-buttons · Arrows D-pad · Enter Start · F1 switch"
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
  window.addEventListener("message", async (e) => {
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
      if (shared !== null) {
        $("fresh").hidden = false;
        document.querySelector("h1").textContent = "Doom moment";
        try {
          if (!/^[a-f0-9]{32}$/.test(shared)) throw Error("Invalid moment link.");
          const response = await fetch(`/moments/${shared}`);
          if (!response.ok) throw Error("This moment expired or is unavailable.");
          setMoment(new Uint8Array(await response.arrayBuffer()), shared);
          if (failed) return;
        } catch (error) {
          $("loading").textContent = error.message;
          $("start").hidden = true;
          return;
        }
      }
      $("start").disabled = false;
      $("start").textContent = moment ? "Play moment →" : "Enter the collage →";
      $("loading").textContent = moment
        ? "Free play · Only load saves from people you trust."
        : "Ready. Click to enable game audio.";
      render();
    }
  });
  $("start").onclick = () => {
    if (moment) doom.Doom.restore(moment);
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
  // Install readiness/error listeners before starting dynamically added frames.
  for (const game of n64) {
    const params = new URLSearchParams({ id: game.id, rom: game.rom });
    if (game.state) params.set("state", game.state);
    frames[game.id].src = "/n64.html?" + params;
  }
})();
