import {mount} from './play.mjs';
import {cameraWords, fallen, start, stride} from './native-step.mjs';
import {lost, start as godot, observe as actors} from '../godot/step.mjs';
import {checkpoint, freeze, machine, restore, thaw} from '../native/sparse.mjs';

// Slots belong to collider lifetimes. A despawn clears the slot, even
// when its replacement has the same dimensions and uses the same material.
function observe(state, frame, stage, sound) {
  const {entities} = state;
  const camera = frame.length - cameraWords;
  const cues = 2 + stage.bodies.length * stride;
  for (let i = 2; i < cues; i += stride) {
    const id = (i - 2) / stride;
    const body = entities[id] ??= {id, controlled:id === 0, scripts:{}, scale:{x:1}};
    body.radius = frame[i+10];
    body.trigger = frame[i+11];
    // A mesh can have neither radius nor trigger scale. Only empty slots
    // have a zero quaternion.
    body.active = !!(frame[i+6] || frame[i+7] || frame[i+8] || frame[i+9]);
    if (!body.active) continue;
    body.position = {x:frame[i], y:frame[i+1], z:frame[i+2]};
    body.rotation = {x:frame[i+6], y:frame[i+7], z:frame[i+8], w:frame[i+9]};
    body.yaw = 2 * Math.atan2(body.rotation.y, body.rotation.w);
  }
  // During restore we only need poses. Never replay the sounds leading
  // up to a save or a failed instruction.
  for (let i = cues; i < camera && frame[i]; i += 3) {
    sound?.(frame[i] - 1, frame[i+1], frame[i+2]);
  }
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
  const update = actions ? actors : observe;
  if (cut.game === 'bowling') cut.snapshot.down = 0;
  if (!actions) cut.snapshot.entities = {camera:{fov, rim, parent:'focus', scripts:{}}, focus:{scripts:{}}};
  update(cut.snapshot, frame, cut.stage);
  return update;
}

