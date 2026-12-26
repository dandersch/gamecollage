import {readFileSync} from 'node:fs';
import {compare, lost, start} from './step.mjs';
import {probe} from '../native/survey.mjs';

const [, , file, mode] = process.argv;
const module = new WebAssembly.Module(readFileSync(file));
if (mode === 'probe') {
  probe(module, start, lost, ...process.argv.slice(4));
} else {
  const {steps, wakes} = compare(module, JSON.parse(readFileSync(mode)));
  if (!steps) throw Error('No references');
  console.log(`${steps} matching frames, ${wakes} worker handoffs`);
}
