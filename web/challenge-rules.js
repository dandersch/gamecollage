// Pure challenge rules. Observations come from native state, never key presses.
(() => {
  const decks = {
    doom: [
      {
        id: "clean",
        title: "Untouchable",
        text: "Defeat 2 monsters without losing health or armor. Taking damage resets the streak.",
        target: 2,
        unit: "clean kills",
      },
      {
        id: "courier",
        title: "Special delivery",
        text: "Travel 1,200 map units without spending ammo. Firing an ammo-using weapon resets the route.",
        target: 1200,
        unit: "units travelled",
      },
      {
        id: "loot",
        title: "Pocket-sized power",
        text: "Collect 4 bonus items: health/armor bonuses, powerups or other counted treasures.",
        target: 4,
        unit: "treasures",
      },
      {
        id: "secret",
        title: "Behind the wallpaper",
        text: "Discover a new secret. Try suspicious walls and off-path rooms.",
        target: 1,
        unit: "secrets",
      },
      {
        id: "combo",
        title: "Raid & resupply",
        text: "Defeat a monster AND collect 2 bonus items, in either order.",
        target: 3,
        unit: "steps",
      },
    ],
    quake: [
      {
        id: "hops",
        title: "The floor is optional",
        text: "Make 4 moving jumps. Walk or run as you jump; walking off ledges doesn't count.",
        target: 4,
        unit: "moving jumps",
      },
      {
        id: "clean",
        title: "Unscathed",
        text: "Defeat 2 monsters without losing health or armor. Taking damage resets the streak.",
        target: 2,
        unit: "clean kills",
      },
      {
        id: "armor",
        title: "Dress for the occasion",
        text: "Gain 25 armor points from pickups. Existing armor doesn't count.",
        target: 25,
        unit: "armor gained",
      },
      {
        id: "secret",
        title: "Architectural curiosity",
        text: "Discover a new secret. Look above, below, and behind the obvious route.",
        target: 1,
        unit: "secrets",
      },
      {
        id: "supplies",
        title: "Quartermaster",
        text: "Collect 20 rounds of any ammunition. Firing doesn't erase collected rounds.",
        target: 20,
        unit: "rounds collected",
      },
    ],
    neverball: [
      {
        id: "streak",
        title: "Don't break the bank",
        text: "Collect 4 coins without falling or timing out. A failed attempt resets the streak.",
        target: 4,
        unit: "coins in a row",
      },
      {
        id: "bank",
        title: "Loose change",
        text: "Collect 6 coins across as many attempts as you need. Every coin object counts once, regardless of value.",
        target: 6,
        unit: "coins collected",
      },
      {
        id: "rebound",
        title: "Bounce back",
        text: "Make a solid landing or wall bump, then collect 2 coins without failing. The starting landing can count.",
        target: 3,
        unit: "combo steps",
      },
      {
        id: "goal",
        title: "Stick the landing",
        text: "Roll into the goal. Collect enough coins to open it first; retry if you fall.",
        target: 1,
        unit: "goals reached",
      },
    ],
  };
  const gain = (a, b) => Math.max(0, (a ?? 0) - (b ?? 0));
  function create(spec, sample) {
    return {
      ...spec,
      progress: 0,
      kills: 0,
      loot: 0,
      bounced: false,
      previous: sample,
      note: "",
    };
  }
  function reset(task, note) {
    task.progress = task.kills = task.loot = 0;
    task.bounced = false;
    task.note = note;
  }
  function update(game, task, sample) {
    const old = task.previous;
    task.previous = sample;
    if (!old) return false;
    if (game === "neverball") {
      // Preserve native callback order: coin → bump is not bump → coin,
      // and a failure after the winning coin must not erase a completed task.
      for (const event of sample.events) {
        if (event === "fail" && ["streak", "rebound"].includes(task.id))
          reset(task, "Try again · combo reset");
        if (task.id === "rebound") {
          if (event === "bump") task.bounced = true;
          if (event === "coin" && task.bounced) task.loot++;
          task.progress = Number(task.bounced) + Math.min(2, task.loot);
        }
        if (event === "coin" && ["streak", "bank"].includes(task.id))
          task.progress++;
        if (event === "goal" && task.id === "goal") task.progress++;
        if (task.progress >= task.target) return true;
      }
      return false;
    }
    if (
      game !== "neverball" &&
      (sample.level !== old.level ||
        sample.time < old.time ||
        (old.health <= 0 && sample.health > 0))
    ) {
      reset(task, "New life / level · fresh attempt");
      return false;
    }
    if (sample.health <= 0) {
      reset(task, "Respawn to try again");
      return false;
    }
    if (!sample.valid || !old.valid) return false;
    const kills = gain(sample.kills, old.kills);
    const loot = gain(sample.loot, old.loot);
    const damaged = sample.health < old.health || sample.armor < old.armor;
    switch (task.id) {
      case "clean":
        if (damaged) reset(task, "Ouch! Clean streak reset");
        else task.progress += kills;
        break;
      case "courier": {
        const fired = sample.ammo.some((n, i) => n < old.ammo[i]);
        if (fired) reset(task, "Ammo spent · route reset");
        else {
          const distance = Math.hypot(sample.x - old.x, sample.y - old.y);
          // Teleports / discontinuities aren't distance travelled.
          if (distance < 256) task.progress += distance;
        }
        break;
      }
      case "loot":
        task.progress += loot;
        break;
      case "secret":
        task.progress += gain(sample.secrets, old.secrets);
        break;
      case "combo":
        task.kills = Math.min(1, task.kills + kills);
        task.loot = Math.min(2, task.loot + loot);
        task.progress = task.kills + task.loot;
        break;
      case "hops":
        if (
          old.ground &&
          !sample.ground &&
          !sample.water &&
          sample.vz > 80 &&
          sample.speed > 40
        )
          task.progress++;
        break;
      case "armor":
        task.progress += gain(sample.armor, old.armor);
        break;
      case "supplies":
        task.progress += sample.ammo.reduce(
          (n, value, i) => n + gain(value, old.ammo[i]),
          0,
        );
        break;
    }
    task.progress = Math.min(task.target, task.progress);
    return task.progress >= task.target;
  }
  function pick(game, sample, last, random = Math.random) {
    let choices = decks[game].filter((s) => s.id !== last);
    if (game === "quake" && sample.valid) {
      choices = choices.filter(
        (s) =>
          (s.id !== "secret" || sample.secrets < sample.totalSecrets) &&
          (s.id !== "clean" || sample.totalKills - sample.kills >= 2),
      );
    }
    return create(choices[Math.floor(random() * choices.length)], sample);
  }
  globalThis.ChallengeRules = { decks, create, update, pick };
})();
