import {readFileSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {ended, start} from './native-step.mjs';
import {probe} from '../native/survey.mjs';
import {verify} from '../native/verify.mjs';

const [, , file, mode, seedArg, hold, ticks] = process.argv;
const module = new WebAssembly.Module(readFileSync(file));
if (mode === 'probe') {
  // Training runs before cut.json exists. The caller already knows the
  // observation width and end condition at the new checkpoint.
  const cut = seedArg ? null : JSON.parse(readFileSync(join(dirname(file), 'cut.json')));
  const game = seedArg ?? cut.game, words = cut ? cut.stage.frame.length : Number(hold);
  probe(module, (m, prepare, offset) => start(m, words, prepare, offset),
    frame => ended(game, frame), ...process.argv.slice(6));
} else if (['native', 'bowling', 'rocket'].includes(mode) || /^unity-[0-9a-f]{64}$/.test(mode)) {
  const {frame} = JSON.parse(readFileSync(join(dirname(file), 'stage.json')));
  let seed = Number(seedArg);
  const rand = n => ((seed = (Math.imul(1664525, seed) + 1013904223) >>> 0) >>> 8) % n;
  const routes = seedArg ? Array.from({length:500}, () => {
    let route = '';
    while (route.length < ticks) route += '01245689:'[rand(9)].repeat(rand(hold) + 1);
    return route.slice(0, Number(ticks));
  }) : JSON.parse(readFileSync(0));
  const missing = [];
  for (const route of routes) {
    const advance = start(module, frame.length);
    try {
      for (const key of route) {
        const frame = advance(key.charCodeAt(0) - 48);
        if (!frame.every(Number.isFinite)) throw Error('Invalid pose');
        if (ended(mode, frame)) break;
      }
    } catch (e) {
      if (!(e instanceof RangeError)) throw e;
      missing.push([e.message, route]);
    }
  }
  console.log(JSON.stringify(missing));
} else {
  await verify(module, new URL('./native-step.mjs', import.meta.url), mode);
}
