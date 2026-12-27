// The page only gets input masks. Compare the simulation here, outside
// the browser; native traces never go into the offline file.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {readFileSync, rmSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

const read = file => readFileSync(new URL(file, import.meta.url), 'utf8');
let routes, extra, kapara;
const browser = (...args) => execFileSync('agent-browser', ['--session', `unity-${process.pid}`, ...args],
  {encoding:'utf8', timeout:120000, maxBuffer:8 << 20});
const state = () => JSON.parse(browser('eval', 'sceneState'));
const distance = (a,b) => Math.hypot(a.x-b.x, a.y-b.y, a.z-b.z);

function simulate(keys, moment, cameras = []) {
  const cut = [JSON.parse(document.querySelector('#data').textContent)].flat().find(c => c.game === sceneState.scene);
  const game = window.openCut(cut[moment]);
  const samples = [];
  try {
    if (cut.game === 'kapara') {
      const objects = Object.values(game.state.entities);
      const player = objects.find(e => e.scripts.PlayerMovement);
      const camera = objects.find(e => e.fov);
      const data = objects.find(e => e.scripts.GameData).scripts.GameData;
      const images = {};
      for (const key of keys) {
        if (game.state.over) break;
        if (cameras.includes(game.state.tick)) images[game.state.tick] = game.render(640,400);
        samples.push({tick:game.state.tick, player:player.position, camera:camera.position, score:data.score});
        game.step(key);
      }
      return {samples, images, over:game.state.over, tick:game.state.tick};
    }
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

function compareImage(name, image, reference, limits = reference ? [24, 32] : [1, 1.5]) {
  const rgb = input => execFileSync('magick', ['png:-', '-depth', '8', 'rgb:-'], {input});
  const expected = rgb(readFileSync(reference ?? new URL(`../../.cache/unity/kapara/${name}.png`, import.meta.url)));
  const actual = rgb(Buffer.from(image.split(',')[1], 'base64'));
  assert.equal(actual.length, 640*400*3);
  assert.equal(expected.length, actual.length);
  // The flat sky fills half the image. Check the course separately so
  // background pixels cannot hide incorrect materials or missing shadows.
  let total = 0, course = 0;
  for (let i = 0; i < actual.length; i++) {
    const error = Math.abs(actual[i] - expected[i]);
    total += error;
    if (i >= actual.length/2) course += error;
  }
  const mean = total / actual.length, road = course / (actual.length/2);
  console.log(`${name}: mean absolute RGB error ${mean.toFixed(3)}, lower half ${road.toFixed(3)}`);
  assert.ok(mean < limits[0] && road < limits[1]);
}

function compareRun(name, offset = 0, moment = offset ? 'extra' : 'snapshot') {
  const keys = kapara.routes[name].flatMap(([n, key]) => Array(n).fill(key)).slice(offset);
  const trace = read(`../../.cache/unity/kapara/${name}.jsonl`).trim().split('\n').map(JSON.parse);
  const end = trace.at(-1);
  const frames = Object.groupBy(trace, s => s.frame);
  const cameras = browser('is', 'visible', '#look').trim() === 'true' ?
    (kapara.cameras[name] ?? []).filter(t => t >= offset) : [];
  const {samples, images, over, tick} = JSON.parse(browser('eval',
    `(${simulate})(${JSON.stringify(keys)}, '${moment}', ${JSON.stringify(cameras)})`));
  for (const t of cameras) compareImage(`${name}-${t}`, images[t]);
  assert.equal(tick, end.frame + 1);
  assert.equal(samples.length, tick - offset);
  assert.equal(over, {'GameManager.CompleteLevel':'won', 'GameManager.EndGame':'lost'}[end.type]);
  let player = 0, camera = 0, score = 0;
  for (const [i, s] of samples.entries()) {
    assert.equal(s.tick, offset + i);
    const frame = frames[s.tick];
    const view = frame.find(e => e.type === 'camera');
    player = Math.max(player, distance(s.player, frame.find(e => e.type === 'PlayerMovement').position));
    camera = Math.max(camera, distance(s.camera, view.position));
    score = Math.max(score, Math.abs(s.score - view.observed));
  }
  console.log(`${name} from ${offset}: ${over} at ${tick}, max errors`, {player, camera, score});
  assert.ok(Math.max(player, camera, score) < .001);
}

function compare(name, offset = 0) {
  const keys = routes[name].flatMap(([n, key]) => Array(n).fill(key)).slice(offset);
  const frames = Object.groupBy(read(`../../.cache/unity/${name}.jsonl`).trim().split('\n').map(JSON.parse), s => s.frame);
  const samples = JSON.parse(browser('eval', `(${simulate})(${JSON.stringify(keys)}, '${offset ? 'extra' : 'snapshot'}')`));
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

function arena() {
  ({routes, extra} = JSON.parse(read('dont-fall.json')));
  for (const name of Object.keys(routes)) compare(name);
  compare(extra.route, extra.offset);

  browser('keydown', 'w');
  browser('wait', '--fn', 'sceneState.position.z > 0.1');
  browser('keyup', 'w');
  browser('click', '#cuts button:nth-child(2)');
  browser('click', '#play');
  browser('wait', '--fn', 'sceneState.wave === 2');
  browser('press', 'Space');
}

function verifyCues(route, offset) {
  // Observe real Web Audio starts on the live player. Replaying an offline
  // prefix must not create an extra volley of impacts on resume.
  const bodies = Number(browser('eval', `[JSON.parse(document.querySelector('#data').textContent)].flat()
    .find(c => c.game === sceneState.scene).stage.bodies?.length ?? 0`));
  const expected = [];
  for (const words of route.states.slice(offset)) {
    for (let i = bodies*12; i < words.length-11 && words[i]; i += 3) expected.push(words.slice(i+1, i+3));
  }
  if (!expected.length) return;
  browser('eval', `(() => {
    window.cues = [];
    const proto = AudioBufferSourceNode.prototype, start = proto.start, connect = proto.connect;
    proto.connect = function(node) { this.level = node.gain; return connect.apply(this, arguments); };
    proto.start = function() {
      if (!this.buffer.getChannelData(0).some(x => x)) throw Error('Empty audio buffer');
      const pair = new Float32Array([this.playbackRate.value, this.level.value]);
      cues.push([...new Uint32Array(pair.buffer)]);
      return start.apply(this, arguments);
    };
    window.resetAudioCheck = () => { proto.start = start; delete proto.connect; };
  })()`);
  browser('click', '#play');
  browser('wait', '--fn', 'sceneState.over');
  assert.deepEqual(JSON.parse(browser('eval', 'cues')), expected);
  browser('eval', 'resetAudioCheck()');
  browser('click', '#retry');
  console.log(`${expected.length} Web Audio starts matched x86 pitch and gain`);
}

function godot(offset = 0) {
  const scene = state().scene, fps = scene === 'blaster';
  const file = new URL('../../.cache/godot4/arena/references.json', import.meta.url);
  const refs = JSON.parse(readFileSync(process.argv[3 + games.indexOf(scene)] || file));
  const demo = refs.clip ?? refs.demo ?? refs.tour ?? refs.score;
  const world = demo.states[0][0] === new Uint32Array(new Float32Array([1234569]).buffer)[0];
  if (offset) {
    const branch = key => JSON.parse(browser('eval', `(() => {
      const game = openCut();
      for (let i = 0; i < 10; ++i) if (!game.step(${key})) throw Error(game.state.over);
      return ${fps} ? game.state.pose[13] : game.state.entities[0].position;
    })()`));
    if (fps) {
      const aim = state().aim[1];
      assert.ok(branch(4095 << 8) > aim && branch(1 << 8) < aim);
    } else if (world) {
      const forward = branch(4);
      assert.deepEqual(branch(4), forward);
      assert.notDeepEqual(forward, branch(8));
    } else {
      const left = branch(1);
      assert.deepEqual(branch(1), left);
      assert.ok(left.x < 0 && branch(2).x > 0);
    }
    const frames = JSON.parse(browser('eval', `(() => {
      const game = openCut();
      return ${JSON.stringify(demo.keys.slice(offset, offset+60))}.map(key => {
        const f = game.step(key);
        return [...new Uint32Array(f.buffer, f.byteOffset, f.length)];
      });
    })()`));
    assert.deepEqual(frames, demo.states.slice(offset, offset+60));
    return;
  }
  let steps = 0, handoffs = 0;
  for (const [name, {keys, states}] of Object.entries(refs)) {
    // Return one digest per route instead of sending every moving body
    // through CDP. No poses or expected hashes enter the browser.
    const result = JSON.parse(browser('eval', `(async () => {
      const game = openCut(), words = [];
      for (const mask of ${JSON.stringify(keys)}) {
        const frame = game.step(mask);
        if (!frame) throw Error(game.state.over);
        words.push(...new Uint32Array(frame.buffer, frame.byteOffset, frame.length));
        if (game.state.over) break;
      }
      const hash = await crypto.subtle.digest('SHA-256', new Uint32Array(words));
      return {tick:game.state.tick, score:game.state.score, spawned:game.state.spawned, health:game.state.health,
        wakes:game.wakes.value, hash:Array.from(new Uint8Array(hash))};
    })()`));
    assert.equal(result.tick, states.length, name);
    const expected = createHash('sha256').update(new Uint32Array(states.flat())).digest();
    assert.deepEqual(Buffer.from(result.hash), expected, name);
    const last = new Float32Array(new Uint32Array(states.at(-1)).buffer);
    if (fps) {
      assert.equal(result.health, last[3]);
      assert.equal(result.score, [15,18,21,24].filter(i => last[i] < 0).length);
      if (name === 'tour') assert.equal(result.score, 4);
    } else if (world) {
      assert.equal(result.score, last[7]);
    } else {
      assert.equal(result.score, last[2]);
      assert.equal(result.spawned, last[4]);
    }
    assert.ok(result.wakes > 0);
    steps += result.tick; handoffs += result.wakes;
  }
  console.log(`native Godot: ${steps} exact browser steps, ${handoffs} completed worker handoffs`);
  if (world || refs.clip) {
    browser('click', '#watch');
    browser('wait', '--fn', 'sceneState.over', '--timeout', '100000');
    assert.equal(state().tick, demo.keys.length);
    const at = Math.floor(demo.keys.length / 4);
    browser('eval', `(() => {
      const slider = document.querySelector('#seek');
      slider.value = ${at};
      slider.dispatchEvent(new Event('input'));
    })()`);
    const index = fps ? 9 : 3;
    const expected = new Float32Array(new Uint32Array(demo.states[at-1]).buffer);
    // CDP round-trips through decimal doubles. Compare the original
    // observation's single-precision words, just as in the route checks.
    assert.deepEqual(new Float32Array(Object.values(state().position)), expected.slice(index,index+3));
    return;
  }
  if (fps) {
    browser('eval', `(() => {
      window.shots = [];
      const proto = AudioBufferSourceNode.prototype, start = proto.start;
      proto.start = function() {
        if (!this.loop && this.buffer.getChannelData(0).some(x => x)) shots.push(this.playbackRate.value);
        return start.apply(this, arguments);
      };
      window.resetShots = () => { proto.start = start; };
    })()`);
    browser('click', '#watch');
    browser('wait', '--fn', 'sceneState.tick >= 122 || sceneState.over');
    browser('press', 'p');
    const {tick, score, weapon} = state();
    assert.equal(score, 1);
    assert.equal(weapon, 1);
    const cues = demo.states.slice(0, tick).filter(row => row[6]).map(row => row[7]);
    const shots = new Float32Array(JSON.parse(browser('eval', 'shots')));
    assert.deepEqual([...new Uint32Array(shots.buffer)], cues);
    assert.ok(shots.length >= 2);
    browser('eval', 'resetShots()');
    browser('eval', `(() => {
      const slider = document.querySelector('#seek');
      slider.value = 32;
      slider.dispatchEvent(new Event('input'));
    })()`);
    assert.equal(state().score, 0);
    assert.equal(state().weapon, 0);
    return;
  }
  assert.equal(refs.score.states.length, 1800);
  browser('click', '#cuts button:nth-child(2)');
  browser('press', 'Space');
  browser('wait', '--fn', 'sceneState.score === 1 || sceneState.over');
  assert.equal(state().score, 1);
  browser('click', '#cuts button:first-child');
  browser('keydown', 'a');
  browser('wait', '--fn', 'sceneState.tick >= 6');
  browser('press', 'p');
  browser('keyup', 'a');
  assert.ok(state().position.x < 0);
  browser('press', 'r');
  browser('click', '#watch');
  browser('wait', '--fn', 'sceneState.tick >= 150');
  browser('press', 'p');
  assert.ok(state().score > 0);
  browser('eval', `(() => {
    const slider = document.querySelector('#seek');
    slider.value = 105;
    slider.dispatchEvent(new Event('input'));
  })()`);
  browser('click', '#prev');
  assert.equal(state().tick, 104);
  assert.equal(state().score, 0);
}

function native(offset = 0) {
  const scene = state().scene;
  const discovered = scene.startsWith('unity-');
  const rocket = scene === 'rocket';
  const file = new URL(`../../.cache/unity/${scene}/references.json`, import.meta.url);
  const path = process.argv[3 + games.indexOf(scene)] || fileURLToPath(file);
  const refs = JSON.parse(readFileSync(path));
  const {rigid, gpu, world, measured, vector} = JSON.parse(browser('eval', `(() => {
    const c = [JSON.parse(document.querySelector('#data').textContent)].flat().find(c => c.game === sceneState.scene);
    return {rigid:!!c.stage.rigid, gpu:!!c.gpu, world:!!c.world, measured:!!c.world?.measured, vector:!!c.stage.layout};
  })()`));
  const lane = scene === 'bowling' || (discovered && !vector);
  if (!offset && ((!refs.clip && (lane || rocket)) || (vector && (gpu || world)))) {
    const before = state();
    const render = (ticks = 0, mask = 0) => JSON.parse(browser('eval', `(() => {
      const game = openCut();
      const keys = ${JSON.stringify(refs.clip?.keys.slice(0, ticks) ?? '')};
      for (let i = 0; i < ${ticks}; i++) game.step(keys ? keys.charCodeAt(i) - 48 : ${mask});
      return game.render(640,400);
    })()`));
    const original = render();
    if (!measured) {
      compareImage(scene, original, join(dirname(path), 'camera.png'), gpu ? [2, 3] : undefined);
      // This second view was never used for binding. A recording indexed
      // by time could match it and still ignore input (checked below).
      const approach = render(vector ? Math.min(70, (refs.clip ?? refs.neutral).keys.length - 1) : 70);
      if (gpu || vector) compareImage('approach', approach, join(dirname(path), 'approach.png'), gpu ? [6, 8] : undefined);
      if (!vector) assert.ok(approach !== render(70, rocket ? 4 : 1), 'Different moves must change the same frame');
    }
    if (rigid) {
      assert.equal(browser('is', 'visible', '#look').trim(), 'false');
    } else {
      assert.equal(browser('get', 'text', '#look').trim(), vector ? 'Physics' : 'Remix');
      browser('click', '#look');
      if (vector) assert.equal(browser('get', 'text', '#look').trim(), gpu ? 'Shaders' : measured ? 'Primitives' : 'Meshes');
      assert.ok(render() !== original, 'Remix must change the view');
      browser('click', '#look');
      assert.ok(render() === original, 'Restore the same camera and poses');
    }
    assert.deepEqual(state(), before);
  }
  const routes = refs.clip ? ['clip'] : vector ? ['neutral'] : rocket ? ['delay-66', 'delay-67'] : lane ? ['straight', 'left', 'right'] : ['wave'];
  const ticks = refs.clip?.keys.length ?? refs.neutral?.keys.length ?? (discovered ? refs.straight.keys.length : lane && JSON.parse(read('bowling.json')).ticks);
  let steps = 0, handoffs = 0;
  for (const [name, {keys, states}] of Object.entries(refs)) {
    if (offset && !routes.includes(name)) continue;
    if (lane) assert.equal(states.length, ticks, name);
    const {rows, wakes, over} = JSON.parse(browser('eval', `(() => {
      const game = openCut(), rows = [], previous = game.wakes.value;
      for (const c of '${keys.slice(offset)}') {
        const frame = game.step(c.charCodeAt(0) - 48);
        if (!frame) throw Error(game.state.over);
        rows.push([...new Uint32Array(frame.buffer, frame.byteOffset + 8, frame.length - 2)]);
        if (game.state.over) break;
      }
      return {rows, wakes:game.wakes.value - previous, over:!!game.state.over};
    })()`));
    if (vector && (!refs.clip || name === 'clip')) assert.ok(over, `${name}: expected a clip boundary`);
    assert.equal(rows.length, states.length - offset, name);
    rows.forEach((row, i) => assert.deepEqual(row, states[offset+i], `${name} tick ${offset+i}`));
    assert.ok(wakes > 0, `${name}: worker never ran`);
    handoffs += wakes;
    steps += rows.length;
  }
  assert.ok(steps > 0);
  console.log(`native Unity from ${offset}: ${steps} exact browser steps, ${handoffs} completed worker handoffs`);
  if (vector && !refs.clip) {
    // The selected actor need not be the first rigid body. Exercise the
    // physical key handler, then save a neutral prefix for branching.
    const {stage} = JSON.parse(readFileSync(join(dirname(path), 'cut.json')));
    const key = stage.button ? ' ' : 'w';
    const mask = stage.button ? 16 : 4;
    const render = (input, fresh) => browser('eval', `(() => {
      const game = openCut(${fresh ? `[JSON.parse(document.querySelector('#data').textContent)].flat().find(c => c.game === sceneState.scene).snapshot` : ''});
      for (let i = game.state.tick; i < ${offset + 20}; i++) {
        if (!game.step(i < ${offset} ? 0 : ${input})) throw Error(game.state.over);
      }
      return game.render(320,200);
    })()`);
    const moving = render(mask);
    assert.notEqual(moving, render(0), 'Steering must change the rendered scene');
    if (offset) {
      assert.equal(moving, render(mask, true), 'Restored branch differs from fresh play');
      return;
    }
    browser('keydown', key);
    browser('wait', '--fn', 'sceneState.tick >= 12 || sceneState.over');
    browser('press', 'p');
    browser('keyup', key);
    const {position, tick} = state();
    const row = refs[stage.button ? 'action-neutral' : 'forward'].states[tick-1];
    const at = stage.player * 12;
    assert.deepEqual(new Float32Array(Object.values(position)), new Float32Array(new Uint32Array(row.slice(at,at+3)).buffer));
    browser('click', '#retry');
    browser('click', '#play');
    browser('wait', '--fn', 'sceneState.over');
    browser('eval', `(() => {
      const slider = document.querySelector('#seek');
      slider.value = 5;
      slider.dispatchEvent(new Event('input'));
    })()`);
    assert.equal(state().tick, 5);
    return;
  }
  if (refs.clip) {
    if (offset) return;
    browser('click', '#watch');
    browser('wait', '--fn', 'sceneState.over', '--timeout', '60000');
    assert.equal(state().tick, ticks);
    browser('click', '#seek');
    assert.ok(state().tick > 0 && state().tick < ticks);
    if (vector) {
      const {stage} = JSON.parse(readFileSync(join(dirname(path), 'cut.json')));
      const {position, tick} = state();
      const row = new Float32Array(new Uint32Array(refs.clip.states[tick-1]).buffer);
      const at = 12 * stage.player;
      assert.deepEqual(new Float32Array(Object.values(position)), row.slice(at, at+3));
    }
    return;
  }
  if (rocket) {
    if (offset) return;
    browser('click', '#cuts button:nth-child(2)');
    assert.equal(state().tick, 66);
    // Unlike press, agent-browser keydown takes the literal space.
    browser('keydown', ' ');
    browser('wait', '--fn', 'sceneState.over', '--timeout', '60000');
    browser('keyup', ' ');
    assert.equal(state().landing, 2);
    assert.equal(state().tick, refs['delay-66'].keys.length);
    browser('click', '#cuts button:first-child');
    browser('click', '#play');
    browser('wait', '--fn', 'sceneState.over');
    assert.equal(state().landing, 3);
    assert.equal(state().tick, refs.coast.keys.length);
    // Rewind to the last safe ignition. Waiting one extra tick after
    // reopening the same midair moment must change the outcome.
    browser('eval', `(() => {
      const slider = document.querySelector('#seek');
      slider.value = 66;
      slider.dispatchEvent(new Event('input'));
    })()`);
    assert.equal(state().tick, 66);
    return;
  }
  verifyCues(lane ? refs.straight : offset ? refs.wave : refs.impact, offset);
  if (lane) {
    if (offset) {
      assert.equal(steps, routes.length * (ticks - offset));
      return;
    }
    // Compare the actual key handler, not just the direct step API. Every
    // tick up to the pause must turn, including those between old beats.
    const positive = discovered ? JSON.parse(readFileSync(join(dirname(path), 'stage.json'))).keys[1] : 'd';
    browser('keydown', positive);
    browser('wait', '--fn', 'sceneState.tick >= 8');
    browser('press', 'Space');
    browser('keyup', positive);
    const {tick, position} = state();
    if (rigid) {
      // The exchange no longer contains positions. Compare keyboard and
      // direct controls, then distinguish a pin impact from a gutter ball.
      const shot = (key, n) => JSON.parse(browser('eval', `(() => {
        const game = openCut();
        for (let i = 0; i < ${n}; i++) if (!game.step(${key})) throw Error(game.state.over);
        return {position:game.state.entities[0].position, down:game.state.down};
      })()`));
      assert.deepEqual(position, shot(1, tick).position);
      assert.notDeepEqual(position, shot(0, tick).position);
      if (discovered) {
        assert.notDeepEqual(position, shot(2, tick).position);
        assert.equal(state().down, undefined);
      } else {
        assert.ok(shot(0, ticks).down > 0);
        assert.equal(shot(1, ticks).down, 0);
      }
    } else {
      // CDP prints decimal numbers. Compare in the player's binary32 format.
      const xyz = new Float32Array([position.x, position.y, position.z]);
      assert.deepEqual([...new Uint32Array(xyz.buffer)], refs['right-hold'].states[tick-1].slice(0,3));
    }
    // Save before the three paths split. Reopening must still accept the
    // left and right single-tick taps and the straight continuation.
    browser('click', '#retry');
    browser('click', '#play');
    browser('wait', '--fn', 'sceneState.tick >= 15');
    browser('press', 'Space');
    assert.ok(state().tick <= refs.right.keys.indexOf('1'));
  } else if (offset) {
    const branch = key => JSON.parse(browser('eval', `(() => {
      const game = openCut();
      for (let i = 0; i < 30; i++) game.step(${key});
      return game.state.entities[0].position;
    })()`));
    const forward = branch(5);
    assert.deepEqual(forward, branch(5));
    assert.notDeepEqual(forward, branch(10));
  } else {
    const before = state();
    const image = () => browser('eval', 'openCut().render(320,200)');
    const lit = image();
    browser('click', '#look');
    assert.equal(browser('get', 'text', '#look').trim(), 'Unity light');
    assert.notEqual(image(), lit);
    browser('click', '#look');
    assert.equal(image(), lit);
    assert.deepEqual(state(), before);
    // Restoring the second wave requires the worker and the spawn history.
    browser('click', '#cuts button:nth-child(2)');
    assert.ok(state().wakes > 0);
    const wave = JSON.parse(browser('eval', `(() => {
      const game = openCut(), player = game.state.entities[0];
      const rivals = Object.values(game.state.entities).filter(e => e.active && !e.controlled &&
        Math.abs(e.radius - player.radius) < .01).length;
      const initial = player.radius;
      while (!game.state.over) game.step(4);
      return {rivals, enlarged:player.radius > 2*initial, tick:game.state.tick};
    })()`));
    assert.deepEqual(wave, {rivals:2, enlarged:true, tick:refs.giant.keys.length});
    browser('click', '#play');
    browser('wait', '--fn', 'sceneState.tick >= 250');
    browser('press', 'Space');
    assert.ok(state().tick <= refs.wave.keys.length - 30);
  }
}

function runner() {
  kapara = JSON.parse(read('kapara.json'));
  const cut = JSON.parse(read('../../.cache/unity/kapara/cut.json'));
  if (cut.graphics || cut.gpu) {
    const before = state();
    browser('click', '#look');
    assert.equal(browser('get', 'text', '#look').trim(), 'Original');
    assert.deepEqual(state(), before);
    browser('click', '#look');
    assert.equal(browser('get', 'text', '#look').trim(), 'Remix');
    assert.deepEqual(state(), before);
  }
  for (const name of Object.keys(kapara.routes)) compareRun(name);
  for (const name of ['finish','drift']) compareRun(name, kapara.extra.offset);
  browser('keydown', 'ArrowRight');
  browser('wait', '--fn', 'sceneState.position.x > 0.1');
  browser('keyup', 'ArrowRight');
  browser('click', '#cuts button:nth-child(2)');
  browser('click', '#play');
  browser('wait', '--fn', 'sceneState.tick > 570');
  browser('press', 'Space');
}

const save = new URL(`../../.cache/unity/verify-${process.pid}.html`, import.meta.url);
const pair = new URL(`pair-${process.pid}.html`, save);
let first, other, games;
try {
  browser('open', process.argv[2] ?? new URL('../../.cache/unity/site/index.html', import.meta.url).href);
  browser('set', 'viewport', '1024', '640', '2');
  browser('wait', '--fn', '!!window.sceneState');
  first = state().scene;
  const check = {'dont-fall':arena, kapara:runner, native, bowling:native, rocket:native, squash:godot, blaster:godot,
    racing:godot, platformer:godot};
  games = JSON.parse(browser('eval', `([JSON.parse(document.querySelector('#data').textContent)].flat().map(c => c.game))`));
  for (const game of games) {
    if (game.startsWith('world-')) check[game] = godot;
    if (game.startsWith('unity-')) check[game] = native;
  }
  check[first]();
  const paused = state();
  assert.equal(paused.running, false);
  assert.equal(paused.atCut, false);
  if (games.length > 1) {
    const parked = [paused];
    for (const game of games.slice(1)) {
      browser('press', 'F1');
      assert.equal(state().scene, game);
      check[game]();
      parked.push(state());
    }
    other = parked[1];
    browser('click', '#swap');
    assert.deepEqual(state(), paused);
    for (const expected of [...parked.slice(1), paused]) {
      browser('press', 'F1');
      assert.deepEqual(state(), expected);
    }
  }
  const graphics = browser('is', 'visible', '#look');
  const lifted = check[first] === native || check[first] === godot;
  if (other && lifted) {
    browser('click', '#save');
    browser('download', '#pair', fileURLToPath(pair));
    browser('set', 'offline', 'on');
    browser('open', pair.href);
    browser('wait', '--fn', '!!window.sceneState');
    assert.deepEqual(state(), {...paused, atCut:true});
    browser('press', 'F1');
    assert.deepEqual(state(), {...other, atCut:true});
    check[other.scene](other.tick);
    browser('press', 'F1');
    assert.deepEqual(state(), {...paused, atCut:true});
    console.log(`offline pair: ${first} at ${paused.tick}, ${other.scene} at ${other.tick}`);
    browser('click', '#save');
    browser('download', '#single', fileURLToPath(save));
  } else browser('download', '#save', fileURLToPath(save));
  browser('set', 'offline', 'on');
  browser('open', save.href);
  browser('wait', '--fn', '!!window.sceneState');
  assert.deepEqual(state(), {...paused, atCut: true});
  assert.equal(browser('eval', 'document.querySelectorAll("script[id^=wasm-]").length').trim(), '1');
  assert.equal(browser('is', 'visible', '#swap').trim(), 'false');
  assert.equal(browser('is', 'visible', '#look'), graphics);
  if (lifted) {
    const saved = JSON.parse(browser('eval', `JSON.parse(document.querySelector('#data').textContent).saved`));
    assert.equal(saved.tick, paused.tick);
    assert.ok(saved.delta && !saved.inputs);
    check[first](paused.tick);
  } else if (first === 'kapara') {
    assert.ok(paused.tick < 652, 'save before the two native input paths split');
    for (const name of ['finish','drift']) compareRun(name, paused.tick, 'saved');
  } else {
    const branch = key => JSON.parse(browser('eval', `(${simulate})(Array(32).fill(${key}), 'saved')`));
    const forward = branch(4);
    assert.deepEqual(forward, branch(4));
    assert.notDeepEqual(forward.at(-1).player, branch(8).at(-1).player);
  }
  console.log(`offline ${first} at tick ${paused.tick}: divergent branches`);
} finally {
  rmSync(pair, {force:true});
  rmSync(save, {force:true});
  browser('close');
}
