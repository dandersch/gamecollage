// Start native.py --game bowling --serve PORT --on-demand first. Find a
// real gap in this process, since pin contacts differ across checkpoints.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync, rmSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {start} from './native-step.mjs';

const dir = new URL('../../.cache/unity/bowling-live/', import.meta.url);
const saved = new URL(`verify-${process.pid}.html`, dir);
const read = name => JSON.parse(readFileSync(new URL(name, dir)));
const module = new WebAssembly.Module(readFileSync(new URL('step.wasm', dir)));
const {frame} = read('stage.json');
const ticks = read('references.json').straight.keys.length;
const browser = (...args) => execFileSync('agent-browser', ['--session', `repair-${process.pid}`, ...args],
  {encoding:'utf8', timeout:130000, maxBuffer:4 << 20});
const evaluate = code => JSON.parse(browser('eval', code));

function findMiss() {
  for (let tap = 1; tap < ticks; tap++) {
    const keys = '0'.repeat(tap).padEnd(tap+1, '1').padEnd(ticks, '0');
    const advance = start(module, frame.length);
    let tick = 0;
    try {
      for (const key of keys) { advance(+key); tick++; }
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      if (tick < ticks-1) return {tap, tick, keys};
    }
  }
  throw Error('No uncovered single tap. Use a fresh --on-demand checkpoint.');
}

const {tap, tick, keys} = findMiss();
try {
  browser('open', process.argv[2]);
  browser('set', 'viewport', '1024', '640', '2');
  browser('wait', '--fn', 'window.sceneState?.scene === "bowling"');
  assert.deepEqual(evaluate(`(async () => {
    const token = document.querySelector('meta[name=trainer]').content;
    const send = async (body, id = token) => (await fetch('/repair', {
      method:'POST', headers:{'X-Checkpoint':id}, body,
    })).status;
    return [await send('0','stale'), await send('4'), await send('0'.repeat(${ticks+1}))];
  })()`), [403,400,400]);
  // Drive the actual key handler and pause while the failed tick is in flight.
  const before = evaluate(`(() => {
    const event = (type, code) => window.dispatchEvent(new KeyboardEvent(type, {code}));
    let time = 0;
    performance.now = () => time;
    try {
      event('keydown','Space');
      for (let i = 0; i <= ${tick}; i++) {
        if (i === ${tap}) event('keydown','KeyD');
        time += 20;
        event('keyup','KeyD');
      }
      time++;
      event('keyup','KeyD');
      event('keydown','Space');
      return [sceneState.tick, sceneState.repairing, document.querySelector('#save').disabled];
    } finally { delete performance.now; }
  })()`);
  assert.deepEqual(before, [tick, true, true]);
  browser('wait', '--fn', '!sceneState.repairing', '--timeout', '120000');
  const after = evaluate('sceneState');
  assert.equal(after.tick, tick+1);
  assert.equal(after.running || after.over, false);
  const ref = Object.values(read('references.json')).find(r => r.keys === keys);
  assert.ok(ref);
  browser('download', '#save', fileURLToPath(saved));
  browser('set', 'offline', 'on');
  browser('open', saved.href);
  browser('wait', '--fn', '!!window.sceneState');
  assert.deepEqual(evaluate('sceneState'), {...after, atCut:true});
  assert.equal(evaluate('!!document.querySelector("meta[name=trainer]")'), false);
  const rows = evaluate(`(() => {
    const game = openCut(), rows = [];
    while (!game.state.over) {
      const f = game.step(0);
      rows.push([...new Uint32Array(f.buffer, f.byteOffset+8, f.length-2)]);
    }
    return rows;
  })()`);
  assert.deepEqual(rows, ref.states.slice(after.tick));
  console.log(`Repaired frame ${after.tick}, matched ${rows.length} remaining frames offline`);
} finally {
  browser('close');
  rmSync(saved, {force:true});
}
