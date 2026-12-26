const $ = id => document.getElementById(id);
const label = index => `Collage ${String(index + 1).padStart(2, "0")}`;
const size = bytes => bytes < 1e6 ? `${Math.ceil(bytes / 1000)} KB` : `${+(bytes / 1e6).toFixed(1)} MB`;
const file = window.collectionFile;

function library(pairs) {
  if (pairs.every(pair => pair.scenes.every(scene => scene.portable))) {
    $("portable").hidden = false;
    const scenes = pairs.flatMap(pair => pair.scenes);
    const mouse = scenes.some(scene => scene.route?.some(step => step.click));
    const audio = scenes.some(scene => scene.sound) ? "Sound effects" : "Silent";
    $("controls").textContent = `Desktop · Keyboard${mouse ? " & mouse" : ""} · ${audio}`;
    if (file) {
      $("source").href = URL.createObjectURL(new Blob([file.licenses], { type: "text/plain" }));
      $("source").download = "licenses.txt";
      $("source").textContent = "Licenses ↓";
    } else {
      $("download").hidden = false;
      $("source").href = "native-source.tar";
      $("source").textContent = "Source & licenses ↓";
    }
  }
  pairs.forEach(({ id, title, scenes }, i) => {
    const card = $("card").content.firstElementChild.cloneNode(true);
    card.href = `?play=${encodeURIComponent(id)}`;
    card.querySelector(".kicker").textContent = label(i);
    if (scenes.every(scene => scene.portable)) {
      card.querySelector(".kicker").append(file ? " · Offline" : ` · ${size(scenes[0].bytes + scenes[1].bytes)}`);
    }
    card.querySelector("h2").textContent = title;
    scenes.forEach((scene, j) => {
      const cover = file?.covers[scene.id] ?? `${scene.id}/cover.webp`;
      if (scene.cover) card.querySelectorAll(".art div")[j].style.backgroundImage = `url(${cover})`;
      const line = card.querySelectorAll(".line")[j];
      const game = document.createElement("b");
      game.textContent = scene.game;
      line.append(game, `  /  ${scene.title}`);
      if (scene.game === "Deus Ex") $("source").href = `${scene.id}/source.html`;
    });
    $("pairs").append(card);
  });
  $("source").hidden = !$("source").hasAttribute("href");
  $("library").hidden = false;
  $("curtain").hidden = true;
}

function fail(error) {
  $("curtain").hidden = false;
  $("title").textContent = "Could not play this collage";
  $("progress").textContent = String(error);
  $("start").disabled = false;
  $("start").textContent = "Try again";
  $("start").onclick = () => location.reload();
}

