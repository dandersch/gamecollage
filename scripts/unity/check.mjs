// Compare the managed boundary independently of accumulated solver drift.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {restore} from './runtime.mjs';

const read = name => readFileSync(new URL(name, import.meta.url), 'utf8');
const out = '../../.cache/unity/';
const cut = JSON.parse(read(out + 'cut.json'));
const {routes, extra} = JSON.parse(read('dont-fall.json'));
const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z);

for (const name of Object.keys(routes)) compare(name, cut.snapshot);
compare(extra.route, cut.extra);

function compare(name, snapshot) {
  const segments = routes[name];
  const keys = segments.flatMap(([count, mask]) => Array(count).fill(mask));
  const frames = Object.groupBy(read(out + name + '.jsonl').trim().split('\n').map(JSON.parse), s => s.frame);
  let worst = 0, calls = 0;
  const tags = new Map();
  const game = restore({...cut, snapshot}, state => ({
    simulate(objects, forces) {
      const frame = frames[state.tick];
      const expected = frame.filter(s => ['Untagged', 'Enemy', 'impulse'].includes(s.type));
      assert.equal(forces.length, expected.length, `force count at ${state.tick}`);
      for (const [i, {id, force, mode}] of forces.entries()) {
        assert.equal(mode ? 'impulse' : tags.get(id), expected[i].type);
        worst = Math.max(worst, distance(force, expected[i].force));
        calls++;
      }
      const next = frames[state.tick + 1] ?? [];
      const player = objects.find(e => e.scripts.PlayerController);
      for (const script of ['PlayerController', 'EnemyController', 'MoveForward']) {
        const bodies = objects.filter(e => e.scripts[script]);
        for (const sample of next.filter(s => s.type === script)) {
          const e = bodies.shift();
          e.position = sample.position;
          e.rotation = sample.rotation;
        }
      }
      return next.filter(s => s.type === 'trigger' || s.type === 'collision' && s.tag === 'Enemy')
        .map(s => [s.type === 'trigger' ? 'OnTriggerEnter' : 'OnCollisionEnter', player.id,
          objects.find(e => e.tag === s.tag && !e.scripts.MoveForward).id]);
    },
  }));
  for (let i = snapshot.tick; i < keys.length; i++) {
    for (const e of Object.values(game.state.entities)) tags.set(e.id, e.tag);
    assert.deepEqual(game.state.random, frames[i].find(s => s.type === 'SpawnManager').random);
    for (const pickup of frames[i].filter(s => s.type === 'YRotate' && s.tag !== 'Untagged')) {
      const live = Object.values(game.state.entities).find(e => !e.prefab && e.tag === pickup.tag);
      assert.deepEqual(live.position, pickup.position);
    }
    game.step(keys[i]);
  }
  console.log(`${name} from ${snapshot.tick}: ${calls} force calls, max vector error ${worst}`);
  assert.equal(game.state.tick, keys.length);
  assert.ok(worst < 0.0001);
}
