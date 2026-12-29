// Compare a studio or challenge build with the independent Save inputs
// files. This needs neither the installations nor a running authoring server.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';

const [, , html, ...files] = process.argv;
const takes = [], moves = [];
for (const file of files) {
  const input = JSON.parse(readFileSync(file));
  if (input.recording) moves.push(input);
  else takes.push(input);
}
if (!takes.length || takes.length > 2) throw Error('Expected an HTML, one or two recordings in order and optional missed moves');
const browser = (...args) => execFileSync('agent-browser', ['--session', `takes-${process.pid}`, ...args],
  {encoding:'utf8', timeout:120000});
const evaluate = js => JSON.parse(browser('eval', js));

try {
  browser('open', 'about:blank');
  browser('set', 'viewport', '1024', '640', '2');
  browser('set', 'offline', 'on');
  browser('open', pathToFileURL(html).href);
  browser('wait', '--fn', '!!window.sceneState');
  assert.equal(evaluate('document.querySelectorAll("script[id^=wasm-]").length'), takes.length);
  for (const {game, keys, from, to, observations} of takes) {
    assert.ok(observations, 'Save inputs in the desktop recorder first');
    const actual = evaluate(`(async () => {
      const data = JSON.parse(document.querySelector('#data').textContent);
      const cuts = data.cuts ?? [data].flat();
      const cut = cuts.find(c => c.game === sceneState.scene);
      const guest = openCut(), frames = [];
      for (const input of cut.demo) {
        const frame = guest.step(input);
        if (!frame) throw Error(guest.state.over);
        frames.push(frame.slice());
        if (guest.state.over) break;
      }
      const digest = await crypto.subtle.digest('SHA-256', await new Blob(frames).arrayBuffer());
      return {game:cut.game, from:cut.stage.origin, recording:cut.stage.recording, keys:cut.demo, ticks:cut.ticks,
        played:guest.state.tick, wakes:guest.wakes.value, observations:new Uint8Array(digest).toHex()};
    })()`);
    assert.equal(actual.game, game);
    assert.equal(actual.from, from);
    assert.equal(actual.ticks, to-from);
    assert.deepEqual(actual.keys, keys.slice(from, to));
    assert.equal(actual.played, actual.ticks);
    assert.ok(actual.wakes > 0);
    assert.equal(actual.observations, observations, `${game} desktop observations`);
    console.log(`${game}: ${actual.ticks} matching frames from ${from}, ${actual.wakes} worker handoffs`);
    for (const move of moves.filter(m => m.game === game)) {
      assert.equal(move.origin, from);
      assert.equal(move.recording, actual.recording);
      assert.equal(move.recording, observations);
      assert.ok(move.keys.length && move.keys.length <= actual.ticks && move.keys.every(k => k === (k >>> 0)));
      const {tick, over} = evaluate(`(() => {
        const guest = openCut();
        for (const key of ${JSON.stringify(move.keys)}) {
          if (!guest.step(key) || guest.state.over) break;
        }
        return {tick:guest.state.tick, over:guest.state.over};
      })()`);
      assert.equal(tick, move.keys.length, `${game} stopped at ${tick}: ${over}`);
      console.log(`${game}: strict replay through reported frame ${tick}`);
    }
    if (takes.length > 1) browser('press', 'F1');
  }
  assert.ok(moves.every(move => takes.some(take => take.game === move.game)), 'Move without a matching take');
} finally {
  browser('close');
}