export async function play(data, load, save) {
  const modules = new Map();
  const trainer = document.querySelector('meta[name=trainer]');
  for (const cut of [data].flat()) {
    const update = initialize(cut);
    const saves = new Map();
    for (const save of [cut.snapshot, cut.saved]) if (save?.delta) saves.set(save.delta, await thaw(save));
    modules.set(cut.game, {module:await WebAssembly.compile(await load(cut.game)), initial:cut.snapshot,
      saves, update,
      create:cut.stage.actions ? godot : (module, prepare, tick) => start(module, cut.stage.frame.length, prepare, tick)});
  }
  await mount(data, save, ({game, stage, snapshot, ticks}, sound) => {
    const source = modules.get(game);
    const state = structuredClone(source.initial);
    state.tick = snapshot.tick;
    const prepare = source.saves.get(snapshot.delta);
    function open() {
      const next = source.create(source.module, prepare, prepare ? snapshot.tick : 0);
      for (const mask of snapshot.inputs ?? []) next(mask);
      return next;
    }
    let advance = open(), disposed = false, preview = false, base;
    const initial = state.tick ? advance.frame().slice() : stage.frame;
    if (state.tick) source.update(state, initial, stage);
    // Only the interactive player records a timeline. A drag previews the
    // exact pose immediately, without running the guest or playing sounds.
    const frames = sound ? [{frame:initial, wakes:advance.wakes.value}] : null;
    if (frames && snapshot.inputs?.length) frames[0].checkpoint = checkpoint(base = machine(source.module), advance.guest);
    function seek(tick) {
      const entry = frames[tick - snapshot.tick];
      if (!entry) throw RangeError('Outside the recorded run');
      state.tick = tick;
      state.over = entry.over;
      delete state.missed;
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
      while (at < end) next(frames[++at].mask);
      return next;
    }
    function materialize() {
      if (!preview) return;
      advance = atFrame(state.tick);
      preview = false;
    }
    // Export from a separate guest. Neither the playhead nor the recorded
    // future moves, even when the player is looking at the losing frame.
    async function clip(from, to) {
      const first = from - snapshot.tick, last = to - snapshot.tick;
      if (first < 0 || first >= last || last >= frames.length) throw RangeError('Outside the recorded run');
      const frame = [...frames[first].frame];
      const demo = frames.slice(first+1, last+1).map(f => f.mask);
      const saved = await freeze(source.module, atFrame(from).guest, from);
      return {stage:{...stage, frame}, ticks:to, demo, snapshot:{dt:state.dt, ...saved}};
    }
    async function repair(mask) {
      try {
        const history = snapshot.inputs.concat(frames.slice(1).map(f => f.mask));
        const response = await fetch('/repair', {
          method:'POST', mode:'same-origin', headers:{'X-Checkpoint':trainer.content},
          body:game === 'blaster' || game.startsWith('world-') ? new Uint32Array(history.concat(mask)) :
            history.concat(mask).map(k => String.fromCharCode(48+k)).join(''),
          signal:AbortSignal.timeout(120000),
        });
        if (!response.ok) throw Error(`Trainer returned ${response.status}`);
        const packed = await response.text();
        const module = await WebAssembly.compile(await load(game, packed));
        if (disposed) return;
        // Never resume a half-executed tick. Replay from the same checkpoint
        // and only install the candidate after the missed step succeeds.
        const retry = source.create(module);
        for (const key of history) retry(key);
        const frame = retry(mask);
        document.querySelector('#wasm-' + game).textContent = packed;
        // Expanded modules can have different page and address tables.
        for (const old of frames) delete old.checkpoint;
        base = undefined;
        source.module = module;
        advance = retry;
        accept(mask, frame);
      } catch (error) {
        console.error(error);
        state.over = 'Could not recover this move. Try again from the cut.';
      }
    }
    function step(mask) {
      if (state.pending) {
        // A press and release between physics steps still gets one tick.
        if (stage.actions) mask = (mask | state.pending) >>> 0;
        else mask ||= state.pending;
        state.pending = 0;
      }
      let frame;
      try {
        materialize();
        if (frames) frames.length = state.tick - snapshot.tick + 1;
        frame = advance(mask);
      } catch (error) {
        if (error instanceof RangeError && sound && trainer?.dataset.game === game) return repair(mask);
        // The failed tick may already have modified guest memory. Only the
        // inputs up to and including the trap can safely leave this instance.
        if (error instanceof RangeError && frames && snapshot.inputs && !stage.origin) state.missed = mask;
        console.error(error);
        state.over = 'This move reached an uncaptured path.';
        return;
      }
      return accept(mask, frame);
    }
    function accept(mask, frame) {
      state.tick++;
      source.update(state, frame, stage, disposed ? undefined : sound);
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
      } else if (game === 'bowling') {
        const {down} = state;
        if (state.tick === ticks) state.over = down === 10 ? 'Strike!' : down ? `${down} of 10 pins down` : 'Gutter ball!';
      } else if (fallen(frame)) state.over = 'Over the edge! Turn and roll together.';
      else if (state.tick === ticks) state.over = 'You stayed on!';
      if (frames) {
        const entry = {mask, frame:frame.slice(), wakes:advance.wakes.value, over:state.over};
        if (frames.length % 45 === 0) entry.checkpoint = checkpoint(base ??= machine(source.module), advance.guest);
        frames.push(entry);
      }
      return frame;
    }
    return {state, step, seek:frames && seek, materialize, clip,
      // A resumed save deliberately has no input history. Native recapture
      // needs a complete tape back to the desktop fixture's entry point.
      recording:frames && snapshot.inputs && !stage.origin ?
        to => snapshot.inputs.concat(frames.slice(1, to - snapshot.tick + 1).map(f => f.mask)) : null,
      get end() { return frames ? snapshot.tick + frames.length - 1 : state.tick; },
      freeze() { materialize(); return freeze(source.module, advance.guest, state.tick); },
      get wakes() { return preview ? {value:frames[state.tick - snapshot.tick].wakes} : advance.wakes; },
      dispose() { disposed = true; }};
  });
}
