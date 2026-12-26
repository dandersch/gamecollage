// Compare the managed boundary independently of accumulated solver drift.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {restore} from './runtime.mjs';

const read = name => readFileSync(new URL(name, import.meta.url), 'utf8');
const out = '../../.cache/unity/';
const cut = JSON.parse(read(out + 'cut.json'));
const {routes} = JSON.parse(read('dont-fall.json'));
const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z);

for (const [name, segments] of Object.entries(routes)) {
  const keys = segments.flatMap(([count, mask]) => Array(count).fill(mask));
  const frames = Object.groupBy(read(out + name + '.jsonl').trim().split('\n').map(JSON.parse), s => s.frame);
  let worst = 0, calls = 0;
  const game = restore(cut, state => ({
    simulate(objects, forces) {
      const frame = frames[state.tick];
      const expected = frame.filter(s => ['Untagged', 'Enemy', 'impulse'].includes(s.type));
      assert.equal(forces.length, expected.length, `force count at ${state.tick}`);
      for (const [i, {id, force, mode}] of forces.entries()) {
        assert.equal(mode ? 'impulse' : state.entities[id].tag, expected[i].type);
        worst = Math.max(worst, distance(force, expected[i].force));
        calls++;
      }
      const next = frames[state.tick + 1] ?? [];
      const player = objects.find(e => e.scripts.PlayerController);
      const enemy = objects.find(e => e.scripts.EnemyController);
      for (const sample of next) {
        if (sample.type === 'PlayerController') player.position = sample.position;
        if (sample.type === 'EnemyController') enemy.position = sample.position;
      }
      return next.filter(s => s.type === 'collision' && s.tag === 'Enemy')
        .map(() => ['OnCollisionEnter', player.id, enemy.id]);
    },
  }));
  for (const [i, mask] of keys.entries()) {
    assert.deepEqual(game.state.random, frames[i].find(s => s.type === 'SpawnManager').random);
    for (const pickup of frames[i].filter(s => s.type === 'YRotate')) {
      const live = Object.values(game.state.entities).find(e => !e.prefab && e.tag === pickup.tag);
      assert.deepEqual(live.position, pickup.position);
    }
    game.step(mask);
  }
  console.log(`${name}: ${calls} force calls, max vector error ${worst}`);
  assert.equal(game.state.tick, keys.length);
  assert.ok(worst < 0.0001);
}
