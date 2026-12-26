import {mount} from './play.mjs';
import {cameraWords, fallen, start, stride} from './native-step.mjs';

// Slots belong to collider lifetimes. A despawn clears the slot, even
// when its replacement has the same dimensions and uses the same material.
function observe(state, frame) {
  const {entities} = state;
  const camera = frame.length - cameraWords;
  for (let i = 2; i < camera; i += stride) {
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
  const eye = entities.camera;
  eye.position = {x:frame[camera], y:frame[camera+1], z:frame[camera+2]};
  const {x,y,z,w} = eye.rotation = {x:frame[camera+3], y:frame[camera+4], z:frame[camera+5], w:frame[camera+6]};
  entities.focus.yaw = Math.atan2(2*(x*z+w*y), 1-2*(x*x+y*y));
}

export async function play(data, load, save) {
  const modules = new Map();
  for (const cut of [data].flat()) {
    const {fov, rim, frame} = cut.stage;
    cut.snapshot.entities = {camera:{fov, rim, parent:'focus', scripts:{}}, focus:{scripts:{}}};
    observe(cut.snapshot, frame);
    modules.set(cut.game, {module:await WebAssembly.compile(await load(cut.game)), initial:cut.snapshot});
  }
  await mount(data, save, ({game, stage, snapshot, ticks, nudges, pulse}, sound) => {
    const {module, initial} = modules.get(game);
    const state = structuredClone({...initial, ...snapshot});
    const advance = start(module, stage.frame.length);
    // Rebuild both stacks and the warm solver before branching on new input.
    for (const mask of state.inputs) observe(state, advance(mask));
    function step(mask) {
      if (nudges) {
        // Queue a tap until the next beat. A held key nudges on each beat.
        // Save the actual keyboard pulses so a cut can bisect a pulse.
        const tick = state.tick;
        const beat = nudges.find(t => tick < t + pulse);
        if (beat === undefined) mask = 0;
        else if (tick > beat) mask = state.inputs[beat];
        else {
          if (mask) state.pending = mask === 3 ? 0 : mask;
          mask = tick === beat ? state.pending || 0 : 0;
          if (tick === beat) state.pending = 0;
        }
      }
      let frame;
      try {
        frame = advance(mask);
      } catch (error) {
        console.error(error);
        state.over = 'This move reached an uncaptured path.';
        return;
      }
      state.inputs.push(mask);
      state.tick++;
      observe(state, frame);
      if (nudges) {
        // GameManager.PinCount tests the world height of local +Z. Report
        // the live count without entering the release's score/menu phase.
        let down = 0;
        for (let id = 1; id <= 10; id++) {
          const pin = state.entities[id], {x,y,z,w} = pin.rotation;
          if (pin.position.y + 2*(y*z - x*w) < 1.245) down++;
        }
        if (down > (state.down ?? 0)) sound?.(3);
        state.down = down;
        if (state.tick === ticks) state.over = down === 10 ? 'Strike!' : down ? `${down} of 10 pins down` : 'Gutter ball!';
      } else if (fallen(frame)) state.over = 'Over the edge! Turn and roll together.';
      else if (state.tick === ticks) state.over = 'You stayed on!';
      return frame;
    }
    return {state, step, wakes:advance.wakes, dispose() {}};
  });
}
