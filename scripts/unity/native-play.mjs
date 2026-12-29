import {cameraWords, ended as unityEnded, fallen, start, stride} from './native-step.mjs';
import {finished, lost, renderable, start as godot, observe as actors} from '../godot/step.mjs';
import {checkpoint, CoverageMiss, freeze, machine, restore, thaw} from '../native/sparse.mjs';
import {desktopFrames, digest} from '../native/desktop.mjs';

// Slots belong to collider lifetimes. A despawn clears the slot, even
// when its replacement has the same dimensions and uses the same material.
function observe(state, frame, stage, sound) {
  const {entities} = state;
  const {rigid} = stage;
  const cueEnd = stage.frame.length - cameraWords - (stage.view ? 1 : 0);
  const camera = rigid ? frame.length - 7 : cueEnd;
  const cues = rigid ? 2 : 2 + stage.bodies.length * stride;
  const count = rigid ? rigid.length / 7 - 1 : stage.bodies.length;
  for (let id = 0; id < count; id++) {
    const i = rigid ? stage.frame.length + id*7 : 2 + id*stride;
    const q = i + (rigid ? 3 : 6);
    const body = entities[id] ??= {id, controlled:id === (stage.player ?? 0), scripts:{}, scale:{x:1}};
    if (!rigid) {
      body.radius = frame[i+10];
      body.trigger = frame[i+11];
    }
    // A mesh can have neither radius nor trigger scale. Only empty slots
    // have a zero quaternion.
    body.active = !!(frame[q] || frame[q+1] || frame[q+2] || frame[q+3]);
    if (!body.active) continue;
    body.position = {x:frame[i], y:frame[i+1], z:frame[i+2]};
    body.rotation = {x:frame[q], y:frame[q+1], z:frame[q+2], w:frame[q+3]};
    body.yaw = 2 * Math.atan2(body.rotation.y, body.rotation.w);
  }
  // During restore we only need poses. Never replay the sounds leading
  // up to a save or a failed instruction.
  for (let i = cues; i < cueEnd && frame[i]; i += 3) {
    sound?.(frame[i] - 1, frame[i+1], frame[i+2]);
  }
  if (stage.layout && !stage.view) return;
  const eye = entities.camera;
  eye.position = {x:frame[camera], y:frame[camera+1], z:frame[camera+2]};
  const {x,y,z,w} = eye.rotation = {x:frame[camera+3], y:frame[camera+4], z:frame[camera+5], w:frame[camera+6]};
  entities.focus.yaw = Math.atan2(2*(x*z+w*y), 1-2*(x*x+y*y));
  if (state.down === undefined) return;
  // GameManager.PinCount tests the world height of local +Z. Recompute
  // the live count on restore as well as after each new physics step.
  state.down = 0;
  for (let id = 1; id <= 10; id++) {
    const pin = entities[id], {x,y,z,w} = pin.rotation;
    if (pin.position.y + 2*(y*z - x*w) < 1.245) state.down++;
  }
}

// The desktop recorder and the Wasm player both start from the same
// observation, including the camera and live colliders at the cut.
export function initialize(cut) {
  const {fov, rim, frame, actions} = cut.stage;
  if (cut.game === 'rocket') {
    const flight = (state, frame) => {
      state.flight = frame;
      state.entities[0] = {controlled:true, active:true, scripts:{},
        position:{x:frame[2], y:frame[3], z:frame[4]},
        rotation:{x:frame[8], y:frame[9], z:frame[10], w:frame[11]}};
    };
    cut.snapshot.entities = {};
    flight(cut.snapshot, frame);
    return flight;
  }
  const update = actions ? actors : observe;
  if (cut.game === 'bowling') cut.snapshot.down = 0;
  if (!actions) cut.snapshot.entities = {camera:{fov, rim, parent:'focus', scripts:{}}, focus:{scripts:{}}};
  if (!cut.stage.rigid) update(cut.snapshot, frame, cut.stage);
  return update;
}

export async function play(data, load, save) {
  const {mount} = await import('./play.mjs');
  await mount(data, save, await prepareGames(data, load));
}

