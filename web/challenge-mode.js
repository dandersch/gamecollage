(() => {
  const $ = (id) => document.getElementById(id);
  const names = { doom: "DOOM", quake: "Quake", neverball: "Neverball" };
  let telemetry,
    timer,
    generation = 0,
    active = null,
    completed = 0;
  let tasks = {},
    last = {},
    history = [];
  const checkbox = $("challenge-mode");
  function render() {
    const task = tasks[active];
    $("challenge-hud").hidden = !telemetry || !names[active];
    $("challenge-redraw").disabled = !task;
    if (!task) return;
    const heading = `${names[active]} · ${task.title}`;
    if ($("challenge-heading").textContent !== heading)
      $("challenge-heading").textContent = heading;
    $("challenge-description").textContent = task.text;
    $("challenge-progress").max = task.target;
    $("challenge-progress").value = task.progress;
    let detail = `${Math.floor(task.progress)} / ${task.target} ${task.unit}`;
    if (task.id === "combo")
      detail = `${task.kills}/1 monster · ${task.loot}/2 treasures`;
    if (task.id === "rebound")
      detail = `${task.bounced ? "Bounce ✓" : "Find a bounce"} · ${task.loot}/2 coins`;
    $("challenge-detail").textContent =
      `${detail}${task.note ? " · " + task.note : ""}`;
    $("challenge-score").textContent = `${completed} cleared`;
  }
  function stop() {
    generation++;
    clearInterval(timer);
    telemetry?.dispose();
    telemetry = null;
    tasks = {};
    active = null;
    render();
  }
  function draw(game, sample) {
    tasks[game] = ChallengeRules.pick(game, sample, last[game]);
    last[game] = tasks[game].id;
  }
  function tick() {
    const state = Collage.snapshot();
    if (!telemetry || state.busy || !state.started || !state.current) return;
    if (!names[state.current]) {
      active = state.current;
      render();
      return;
    }
    const game = state.current,
      sample = telemetry.sample(game);
    if (active !== game) {
      active = game;
      if (!tasks[game]) {
        draw(game, sample);
        render();
        return;
      }
    }
    const task = tasks[game];
    if (ChallengeRules.update(game, task, sample)) {
      completed++;
      const next = Object.keys(names).filter((id) => id !== game);
      const destination = next[Math.floor(Math.random() * next.length)];
      const record = {
        game,
        challenge: task.title,
        to: destination,
        at: new Date().toISOString(),
      };
      history.push(record);
      if (history.length > 50) history.shift();
      console.info("[collage challenge]", record);
      $("challenge-last").textContent =
        `✓ ${task.title} cleared → ${names[destination]}`;
      // setInterval runs outside all native call stacks. Delete before activation
      // so repeated observations cannot complete or switch the same task twice.
      delete tasks[game];
      delete tasks[destination];
      active = null;
      Collage.activate(destination);
    }
    render();
  }
  checkbox.onchange = async () => {
    stop();
    $("challenge-status").textContent =
      "Off · free play. Re-enable for fresh challenges.";
    if (!checkbox.checked) return;
    const version = generation;
    $("challenge-status").textContent = "Checking game builds…";
    try {
      const reader = await createChallengeTelemetry();
      if (version !== generation) return;
      telemetry = reader;
      telemetry.start();
      $("challenge-status").textContent =
        "On · random challenges, random destinations. F1 preserves unfinished tasks. Redraw replaces only the current task.";
      timer = setInterval(() => {
        try {
          tick();
        } catch (error) {
          fail(error);
        }
      }, 50);
      tick();
    } catch (error) {
      if (version === generation) fail(error);
    }
  };
  function fail(error) {
    stop();
    checkbox.checked = false;
    $("challenge-status").textContent = `Unavailable · ${error.message}`;
    console.warn("Challenge mode disabled", error);
  }
  $("challenge-redraw").onclick = () => {
    const state = Collage.snapshot();
    if (!telemetry || state.busy || !names[state.current]) return;
    active = state.current;
    draw(active, telemetry.sample(active));
    render();
  };
  window.ChallengeMode = {
    start() {
      checkbox.disabled = false;
      return checkbox.onchange();
    },
    stop() {
      stop();
      checkbox.disabled = true;
      $("challenge-status").textContent = "Stopped · runtime error";
    },
    snapshot: () => ({
      enabled: !!telemetry,
      completed,
      active,
      tasks: structuredClone(tasks),
      history: [...history],
    }),
  };
})();
