// The downloadable viewer has no server dependency or access to native references.
import { readFileSync, writeFileSync } from 'node:fs';
import { basename, join } from 'node:path';
import { linkProgram } from '../native/gl.mjs';
import { replay } from '../native/replay.mjs';

const [out, ...folders] = process.argv.slice(2);
if (!folders.length) throw Error('usage: node view-gpu.mjs OUTPUT.html CAPTURE [CAPTURE ...]');
const captures = folders.map(folder => [basename(folder), readFileSync(join(folder, 'draws.json.gz'), 'base64')]);
const html = readFileSync(new URL('frames.html', import.meta.url), 'utf8');
writeFileSync(out, html.replace('// @capture', () =>
  `${linkProgram}\n${replay}\nconst captures = ${JSON.stringify(captures).replaceAll('<', '\\u003c')};`));