// The exporter and the scored player run the same strict simulation.
// Only the editor can ask a connected desktop to recover a missing move.
export async function prepareGames(data, load, {strict = false} = {}) {
  const modules = new Map();
  const desktop = !strict && document.querySelector('meta[name=desktop]');
  for (const cut of [data].flat()) {
    const update = initialize(cut);
    const saves = new Map();
    for (const save of [cut.snapshot, cut.saved]) if (save?.delta) saves.set(save.delta, await thaw(save));
    modules.set(cut.game, {module:await WebAssembly.compile(await load(cut.game)), initial:cut.snapshot,
      saves, update, track:modules.size,
      create:(module, prepare, tick) => cut.stage.actions ? godot(module, prepare, tick, cut.stage) :
        start(module, cut.stage.frame.length, prepare, tick, cut.stage)});
  }
  return ({game, stage, snapshot, ticks}, sound) => {
    const source = modules.get(game);
    const trainer = !strict && document.querySelector(`meta[name=trainer][data-game="${game}"]`);
    const state = structuredClone(source.initial);
    state.tick = snapshot.tick;
    const prepare = source.saves.get(snapshot.delta);
    const connection = sound && desktop && !stage.rigid && {token:desktop.content, track:source.track, stage, game,
      session:crypto.getRandomValues(new Uint32Array(1))[0]};
    const lead = connection && [];
    function open(history) {
      const next = source.create(source.module, prepare, prepare ? snapshot.tick : 0);
      for (const mask of snapshot.inputs ?? []) {
        const frame = next(mask);
        history?.push(frame.slice());
      }
      return next;
    }
    let advance = open(lead), disposed = false, preview = false, remote = false, base;
    const initial = state.tick || stage.rigid ? advance.frame().slice() : stage.frame;
    if (state.tick || stage.rigid) source.update(state, initial, stage);
    // Only the interactive player records a timeline. A drag previews the
    // exact pose immediately, without running the guest or playing sounds.
    const frames = sound ? [{frame:initial, wakes:advance.wakes.value}] : null;
    if (frames && snapshot.inputs?.length) frames[0].checkpoint = checkpoint(base = machine(source.module), advance.guest);
    // Keep the boundary even while previewing earlier frames. Only playing
    // a new branch there can discard the estimated future.
    let strictEnd = Infinity;
    function seek(tick) {
      const entry = frames[tick - snapshot.tick];
      if (!entry) throw RangeError('Outside the recorded run');
      state.tick = tick;
      state.over = entry.over;
      delete state.recovery;
      state.pending = 0;
      source.update(state, entry.frame, stage);
      preview = true;
    }
    function atFrame(tick) {
      const end = tick - snapshot.tick;
      let at = end;
      while (at && !frames[at].checkpoint) at--;
      const saved = frames[at].checkpoint;
      const next = saved ? source.create(source.module, restore(saved), snapshot.tick + at) : open();
      while (at < end) {
        const key = frames[++at].mask;
        if (snapshot.tick + at > strictEnd) estimate(next, key);
        else next(key);
      }
      return next;
    }
    function materialize() {
      if (!preview || remote) return;
      advance = atFrame(state.tick);
      preview = false;
    }
    // Export from a separate guest. Neither the playhead nor the recorded
    // future moves, even when the player is looking at the losing frame.
    async function clip(from, to) {
      const first = from - snapshot.tick, last = to - snapshot.tick;
      if (first < 0 || first >= last || last >= frames.length) throw RangeError('Outside the recorded run');
      if (to > strictEnd) throw Error('Cannot export estimated frames');
      const frame = [...frames[first].frame];
      if (stage.rigid) frame.length = stage.frame.length;
      const demo = frames.slice(first+1, last+1).map(f => f.mask);
      const saved = await freeze(source.module, atFrame(from).guest, from);
      return {stage:{...stage, frame}, ticks:to, demo, snapshot:{dt:state.dt, ...saved}};
    }
    const history = frames && snapshot.inputs ?
      to => snapshot.inputs.concat(frames.slice(1, to - snapshot.tick + 1).map(f => f.mask)) : null;
    const recording = !stage.origin ? history : null;
    const missed = recording || (stage.recording && history);
    const observations = to => lead.concat(frames.slice(1, to - snapshot.tick + 1).map(f => f.frame));
    async function send(keys) {
      // After a seek or disconnect the server may be on another branch.
      // Verify the entire prefix again before displaying any new frame.
      const resume = !remote || preview;
      const end = state.tick - snapshot.tick + 1;
      const batch = await desktopFrames(connection, state.tick,
        resume ? recording(state.tick).concat(keys) : keys,
        resume ? observations(state.tick) : null);
      if (disposed) return;
      if (resume) {
        state.recovery = {tick:state.tick, message:'Continued on desktop · Inputs preserved'};
        delete state.missed;
      }
      remote = true;
      preview = false;
      frames.length = end;
      for (const [i, frame] of batch.entries()) accept(keys[i], frame);
    }
    async function record(buttons, hold, count, demo) {
      const keys = Array(Math.min(count, ticks-state.tick)).fill(hold);
      if (demo) {
        for (let i = 0; i < keys.length; ++i) keys[i] = demo[state.tick - snapshot.tick + i];
      } else keys[0] = (buttons | state.pending) >>> 0;
      state.pending = 0;
      try {
        await send(keys);
      } catch (error) {
        console.warn(error);
        preview = true;
        state.recovery = {tick:state.tick, paused:true, message:'Desktop unavailable · Resume to reconnect or save your inputs'};
      }
    }
    const ended = frame => stage.actions ? finished(frame) : unityEnded(game, frame);
    function estimate(next, key) {
      // Grant permission for one tick only. A checkpoint must never turn
      // on guesses for strict playback, even on the same module.
      next.guest.allowance.value = 32;
      try {
        const frame = next(key);
        if (!frame.every(Number.isFinite) || (stage.actions && !renderable(frame, stage)))
          throw Error('Invalid estimated frame');
        return frame;
      } finally {
        next.guest.allowance.value = 0;
      }
    }
    function probe(retry, tick, mask, optimistic) {
      // Don't consume real inputs, repeat pointer deltas or play sounds.
      if (tick >= ticks) return;
      const saved = checkpoint(base ??= machine(source.module), retry.guest);
      const fork = source.create(source.module, restore(saved), tick);
      for (let i = 0; i < 10 && tick + i < ticks; ++i) {
        if (ended(optimistic ? estimate(fork, mask & 63) : fork(mask & 63))) break;
      }
    }
    let lastMiss = -Infinity, consecutive = 0;
    async function fallback(mask) {
      // A miss can occur after writing to either stack. Discard that guest,
      // and retain the original tape separately from the playable branch.
      const tick = state.tick;
      if (connection && recording) {
        try {
          return await send([mask]);
        } catch (error) {
          if (disposed) return;
          console.warn(error);
        }
      }
      consecutive = tick > lastMiss && tick - lastMiss < 8 ? consecutive + 1 : 1;
      lastMiss = tick;
      if (missed && consecutive === 1) state.missed = missed(tick).concat(mask);
      if (advance.guest.allowance) {
        const retry = atFrame(tick);
        let frame;
        try {
          frame = estimate(retry, mask);
          if (!ended(frame)) probe(retry, tick + 1, mask, true);
        } catch {
          // The speculative guest can also trap on arithmetic, invalid
          // callback counts or malformed observations. Never reuse it.
          return adjust(mask);
        }
        strictEnd = tick;
        advance = retry;
        return accept(mask, frame);
      }
      return adjust(mask);
    }
    async function adjust(mask, tail = []) {
      const tick = state.tick;
      const limit = Math.min(tick - snapshot.tick, Math.round(1 / state.dt));
      // Try releasing just the pointer, then actions, then all controls.
      // For delayed effects, release an earlier input and retry the actual
      // move. Do not synthesize a press or skip a physics step.
      const attempts = [[0, mask & 127], [0, mask & 15], [0, 0]];
      for (const back of new Set([1, 3, 8, 16, Math.round(.5 / state.dt), limit])) {
        if (!back || back > limit) continue;
        attempts.push([back, 0]);
        // A sustained press may have to end a little earlier, especially
        // when a contact was already inevitable by the last tick.
        if (back >= 3) attempts.push([back, 0, Math.min(back, 8)]);
      }
      let paint = performance.now();
      const seen = new Set();
      for (const [back, substitute, release] of attempts) {
        if (consecutive > 3) break;
        const index = frames.length - back;
        const keys = frames.slice(index).map(f => f.mask).concat(mask);
        if (release) {
          if (!keys.slice(0, release).some(Boolean)) continue;
          keys.fill(0, 0, release);
        } else {
          if (keys[0] === substitute) continue;
          keys[0] = substitute;
        }
        const id = keys.join(',');
        if (seen.has(id)) continue;
        seen.add(id);
        if (performance.now() - paint > 30) {
          await new Promise(resolve => setTimeout(resolve, 0));
          if (disposed) return;
          paint = performance.now();
        }
        const retry = atFrame(tick - back), branch = [];
        try {
          for (const key of keys) {
            const frame = retry(key);
            if (ended(frame)) break;
            branch.push({mask:key, frame:frame.slice(), wakes:retry.wakes.value});
          }
          if (branch.length !== keys.length) continue;
          probe(retry, tick + 1, mask, false);
        } catch (error) {
          if (!(error instanceof CoverageMiss || error instanceof WebAssembly.RuntimeError)) throw error;
          continue;
        }
        const last = branch.pop();
        frames.splice(index, back, ...branch);
        advance = retry;
        preview = false;
        // A past observation may have changed. Only play the last cue.
        source.update(state, frames.at(-1).frame, stage);
        accept(last.mask, last.frame, !tail.length);
        // After a late rollback, catch up with actual inputs until the
        // next gap. Never recursively speculate during catch-up.
        for (const [i, key] of tail.entries()) {
          if (state.over) break;
          let frame;
          try { frame = advance(key); }
          catch { seek(state.tick); break; }
          accept(key, frame, i === tail.length - 1);
          if (performance.now() - paint > 30) {
            await new Promise(resolve => setTimeout(resolve, 0));
            if (disposed) return;
            paint = performance.now();
          }
        }
        state.recovery = {tick:state.tick, message:tail.length ? 'Rolled back · Adjusted controls' :
          release ? 'Continued · Briefly released controls' : 'Continued · Adjusted one input'};
        return;
      }
      // No covered continuation nearby. Leave the full timeline available
      // and let the player steer again instead of restarting the cut.
      seek(tick - limit);
      state.recovery = {tick:state.tick, paused:true, message:tail.length ? 'Rolled back · Try a different move here' :
        'Path unavailable · Try a different move here'};
    }
    function rollback(mask) {
      if (missed) state.missed = missed(state.tick).concat(mask);
      const end = strictEnd - snapshot.tick + 1;
      const [first, ...tail] = frames.splice(end).map(f => f.mask);
      seek(strictEnd);
      strictEnd = Infinity;
      return adjust(first, tail.concat(mask));
    }
    async function repair(mask, training = false) {
      try {
        const keys = history(state.tick);
        const response = await fetch('/repair', {
          method:'POST', mode:'same-origin', headers:{'X-Checkpoint':trainer.content},
          body:new Uint32Array(keys.concat(mask)),
          signal:AbortSignal.timeout(120000),
        });
        if (!response.ok) throw Error(`Trainer returned ${response.status}`);
        const packed = await response.text();
        const module = await WebAssembly.compile(await load(game, packed));
        if (disposed) return;
        // Never resume a half-executed tick. Replay from the same checkpoint
        // and only install the candidate after the missed step succeeds.
        const retry = source.create(module);
        for (const key of keys) retry(key);
        const frame = retry(mask);
        document.querySelector('#wasm-' + game).textContent = packed;
        // Expanded modules can have different page and address tables.
        for (const old of frames) delete old.checkpoint;
        base = undefined;
        source.module = module;
        advance = retry;
        accept(mask, frame, !training);
      } catch (error) {
        if (disposed) return;
        console.warn(error);
        if (training) throw Error(`Could not train the move at frame ${state.tick+1}.`);
        return fallback(mask);
      }
    }
    async function learn(file) {
      if (file.size > 128*1024) throw Error('Choose a missed move under 128 KiB.');
      const move = JSON.parse(await file.text());
      if (move.game !== game || move.origin !== stage.origin || move.recording !== stage.recording)
        throw Error('Choose a missed move from this game and recording.');
      const keys = move.keys;
      if (!Array.isArray(keys) || !keys.length || keys.length > ticks || keys.some(k => k !== (k >>> 0)))
        throw Error('Invalid missed move.');
      // A different build may miss earlier, or already know this branch.
      // Never replace the submitted inputs with a speculative continuation.
      let paint = performance.now();
      for (const key of keys) {
        if (disposed) return;
        if (state.over) throw Error('The game ended before the missed move.');
        try { accept(key, advance(key), false); }
        catch (error) {
          if (!(error instanceof CoverageMiss)) throw error;
          await repair(key, true);
        }
        if (performance.now() - paint > 40) {
          await new Promise(resolve => setTimeout(resolve, 0));
          paint = performance.now();
        }
      }
      state.recovery = {tick:state.tick, message:`Move verified through frame ${state.tick}`};
    }
    function step(mask) {
      if (state.pending) {
        // A press and release between physics steps still gets one tick.
        if (stage.actions || stage.layout) mask = (mask | state.pending) >>> 0;
        else mask ||= state.pending;
        state.pending = 0;
      }
      let frame;
      materialize();
      if (frames) frames.length = state.tick - snapshot.tick + 1;
      if (state.tick > strictEnd) {
        try { frame = estimate(advance, mask); }
        catch { return rollback(mask); }
        return accept(mask, frame);
      }
      strictEnd = Infinity;
      try {
        frame = advance(mask);
      } catch (error) {
        if (!(error instanceof CoverageMiss)) throw error;
        if (strict && frames) {
          // Keep the attempted input, but never play or score an estimate.
          // The trapping step may have overwritten the live observation.
          state.missed = history(state.tick).concat(mask);
          seek(state.tick);
          return;
        }
        if (frames) {
          // The pose may be a view into the failed guest's live memory.
          source.update(state, frames.at(-1).frame, stage);
          return trainer && snapshot.inputs ? repair(mask) : fallback(mask);
        }
        // Independent correctness checks must never adjust their input.
        state.over = 'This move reached an uncaptured path.';
        return;
      }
      return accept(mask, frame);
    }
    function accept(mask, frame, audible = true) {
      state.tick++;
      source.update(state, frame, stage, disposed || !audible ? undefined : sound);
      if (stage.slots !== undefined) {
        if (lost(frame)) state.over = 'You fell off the course.';
        else if (state.tick === ticks) state.over = stage.counter ? `Final score: ${state.score}` : 'End of clip';
      } else if (game === 'squash') {
        if (lost(frame)) state.over = `Caught! ${state.score} stomp${state.score === 1 ? '' : 's'}.`;
        else if (state.tick === ticks) state.over = `Time up! ${state.score} stomps.`;
      } else if (game === 'blaster') {
        if (lost(frame)) state.over = state.health <= 0 ? 'Out of health!' : 'You fell off the islands!';
        else if (state.score === stage.enemies) state.over = `All drones down in ${(state.tick * state.dt).toFixed(2)} s!`;
        else if (state.tick === ticks) state.over = `Time up! ${state.score} of ${stage.enemies} drones down.`;
      } else if (stage.keys || stage.layout) {
        if (state.tick === ticks || (stage.layout && ended(frame))) state.over = 'End of clip';
      } else if (game === 'bowling') {
        const {down} = state;
        if (state.tick === ticks) state.over = down === 10 ? 'Strike!' : down ? `${down} of 10 pins down` : 'Gutter ball!';
      } else if (game === 'rocket') {
        // Only the game's LandingEvaluator can declare a result. A soft
        // first contact can still tip over during the settling interval.
        if (frame[18] === 2) state.over = `Landed at ${frame[21].toFixed(2)} m/s!`;
        else if (frame[18] === 3) state.over = [null, `Hard impact at ${frame[21].toFixed(1)} m/s`,
          'Tipped over', 'Legs not deployed', 'Missed the pad', 'Out of fuel', 'Too much tilt'][frame[19]] || 'Landing failed';
        else if (state.tick === ticks) state.over = 'End of clip';
      } else if (fallen(frame)) state.over = 'Over the edge! Turn and roll together.';
      else if (state.tick === ticks) state.over = 'You stayed on!';
      if (frames) {
        const entry = {mask, frame:frame.slice(), wakes:advance.wakes.value, over:state.over};
        if (!remote && frames.length % 45 === 0) entry.checkpoint = checkpoint(base ??= machine(source.module), advance.guest);
        frames.push(entry);
      }
      if (stage.rigid) return frame.subarray(0, stage.frame.length);
      return stage.poseWords ? frame.subarray(0, frame[2]) : frame;
    }
    return {state, step, seek:frames && seek, materialize, clip, recording,
      learn:trainer && stage.recording && history && !snapshot.tick ? learn : null,
      get record() { return remote && record; },
      get digest() { return remote && ((from, to) => digest(observations(to).slice(from))); },
      get end() { return frames ? snapshot.tick + frames.length - 1 : state.tick; },
      get strictEnd() { return strictEnd; },
      freeze() {
        if (state.tick > strictEnd) throw Error('Cannot export estimated frames');
        materialize();
        return freeze(source.module, advance.guest, state.tick);
      },
      get wakes() { return preview ? {value:frames[state.tick - snapshot.tick].wakes} : advance.wakes; },
      dispose() { disposed = true; }};
  };
}
