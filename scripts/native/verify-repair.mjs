// Run against an --on-demand authoring server. Find a real gap rather
// than assuming that contacts are identical across checkpoints.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync, rmSync} from 'node:fs';
import {join, resolve} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {start as unity} from '../unity/native-step.mjs';
import {start as godot, lost} from '../godot/step.mjs';

const dir = process.argv[3] ? resolve(process.argv[3]) : fileURLToPath(new URL('../../.cache/unity/bowling-live/', import.meta.url));
const saved = join(dir, `verify-${process.pid}.html`);
const read = name => JSON.parse(readFileSync(join(dir, name)));
const module = new WebAssembly.Module(readFileSync(join(dir, 'step.wasm')));
const {game, stage, ticks, snapshot} = read('cut.json');
const arena = game === 'squash';
const pause = arena ? 'KeyP' : 'Space';
const browser = (...args) => execFileSync('agent-browser', ['--session', `repair-${process.pid}`, ...args],
  {encoding:'utf8', timeout:130000, maxBuffer:4 << 20});
const evaluate = code => JSON.parse(browser('eval', code));

function findMiss() {
  for (let tap = 1; tap < Math.min(100, ticks); tap++) {
    const keys = Array.from({length:ticks}, (_, i) => arena ?
      (Math.floor(i/tap) % 2 ? 1 : 2) : +(i === tap));
    const advance = arena ? godot(module) : unity(module, stage.frame.length);
    let tick = 0;
    try {
      for (const key of keys) {
        const frame = advance(key);
        if (arena && lost(frame)) break;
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
  browser('wait', '--fn', `window.sceneState?.scene === "${game}"`);
  assert.deepEqual(evaluate(`(async () => {
    const token = document.querySelector('meta[name=trainer]').content;
    const send = async (body, id = token) => (await fetch('/repair', {
      method:'POST', headers:{'X-Checkpoint':id}, body,
    })).status;
    return [await send('0','stale'), await send('${arena ? 'P' : '4'}'), await send('0'.repeat(${ticks+1}))];
  })()`), [403,400,400]);
  // Drive the actual key handler and pause while the failed tick is in flight.
  const before = evaluate(`(() => {
    const event = (type, code) => window.dispatchEvent(new KeyboardEvent(type, {code}));
    let time = 0;
    performance.now = () => time;
    try {
      event('keydown','${pause}');
      for (const [i, key] of ${JSON.stringify(keys)}.entries()) {
        const code = key === 2 ? 'KeyD' : '${arena ? 'KeyA' : 'KeyD'}';
        if (key) event('keydown',code);
        time = (i+1)*${1000*snapshot.dt} + .1;
        event('keyup',code);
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
  const ref = Object.values(read('references.json')).at(-1);
  assert.deepEqual(ref.keys.slice(0, keys.length), arena ? keys : keys.join(''));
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
    for (const key of ${JSON.stringify(ref.keys.slice(offset))}) {
      const f = game.step(+key).subarray(${arena ? 0 : 2});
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
