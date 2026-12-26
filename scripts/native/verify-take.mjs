// Compare a downloaded studio build with the independent Save inputs
// files. This needs neither the installations nor a running authoring server.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';

const [, , html, ...files] = process.argv;
if (!files.length || files.length > 2) throw Error('Expected a studio HTML and one or two input recordings in order');
const browser = (...args) => execFileSync('agent-browser', ['--session', `takes-${process.pid}`, ...args],
  {encoding:'utf8', timeout:120000});
const evaluate = js => JSON.parse(browser('eval', js));

try {
  browser('open', 'about:blank');
  browser('set', 'viewport', '1024', '640', '2');
  browser('set', 'offline', 'on');
  browser('open', pathToFileURL(html).href);
  browser('wait', '--fn', '!!window.sceneState');
  assert.equal(evaluate('document.querySelectorAll("script[id^=wasm-]").length'), files.length);
  for (const file of files) {
    const {game, keys, from, to, observations} = JSON.parse(readFileSync(file));
    assert.ok(observations, 'Save inputs in the desktop recorder first');
    const actual = evaluate(`(async () => {
      const cuts = [JSON.parse(document.querySelector('#data').textContent)].flat();
      const cut = cuts.find(c => c.game === sceneState.scene);
      const guest = openCut(), frames = [];
      for (const input of cut.demo) {
        const frame = guest.step(input);
        if (!frame) throw Error(guest.state.over);
        frames.push(frame.slice());
        if (guest.state.over) break;
      }
      const digest = await crypto.subtle.digest('SHA-256', await new Blob(frames).arrayBuffer());
      return {game:cut.game, from:cut.stage.origin, keys:cut.demo, ticks:cut.ticks,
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
    if (files.length > 1) browser('press', 'F1');
  }
} finally {
  browser('close');
}
