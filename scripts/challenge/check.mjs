// Reject an incompatible cut before replacing the author's last export.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {prepareGames} from '../unity/native-play.mjs';
import {referee, replay} from './rules.mjs';

const {challenge, cuts} = JSON.parse(readFileSync(0, 'utf8'));
assert.equal(cuts.length, 2, 'Choose two cuts');
assert.equal(challenge.rounds.length, cuts.length);
assert.ok(typeof challenge.title === 'string' && challenge.title.trim(), 'Choose a challenge title');
const files = new Map(cuts.map(({game}, i) => [game, process.argv[i+2]]));
const open = await prepareGames(cuts, game => readFileSync(files.get(game)), {strict:true});
for (const [i, cut] of cuts.entries()) {
  const {game, snapshot, stage, ticks, demo} = cut;
  const round = challenge.rounds[i], {at, goal} = round;
  assert.equal(game, round.game, `Round ${i+1} needs ${round.game}`);
  for (const key of ['name', 'objective', 'hint', 'retry', 'lost', 'won'])
    assert.ok(typeof round[key] === 'string' && round[key].trim(), `Round ${i+1} needs ${key}`);
  assert.ok(!cut.saved && !snapshot.tick && snapshot.inputs?.length === 0 && demo?.length === ticks,
    'Choose a recorded interval from its first frame');
  assert.ok(Number.isInteger(at) && at >= 0 && at < ticks, 'Decision outside the cut');
  assert.ok(!stage.origin || stage.recording, 'A later cut needs a marked recording for missed moves');
  assert.ok(game === 'native' && ['survive', 'grow'].includes(goal.type) ||
    game === 'blaster' && ['land', 'score'].includes(goal.type), 'Unsupported objective');
  if (goal.type === 'score') assert.ok(Number.isInteger(goal.count) && goal.count > 0);
  if (goal.type === 'grow' || goal.type === 'land') assert.ok(Number.isFinite(goal.radius) && goal.radius > 0);
  if (goal.type === 'land') {
    assert.ok(goal.center.length === 3 && goal.center.every(Number.isFinite) && Number.isFinite(goal.tolerance) && goal.tolerance > 0);
    assert.ok(Number.isInteger(goal.hold) && goal.hold > 0 && goal.hold <= ticks-at);
  }
  let length = at;
  for (const [n, key] of round.replay) {
    assert.ok(Number.isInteger(n) && n > 0 && key === (key >>> 0) && !(key & (game === 'native' ? ~15 : 128)));
    length += n;
    assert.ok(length <= ticks, 'Replay exceeds the cut');
  }
  for (const [keys, expect] of [[replay(cut, round), 'lost'], [demo, 'won']]) {
    const {step, state} = open(cut);
    const judge = referee(cut, round);
    let result;
    for (const key of keys) {
      result = judge(state, step(key));
      if (result) break;
    }
    const {tick} = state;
    assert.ok(tick > at && result === expect, `${round.name}: expected ${expect} after frame ${at}, got ${result} at ${tick}`);
    console.log(`${round.name}: ${result} at frame ${tick}`);
  }
}
