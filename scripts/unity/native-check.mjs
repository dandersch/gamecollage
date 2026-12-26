import {readFileSync} from 'node:fs';
import {availableParallelism} from 'node:os';
import {dirname, join} from 'node:path';
import {Worker, workerData, parentPort} from 'node:worker_threads';
import {compare, fallen, start} from './native-step.mjs';

const [, , file, mode, seedArg, hold, ticks] = process.argv;
const module = workerData?.module ?? new WebAssembly.Module(readFileSync(file));
if (workerData) {
  parentPort.postMessage(compare(module, workerData.references));
} else if (mode === 'train' || mode === 'throws') {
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
  const entries = Object.entries(JSON.parse(readFileSync(mode)));
  if (!entries.length) throw Error('No x86 references');
  // Each route starts with independent guest memory. Share the compiled
  // module across workers so a live repair needn't replay every throw in series.
  const count = Math.min(6, availableParallelism(), Math.ceil(entries.length / 3));
  const checks = Array.from({length:count}, (_, i) => new Promise((resolve, reject) => {
    const references = Object.fromEntries(entries.filter((_, j) => j % count === i));
    const worker = new Worker(new URL(import.meta.url), {workerData:{module, references}});
    worker.once('message', resolve);
    worker.once('error', reject);
  }));
  const playable = (await Promise.all(checks)).reduce((sum, n) => sum + n, 0);
  console.log(`${playable} frames matched x86 bodies, camera and callbacks bit for bit`);
}
