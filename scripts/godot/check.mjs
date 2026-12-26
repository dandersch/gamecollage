import {readFileSync} from 'node:fs';
import {lost, start} from './step.mjs';
import {probe} from '../native/survey.mjs';
import {verify} from '../native/verify.mjs';

const [, , file, mode] = process.argv;
const module = new WebAssembly.Module(readFileSync(file));
if (mode === 'probe') {
  const finished = frame => lost(frame) || (frame[0] === 1234568 && [15,18,21,24].every(i => frame[i] < 0));
  probe(module, start, finished, ...process.argv.slice(4));
} else {
  await verify(module, new URL('./step.mjs', import.meta.url), mode);
}
