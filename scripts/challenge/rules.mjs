import {fallen} from '../unity/native-step.mjs';
import {lost} from '../godot/step.mjs';

// The two runs share the recorded approach up to the decision. Both the
// failed example and the player's attempt use ordinary controller words.
export function replay(cut, round) {
  return cut.demo.slice(0, round.at).concat(round.replay.flatMap(([n, mask]) => Array(n).fill(mask)));
}

export function aboveTarget({x, z}, {center, radius}) {
  return Math.hypot(x-center[0], z-center[2]) <= radius;
}

export function referee({game, ticks}, {goal, at}) {
  // Replaying a tick after a seek must use its own predecessor, not the
  // landing streak from the discarded future or the recorded approach.
  const streak = goal.type === 'land' && new Uint32Array(ticks + 1);
  return ({tick, entities, score, over}, frame) => {
    if (!frame) return 'missed';
    if (game === 'native' ? fallen(frame) : lost(frame)) return 'lost';
    if (goal.type === 'score' && score >= goal.count) return 'won';
    if (goal.type === 'grow' && entities[0].radius >= goal.radius) return 'won';
    if (goal.type === 'survive' && tick === ticks) return 'won';
    if (goal.type === 'land' && tick > at) {
      const {position} = entities[0];
      // The FPS exposes eye position. A player crossing the right height
      // in midair or standing still on the starting island hasn't landed.
      const inside = aboveTarget(position, goal) && Math.abs(position.y-goal.center[1]) <= goal.tolerance;
      streak[tick] = inside ? streak[tick-1] + 1 : 0;
      if (tick === ticks && streak[tick] >= goal.hold) return 'won';
    }
    if (over || tick === ticks) return 'lost';
  };
}
