import {mount} from './play.mjs';
import {fallen, start} from './native-step.mjs';

// Project Unity's live bodies and spawned pickup onto the procedural stage.
export async function play(data, binary, save) {
  const module = await WebAssembly.compile(binary);
  await mount(data, save, ({snapshot, ticks}) => {
    const state = structuredClone(snapshot);
    const {player, enemy, projectile, pickup, focus} = state.entities;
    const advance = start(module);
    // A save is at most three seconds of input. Rebuild the warm solver and
    // allocator state deterministically, then branch on the next live input.
    for (const mask of state.inputs) advance(mask);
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
      for (const [body, i] of [[player, 2], [enemy, 12], [projectile, 28]]) {
        body.position = {x:frame[i], y:frame[i+1], z:frame[i+2]};
        body.rotation = {x:frame[i+6], y:frame[i+7], z:frame[i+8], w:frame[i+9]};
      }
      focus.yaw = Math.atan2(frame[22], frame[23]);
      pickup.active = !!frame[38];
      if (pickup.active) {
        pickup.position = {x:frame[39], y:frame[40], z:frame[41]};
        pickup.yaw = 2 * Math.asin(frame[42]);
      }
      if (fallen(frame)) state.over = 'Over the edge! Turn and roll together.';
      else if (state.tick === ticks) state.over = 'You stayed on!';
      return frame;
    }
    return {state, step, dispose() {}};
  });
}
