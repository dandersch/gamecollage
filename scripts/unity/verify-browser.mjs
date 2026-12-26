// The page only gets input masks. Compare the independent PhysX simulation
// here, outside the browser; native traces never go into the offline file.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync, rmSync} from 'node:fs';
import {fileURLToPath} from 'node:url';

const read = file => readFileSync(new URL(file, import.meta.url), 'utf8');
const {routes, extra} = JSON.parse(read('dont-fall.json'));
const browser = (...args) => execFileSync('agent-browser', ['--session', `unity-${process.pid}`, ...args],
  {encoding:'utf8', timeout:60000, maxBuffer:8 << 20});

function simulate(keys, moment) {
  const cut = JSON.parse(document.querySelector('#data').textContent);
  const game = window.openCut(cut[moment]);
  const samples = [];
  try {
    for (const key of keys) {
      const {entities, forces, tick} = game.state;
      const active = Object.values(entities).filter(e => !e.prefab && e.active);
      const positions = name => active.filter(e => e.scripts[name]).map(e => e.position);
      const player = active.find(e => e.scripts.PlayerController).scripts.PlayerController;
      samples.push({tick, player:positions('PlayerController')[0], enemies:positions('EnemyController'),
        projectile:positions('MoveForward')[0], hit:forces.some(f => f.mode === 1),
        powered:!!player.hasPowerUp, wave:entities[player.spawnManager].scripts.SpawnManager.WaveNumber});
      game.step(key);
    }
  } finally { game.dispose(); }
  return samples;
}

function compare(name, offset = 0) {
  const keys = routes[name].flatMap(([n, key]) => Array(n).fill(key)).slice(offset);
  const frames = Object.groupBy(read(`../../.cache/unity/${name}.jsonl`).trim().split('\n').map(JSON.parse), s => s.frame);
  const samples = JSON.parse(browser('eval', `(${simulate})(${JSON.stringify(keys)}, '${offset ? 'extra' : 'snapshot'}')`));
  const distance = (a,b) => Math.hypot(a.x-b.x, a.y-b.y, a.z-b.z);
  let player = 0, enemy = 0, projectile = 0;
  const hits = [], expected = [];
  for (const [i, sample] of samples.entries()) {
    assert.equal(sample.tick, offset + i);
    const frame = frames[sample.tick];
    player = Math.max(player, distance(sample.player, frame.find(s => s.type === 'PlayerController').position));
    const ball = frame.find(s => s.type === 'MoveForward');
    assert.equal(!!sample.projectile, !!ball);
    if (ball) projectile = Math.max(projectile, distance(sample.projectile, ball.position));
    const enemies = frame.filter(s => s.type === 'EnemyController');
    assert.equal(sample.enemies.length, enemies.length);
    for (const [j, e] of enemies.entries()) enemy = Math.max(enemy, distance(sample.enemies[j], e.position));
    if (sample.hit) hits.push(sample.tick);
    if (frame.some(s => s.type === 'impulse')) expected.push(sample.tick);
  }
  console.log(`${name} from ${offset}: ${samples.length} ticks, hits ${hits} vs ${expected}, max errors`, {player,enemy,projectile});
  assert.equal(samples.length, keys.length);
  // Different solvers amplify contact errors. Keep player drift below half a
  // radius and the moving hazards within one large ball's diameter.
  assert.ok(player < .375 && enemy < 3 && projectile < 3);
  assert.equal(hits.length, expected.length);
  assert.ok(hits.every((tick,i) => Math.abs(tick - expected[i]) <= (offset ? 0 : 1)));
  if (name === extra.route) {
    const pickup = Object.values(frames).flat().find(s => s.type === 'trigger' && s.tag === 'PowerUp');
    assert.ok(Math.abs(samples.find(s => s.powered).tick - pickup.frame) <= (offset ? 0 : 3));
    const wave = samples.find(s => s.wave === 2);
    const native = Object.values(frames).find(f => f.filter(s => s.type === 'EnemyController').length === 2);
    assert.equal(wave.tick, native[0].frame);
    for (const [j, e] of native.filter(s => s.type === 'EnemyController').entries())
      assert.ok(distance(wave.enemies[j], e.position) < 1e-5);
  }
}

const save = new URL(`../../.cache/unity/verify-${process.pid}.html`, import.meta.url);
try {
  browser('open', process.argv[2] ?? new URL('../../.cache/unity/site/index.html', import.meta.url).href);
  browser('set', 'viewport', '1024', '640', '2');
  browser('wait', '--fn', '!!window.sceneState');
  for (const name of Object.keys(routes)) compare(name);
  compare(extra.route, extra.offset);

  browser('keydown', 'w');
  browser('wait', '--fn', 'sceneState.position.z > 0.1');
  browser('keyup', 'w');
  browser('click', '#cuts button:nth-child(2)');
  browser('click', '#play');
  browser('wait', '--fn', 'sceneState.wave === 2');
  browser('press', 'Space');
  const paused = JSON.parse(browser('eval', 'sceneState'));
  assert.equal(paused.running, false);
  assert.equal(paused.atCut, false);
  browser('download', '#save', fileURLToPath(save));
  browser('set', 'offline', 'on');
  browser('open', save.href);
  browser('wait', '--fn', '!!window.sceneState');
  assert.deepEqual(JSON.parse(browser('eval', 'sceneState')), {...paused, atCut: true});
  const branch = key => JSON.parse(browser('eval', `(${simulate})(Array(32).fill(${key}), 'saved')`));
  const forward = branch(4);
  assert.deepEqual(forward, branch(4));
  assert.notDeepEqual(forward.at(-1).player, branch(8).at(-1).player);
  console.log(`offline wave ${paused.wave} at tick ${paused.tick}: repeatable and divergent branches`);
} finally {
  rmSync(save, {force:true});
  browser('close');
}
