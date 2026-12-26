import {mount} from './play.mjs';
import {camera, fallen, start, stride} from './native-step.mjs';

// Slots belong to collider lifetimes. A despawn clears the slot, even
// when its replacement has the same dimensions and uses the same material.
function observe(state, frame) {
  const {entities} = state;
  for (let i = 2; i < camera; i += stride) {
    const id = (i - 2) / stride;
    const body = entities[id] ??= {id, controlled:id === 0, scripts:{}, scale:{x:1}};
    body.radius = frame[i+10];
    body.trigger = frame[i+11];
    body.active = !!(body.radius || body.trigger);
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

export async function play(data, binary, save) {
  const module = await WebAssembly.compile(binary);
  const {fov, rim, frame} = data.stage;
  data.snapshot.entities = {camera:{fov, rim, parent:'focus', scripts:{}}, focus:{scripts:{}}};
  observe(data.snapshot, frame);
  await mount(data, save, ({snapshot, ticks}) => {
    const state = structuredClone({...data.snapshot, ...snapshot});
    const advance = start(module);
    // Rebuild both stacks and the warm solver before branching on new input.
    for (const mask of state.inputs) observe(state, advance(mask));
    function step(mask) {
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
      if (fallen(frame)) state.over = 'Over the edge! Turn and roll together.';
      else if (state.tick === ticks) state.over = 'You stayed on!';
      return frame;
    }
    return {state, step, wakes:advance.wakes, dispose() {}};
  });
}
