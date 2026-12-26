// Share compiled code, never a live guest. Distribute the longest routes
// first so one long control doesn't serialize a live checkpoint repair.
import {readFileSync} from 'node:fs';
import {availableParallelism} from 'node:os';
import {Worker, workerData, parentPort} from 'node:worker_threads';

if (workerData) {
  const {module, engine, references} = workerData;
  const {compare} = await import(engine);
  parentPort.postMessage(compare(module, references));
}

export async function verify(module, engine, file) {
  const entries = Object.entries(JSON.parse(readFileSync(file)));
  if (!entries.length) throw Error('No x86 references');
  const count = Math.min(6, availableParallelism(), entries.length);
  const batches = Array.from({length:count}, () => ({length:0, references:{}}));
  for (const [name, ref] of entries.sort((a,b) => b[1].keys.length - a[1].keys.length)) {
    const batch = batches.reduce((a,b) => a.length <= b.length ? a : b);
    batch.references[name] = ref;
    batch.length += ref.keys.length;
  }
  const checks = batches.map(({references}) => new Promise((resolve, reject) => {
    const worker = new Worker(new URL(import.meta.url), {workerData:{module, engine:engine.href, references}});
    worker.once('message', resolve);
    worker.once('error', reject);
  }));
  let steps = 0, wakes = 0;
  for (const result of await Promise.all(checks)) {
    steps += result.steps;
    wakes += result.wakes;
  }
  if (!steps || !wakes) throw Error('No x86 steps or worker handoffs');
  console.log(`${steps} matching frames, ${wakes} worker handoffs`);
}
