import {mount} from './play.mjs';
import {cameraWords, fallen, start, stride} from './native-step.mjs';
import {lost, start as godot, observe as actors} from '../godot/step.mjs';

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
}

export async function play(data, load, save) {
  const modules = new Map();
  const trainer = document.querySelector('meta[name=trainer]');
  for (const cut of [data].flat()) {
    const {fov, rim, frame} = cut.stage;
    const arena = cut.game === 'squash';
    const update = arena ? actors : observe;
    if (!arena) cut.snapshot.entities = {camera:{fov, rim, parent:'focus', scripts:{}}, focus:{scripts:{}}};
    update(cut.snapshot, frame, cut.stage);
    modules.set(cut.game, {module:await WebAssembly.compile(await load(cut.game)), initial:cut.snapshot,
      update, create:arena ? godot : module => start(module, frame.length)});
  }
  await mount(data, save, ({game, stage, snapshot, ticks}, sound) => {
    const source = modules.get(game);
    const state = structuredClone({...source.initial, ...snapshot});
    let advance = source.create(source.module), disposed = false;
    // Rebuild both stacks and the warm solver before branching on new input.
    for (const mask of state.inputs) source.update(state, advance(mask), stage);
    async function repair(mask) {
      try {
        const response = await fetch('/repair', {
          method:'POST', mode:'same-origin', headers:{'X-Checkpoint':trainer.content},
          body:state.inputs.concat(mask).map(k => String.fromCharCode(48+k)).join(''),
          signal:AbortSignal.timeout(120000),
        });
        if (!response.ok) throw Error(`Trainer returned ${response.status}`);
        const packed = await response.text();
        const module = await WebAssembly.compile(await load(game, packed));
        if (disposed) return;
        // Never resume a half-executed tick. Replay from the same checkpoint
        // and only install the candidate after the missed step succeeds.
        const retry = source.create(module);
        for (const key of state.inputs) retry(key);
        const frame = retry(mask);
        document.querySelector('#wasm-' + game).textContent = packed;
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
        if (game === 'squash') mask |= state.pending;
        else mask ||= state.pending;
        state.pending = 0;
      }
      let frame;
      try {
        frame = advance(mask);
      } catch (error) {
        if (error instanceof RangeError && sound && trainer?.dataset.game === game) return repair(mask);
        console.error(error);
        state.over = 'This move reached an uncaptured path.';
        return;
      }
      return accept(mask, frame);
    }
    function accept(mask, frame) {
      state.inputs.push(mask);
      state.tick++;
      source.update(state, frame, stage, disposed ? undefined : sound);
      if (game === 'squash') {
        if (lost(frame)) state.over = `Caught! ${state.score} stomp${state.score === 1 ? '' : 's'}.`;
        else if (state.tick === ticks) state.over = `Time up! ${state.score} stomps.`;
      } else if (game === 'bowling') {
        // GameManager.PinCount tests the world height of local +Z. Report
        // the live count without entering the release's score/menu phase.
        let down = 0;
        for (let id = 1; id <= 10; id++) {
          const pin = state.entities[id], {x,y,z,w} = pin.rotation;
          if (pin.position.y + 2*(y*z - x*w) < 1.245) down++;
        }
        state.down = down;
        if (state.tick === ticks) state.over = down === 10 ? 'Strike!' : down ? `${down} of 10 pins down` : 'Gutter ball!';
      } else if (fallen(frame)) state.over = 'Over the edge! Turn and roll together.';
      else if (state.tick === ticks) state.over = 'You stayed on!';
      return frame;
    }
    return {state, step, get wakes() { return advance.wakes; }, dispose() { disposed = true; }};
  });
}
