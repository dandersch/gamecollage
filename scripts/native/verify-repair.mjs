// Run against an --on-demand authoring server. Find a real gap rather
// than assuming that contacts are identical across checkpoints.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync, rmSync} from 'node:fs';
import {join, resolve} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {start as unity, ended} from '../unity/native-step.mjs';
import {start as godot, finished} from '../godot/step.mjs';

const dir = process.argv[3] ? resolve(process.argv[3]) : fileURLToPath(new URL('../../.cache/unity/bowling-live/', import.meta.url));
const saved = join(dir, `verify-${process.pid}.html`);
const read = name => JSON.parse(readFileSync(join(dir, name)));
const module = new WebAssembly.Module(readFileSync(join(dir, 'step.wasm')));
const {game, stage, ticks, snapshot, demo} = read('cut.json');
const pause = stage.actions || stage.layout || game === 'rocket' ? 'KeyP' : 'Space';
const codes = ['ArrowRight','ArrowLeft','KeyW','KeyS','Space'];
if (game === 'squash' || stage.reversed) codes.splice(0, 2, 'ArrowLeft','ArrowRight');
const turns = stage.layout || stage.slots !== undefined ? [5,6,4,stage.button ? 25 : 9,8,0] : [1,2];
const browser = (...args) => execFileSync('agent-browser', ['--session', `repair-${process.pid}`, ...args],
  {encoding:'utf8', timeout:130000, maxBuffer:4 << 20});
const evaluate = code => JSON.parse(browser('eval', code));

function findMiss() {
  for (let tap = 1; tap < Math.min(100, ticks); tap++) {
    const keys = Array.from({length:ticks}, (_, i) => game === 'rocket' ? (i < tap ? 0 : 4) :
      stage.actions || stage.layout ? turns[Math.floor(i/tap) % turns.length] : +(i === tap));
    const advance = stage.actions ? godot(module) : unity(module, stage.frame.length);
    let tick = 0;
    try {
      for (const key of keys) {
        const frame = advance(key);
        if (stage.actions ? finished(frame) : ended(game, frame)) break;
        tick++;
      }
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      if (tick < ticks-1) return {tick, keys:keys.slice(0, tick+1)};
    }
  }
  throw Error('No uncovered turn. Use a fresh --on-demand checkpoint.');
}

const {tick, keys} = findMiss();
try {
  browser('open', process.argv[2]);
  browser('set', 'viewport', '1024', '640', '2');
  browser('wait', '--fn', '!!window.sceneState');
  if (evaluate('sceneState.scene') !== game) browser('press', 'F1');
  browser('wait', '--fn', `window.sceneState?.scene === "${game}"`);
  assert.deepEqual(evaluate(`(async () => {
    const token = document.querySelector('meta[name=trainer][data-game="${game}"]').content;
    const send = async (body, id = token) => (await fetch('/repair', {
      method:'POST', headers:{'X-Checkpoint':id}, body,
    })).status;
    return [await send(new Uint32Array([0]),'stale'), await send('0'), await send(new Uint32Array([128])),
      await send(new Uint32Array(${ticks+1}))];
  })()`), [403,400,400,400]);
  // Drive the actual key handler and pause while the failed tick is in flight.
  const before = evaluate(`(() => {
    const event = (type, code) => window.dispatchEvent(new KeyboardEvent(type, {code}));
    let time = 0;
    performance.now = () => time;
    try {
      event('keydown','${pause}');
      for (const [i, key] of ${JSON.stringify(keys)}.entries()) {
        const pressed = ${JSON.stringify(codes)}.filter((_, bit) => key & (1 << bit));
        for (const code of pressed) event('keydown',code);
        time = (i+1)*${1000*snapshot.dt} + .1;
        if (!pressed.length) event('keyup','KeyD');
        for (const code of pressed) event('keyup',code);
      }
      event('keydown','${pause}');
      return [sceneState.tick, sceneState.repairing, document.querySelector('#save').disabled];
    } finally { delete performance.now; }
  })()`);
  assert.deepEqual(before, [tick, true, true]);
  browser('wait', '--fn', '!sceneState.repairing', '--timeout', '120000');
  const after = evaluate('sceneState');
  assert.equal(after.tick, tick+1);
  assert.equal(after.running, false);
  // A repaired simulation can pass every exchange-page check while the
  // graphics still read old camera, object or visibility addresses.
  if (stage.poseWords || stage.rigid) {
    const start = m => stage.actions ? godot(m, undefined, 0, stage) : unity(m, stage.frame.length, undefined, 0, stage);
    const original = start(module), repaired = start(new WebAssembly.Module(readFileSync(join(dir, 'step.wasm'))));
    assert.deepEqual(repaired.frame(), original.frame());
    for (const key of demo) assert.deepEqual(repaired(key), original(key));
    console.log(`Matched ${demo.length} frames including bound poses across repair`);
  }
  const ref = Object.values(read('references.json')).at(-1);
  assert.equal(ref.resumed, tick, 'x86 did not resume at the last good frame');
  const masks = stage.actions ? ref.keys : Array.from(ref.keys, k => k.charCodeAt(0)-48);
  assert.deepEqual(masks.slice(0, keys.length), keys);
  // A missing collision path can be the terminal frame. Back up so the
  // offline copy has to execute the new code, not just restore its result.
  const offset = Math.max(0, tick - 30);
  const selected = evaluate(`(() => {
    const slider = document.querySelector('#seek');
    slider.value = ${offset};
    slider.dispatchEvent(new Event('input'));
    return sceneState;
  })()`);
  assert.equal(selected.tick, offset);
  assert.equal(selected.over, false);
  const pair = browser('is', 'visible', '#swap').trim() === 'true';
  if (pair) browser('click', '#save');
  browser('download', pair ? '#single' : '#save', saved);
  browser('set', 'offline', 'on');
  browser('open', pathToFileURL(saved).href);
  browser('wait', '--fn', '!!window.sceneState');
  assert.deepEqual(evaluate('sceneState'), {...selected, atCut:true});
  assert.equal(evaluate('!!document.querySelector("meta[name=trainer]")'), false);
  const rows = evaluate(`(() => {
    const game = openCut(), rows = [];
    for (const key of ${JSON.stringify(masks.slice(offset))}) {
      const f = game.step(key).subarray(${stage.actions ? 0 : 2});
      rows.push([...new Uint32Array(f.buffer, f.byteOffset, f.length)]);
    }
    return rows;
  })()`);
  assert.deepEqual(rows, ref.states.slice(offset));
  console.log(`Repaired ${game} frame ${after.tick}, matched ${rows.length} frames offline after rewind`);
} finally {
  browser('close');
  rmSync(saved, {force:true});
}
