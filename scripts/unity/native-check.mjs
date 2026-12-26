import {readFileSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {compare, fallen, start} from './native-step.mjs';

const [, , file, mode, seedArg, hold, ticks] = process.argv;
const module = new WebAssembly.Module(readFileSync(file));
if (mode === 'train' || mode === 'throws') {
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
        if (mode === 'train' && fallen(frame)) break;
      }
    } catch (e) {
      if (!(e instanceof RangeError)) throw e;
      missing.push([e.message, route]);
    }
  }
  console.log(JSON.stringify(missing));
} else {
  const references = JSON.parse(readFileSync(mode));
  const playable = compare(module, references);
  console.log(`${playable} frames matched x86 bodies, camera and callbacks bit for bit`);
}
