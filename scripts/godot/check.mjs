import {readFileSync} from 'node:fs';
import {finished, start} from './step.mjs';
import {probe} from '../native/survey.mjs';
import {verify} from '../native/verify.mjs';

const [, , file, mode] = process.argv;
const module = new WebAssembly.Module(readFileSync(file));
if (mode === 'probe') {
  probe(module, start, finished, ...process.argv.slice(4));
} else {
  await verify(module, new URL('./step.mjs', import.meta.url), mode);
}
