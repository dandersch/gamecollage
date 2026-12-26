// Drive the actual offline inspector. Only the Node process sees the
// desktop readbacks; both GL implementations return bottom-up RGBA.
import { execFileSync } from 'node:child_process';
import { readFileSync, readdirSync } from 'node:fs';
import { basename, join } from 'node:path';
import { pathToFileURL } from 'node:url';

const [html, ...folders] = process.argv.slice(2);
if (!folders.length) throw Error('usage: node verify-gpu.mjs VIEWER.html CAPTURE [CAPTURE ...]');
const browser = (...args) => execFileSync('agent-browser', ['--session', `gpu-${process.pid}`, ...args], {
  encoding: 'utf8', maxBuffer: 32 << 20, timeout: 60000,
}).trim();
const evaluate = js => JSON.parse(browser('eval', js));
function pixels() {
  const error = document.querySelector('output').textContent;
  if (error) throw Error(error);
  const canvas = document.querySelector('canvas'), gl = canvas.getContext('webgl2');
  const { width, height } = canvas;
  const bytes = new Uint8Array(width * height * 4);
  gl.readPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, bytes);
  if (gl.getError() || gl.isContextLost()) throw Error('Readback failed');
  return bytes.toBase64();
}
try {
  browser('open', pathToFileURL(html).href);
  browser('set', 'viewport', '1024', '820', '2');
  for (const [i, folder] of folders.entries()) {
    const name = basename(folder);
    browser('click', `nav button:nth-child(${i + 1})`);
    browser('wait', '--fn', `!document.querySelector('output').textContent.startsWith('Loading')`);
    const status = evaluate(`document.querySelector('output').textContent`);
    if (status) throw Error(status);
    const frames = evaluate(`Array.from(document.querySelectorAll('#frames button'), el => el.textContent)`);
    const files = readdirSync(folder).filter(f => f.endsWith('.rgba'));
    if (!frames.length || frames.length !== files.length || new Set(frames).size !== frames.length ||
        evaluate(`document.querySelector('nav [aria-pressed=true]').textContent`) !== name) {
      throw Error(`Unexpected capture or frame count for ${name}`);
    }
    for (const [j, number] of frames.entries()) {
      browser('click', `#frames button:nth-child(${j + 1})`);
      const reference = readFileSync(join(folder, `${number}.rgba`));
      const actual = Buffer.from(evaluate(`(${pixels})()`), 'base64');
      if (actual.length !== reference.length || !actual.length) throw Error('Wrong readback size');
      // Reading intermediate targets must not contaminate later passes.
      const passes = evaluate(`document.querySelectorAll('#passes button').length`);
      for (let k = 1; k <= passes; k++) {
        browser('click', `#passes button:nth-child(${k})`);
        const error = evaluate(`document.querySelector('output').textContent`);
        if (error) throw Error(error);
      }
      const repeated = Buffer.from(evaluate(`(${pixels})()`), 'base64');
      if (!actual.equals(repeated)) throw Error(`Non-repeatable frame ${name} ${number}`);
      let error = 0;
      for (let k = 0; k < actual.length; k++) {
        if (k % 4 !== 3) error += Math.abs(actual[k] - reference[k]);
      }
      const mean = error / (actual.length / 4 * 3);
      console.log(`${name} ${number}: mean absolute RGB error ${mean.toFixed(4)} / 255`);
      if (mean > 1) process.exitCode = 1;
    }
  }
} finally {
  browser('close');
}
