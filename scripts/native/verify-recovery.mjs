// Replay a real survey.py --save-miss tape, first strictly and then through
// the interactive player. Both runs must use the same full build.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync, rmSync} from 'node:fs';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const [, , target, file, expected] = process.argv;
assert.ok(['desktop', 'estimate', 'rollback', 'adjust', 'rewind'].includes(expected),
  'Expected URL or HTML, recording.json and desktop|estimate|rollback|adjust|rewind');
const {game, keys, origin, recording} = JSON.parse(readFileSync(file));
assert.ok(keys.length > 0 && keys.length <= 5400 && keys.every(k => k === (k >>> 0)));
const saved = resolve(`${file}.${process.pid}.json`);
const browser = (...args) => execFileSync('agent-browser', ['--session', `resume-${process.pid}`, ...args],
  {encoding:'utf8', timeout:120000});
const evaluate = code => JSON.parse(browser('eval', code));
try {
  const online = /^https?:/.test(target);
  browser('open', online ? target : pathToFileURL(target).href);
  browser('set', 'viewport', '1024', '640', '2');
  if (!online) browser('set', 'offline', 'on');
  browser('wait', '--fn', '!!window.sceneState');
  if (evaluate('sceneState.scene') !== game) browser('press', 'F1');
  assert.equal(evaluate('sceneState.scene'), game);
  // Use one clock tick per input and model captured mouse motion without
  // depending on window focus, device scale or the host's frame rate.
  const strict = evaluate(`(async () => {
    const keys = ${JSON.stringify(keys)}, test = openCut();
    for (const k of keys) { test.step(k); if (test.state.over) break; }
    const codes = ['KeyD','KeyA','KeyW','KeyS','Space',sceneState.scene.startsWith('world-') ? 'ShiftLeft' : 'KeyF','KeyQ'];
    if (sceneState.scene === 'squash') codes.splice(0, 2, 'KeyA', 'KeyD');
    const key = (down, code) => window.dispatchEvent(new KeyboardEvent(down ? 'keydown' : 'keyup', {code}));
    const canvas = document.querySelector('canvas');
    let time = 0, held = 0;
    performance.now = () => time;
    Object.defineProperty(document, 'pointerLockElement', {configurable:true, value:canvas});
    try {
      document.querySelector('#play').click();
      for (const [i, k] of keys.entries()) {
        codes.forEach((code, bit) => { if ((held ^ k) & (1 << bit)) key(k & (1 << bit), code); });
        if (k >>> 8) canvas.dispatchEvent(new PointerEvent('pointermove', {movementX:k<<12>>20, movementY:k>>20}));
        held = k;
        // The recovery handler resets elapsed time. Leave a rounding
        // margin on the first step of each uninterrupted stretch.
        time = (i+1)*test.state.dt*1000 + (i > test.state.tick ? .2 : .1);
        key(false, 'KeyZ');
        if (i === test.state.tick && i+1 < keys.length) {
          // A rollback tape continues beyond the first miss. Let the
          // disposable trial finish before injecting the remaining inputs.
          while (sceneState.repairing) await new Promise(r => setTimeout(r, 0));
          if (!sceneState.recovery?.estimated) throw Error('Expected an estimated continuation');
        }
      }
    } finally { delete document.pointerLockElement; delete performance.now; }
    document.querySelector('#pause').click();
    return [test.state.tick, test.state.over];
  })()`);
  if (expected === 'rollback') assert.ok(strict[0] < keys.length-1);
  else assert.equal(strict[0], keys.length-1);
  assert.match(strict[1], /uncaptured path/);
  browser('wait', '--fn', '!sceneState.repairing', '--timeout', '45000');
  const after = evaluate('sceneState');
  assert.equal(after.running, false);
  assert.ok(after.recovery);
  if (expected === 'rewind') assert.ok(after.recovery.paused && after.tick < keys.length);
  else assert.equal(after.tick, keys.length);
  assert.equal(!!after.recovery.estimated, expected === 'estimate');
  if (expected === 'rollback') assert.match(after.recovery.message, /Rolled back/);
  if (expected === 'adjust') assert.match(after.recovery.message, /released|Adjusted/);
  const saveInputs = expected === 'desktop' || (expected === 'estimate' && !origin);
  browser('download', saveInputs ? '#save' : '#miss', saved);
  const tape = JSON.parse(readFileSync(saved));
  assert.deepEqual(tape.keys, keys);
  assert.equal(!!tape.observations, expected === 'desktop');
  if (origin) assert.deepEqual(tape, {game, origin, recording, keys});
  if (expected === 'estimate') {
    browser('click', '#prev');
    assert.equal(evaluate('document.querySelector("#save span").textContent'), 'Save moment');
    browser('click', '#next');
    assert.equal(evaluate('document.querySelector("#save span").textContent'), 'Save inputs');
  }
  if (expected === 'rollback' && !origin) {
    // The failed tape above must stay intact, but the playable timeline
    // must be reproducible from the opening without a single estimate.
    rmSync(saved);
    browser('click', '#trim');
    browser('click', '#save');
    browser('download', '#recipe', saved);
    const corrected = JSON.parse(readFileSync(saved)).keys;
    assert.notDeepEqual(corrected, keys);
    const replay = evaluate(`(() => {
      const test = openCut();
      for (const key of ${JSON.stringify(corrected)}) {
        test.step(key);
        if (test.state.over) break;
      }
      const player = Object.values(test.state.entities).find(e => e.controlled);
      return [test.state.tick, test.wakes.value, player?.position];
    })()`);
    assert.deepEqual(replay, [after.tick, after.wakes, after.position]);
  }
  console.log(`${game}: ${strict[0]} → ${after.tick}, ${after.recovery.message}, original inputs preserved`);
} finally {
  browser('close');
  rmSync(saved, {force:true});
}