function play({ title, scenes }, index) {
  $("player").hidden = false;
  $("title").textContent = title;
  $("number").textContent = label(index);
  document.title = `${title} · Game collage`;
  const defaultHint = $("hint").textContent;
  let current = null, busy = false, failed = false;
  const ready = new Set(), completed = new Set();
  const other = () => scenes.find(scene => scene !== current);
  const api = scene => scene.frame.contentWindow.Clip;
  const snapshot = () => ({
    current: current?.id, busy, completed: [...completed],
    games: scenes.map(scene => api(scene)?.snapshot()),
  });

  function stop(error) {
    if (failed) return;
    failed = true;
    for (const scene of ready) api(scene).setActive(false).catch(console.error);
    fail(error);
  }
  function goal() {
    $("goal").textContent = completed.size === scenes.length ? "Both checkpoints reached · Free play"
      : !$("auto").checked ? "Free play" : completed.has(current.id) ? "Checkpoint reached"
      : current.goal;
  }
  async function activate(scene) {
    if (busy || failed || !scene || ready.size !== scenes.length) return;
    if (scene === current) return current.frame.contentWindow.focus();
    busy = true;
    try {
      if (current) await api(current).setActive(false);
      current = scene;
      for (const item of scenes) {
        const active = current === item;
        item.frame.inert = !active;
        item.frame.classList.toggle("active", active);
        item.tab.setAttribute("aria-pressed", active);
      }
      $("hint").textContent = scene.hint || defaultHint;
      $("save").hidden = !scene.portable;
      goal();
      await api(scene).setActive(true);
    } catch (error) {
      stop(error);
    } finally {
      busy = false;
    }
  }
  const toggle = () => current && activate(other());
  window.Collage = { toggle, snapshot, activate: id => activate(scenes.find(s => s.id === id)) };
  $("switch").onclick = toggle;
  $("save").onclick = () => {
    const game = current.frame.contentWindow;
    game.focus();
    game.saveMoment();
  };
  $("auto").onchange = () => { goal(); current.frame.contentWindow.focus(); };
  $("restart").onclick = () => location.reload();
  $("start").onclick = () => {
    $("curtain").hidden = true;
    $("switch").disabled = false;
    for (const scene of scenes) scene.tab.disabled = false;
    activate(scenes[0]);
  };
  addEventListener("keydown", event => {
    if (event.code !== "F1") return;
    event.preventDefault();
    if (!event.repeat) toggle();
  });
  addEventListener("message", event => {
    const m = event.data;
    // On disk, the frames inherit the document's opaque origin, not the
    // file:// URL's origin. Still require the exact sending window below.
    if (failed || event.origin !== window.origin || !m?.clip) return;
    const scene = scenes.find(s => s.id === m.id && s.frame.contentWindow === event.source);
    if (!scene) return;
    if (m.type === "error") return stop(`${scene.title}: ${m.message}`);
    if (m.type !== "ready") return;
    const state = api(scene).snapshot();
    if (state.scene !== scene.entry) return stop(`Expected ${scene.entry}, got ${state.scene}`);
    if (scene.axis !== undefined) scene.start = state.position[scene.axis];
    scene.status.textContent = "Ready";
    ready.add(scene);
    if (ready.size === scenes.length) {
      $("start").disabled = false;
      $("start").textContent = "Play collage →";
      $("start").focus();
    }
  });
  for (const scene of scenes) {
    const frame = scene.frame = document.createElement("iframe");
    frame.title = `${scene.game} · ${scene.title}`;
    frame.dataset.scene = scene.id;
    frame.inert = true;
    frame.allow = "autoplay";
    if (file) frame.srcdoc = file.frames[scene.id];
    else frame.src = `${scene.id}/?id=${scene.id}`;
    $("stage").append(frame);
    const tab = scene.tab = document.createElement("button");
    tab.textContent = scene.title;
    tab.title = scene.game;
    tab.disabled = true;
    tab.onclick = () => activate(scene);
    $("tabs").append(tab);
    const row = document.createElement("div");
    scene.status = document.createElement("span");
    scene.status.textContent = `Loading · ${size(scene.bytes)}`;
    row.append(scene.game, scene.status);
    $("progress").append(row);
  }
  setInterval(() => {
    if (failed || busy) return;
    if (!current) {
      for (const scene of scenes) {
        if (ready.has(scene)) continue;
        const w = scene.frame.contentWindow;
        const percent = 100 * w.archiveLoaded / scene.bytes;
        if (percent > 0) scene.status.textContent = percent >= 99.5
          ? "Starting…" : `${Math.floor(percent)}% · ${size(scene.bytes)}`;
      }
      return;
    }
    const state = api(current).snapshot();
    if (state.error) return stop(state.error);
    $("save").disabled = !!state.stopped || !!state.saving;
    if (!$("auto").checked || completed.has(current.id)) return;
    const { start, target, axis, conversation } = current;
    const reached = conversation ? state.conversation === conversation
      : (state.position[axis] - start) / (target - start) >= 1;
    if (reached) {
      completed.add(current.id);
      if (!completed.has(other().id)) toggle();
      else {
        $("auto").checked = false;
        $("auto").disabled = true;
        goal();
      }
    }
  }, 150);
}

try {
  const pairs = file?.pairs ?? await fetch("pairs.json").then(r => r.json());
  const id = new URLSearchParams(location.search).get("play");
  const index = pairs.findIndex(pair => pair.id === id);
  if (index === -1) library(pairs);
  else play(pairs[index], index);
} catch (error) {
  fail(error);
}
