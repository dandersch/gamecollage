import {finished, stride} from '../godot/step.mjs';
import {ended} from '../unity/native-step.mjs';

export async function digest(frames) {
  const bytes = await new Blob(frames).arrayBuffer();
  return new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)).toHex();
}

// Both the recorder and a connected player receive observations, not
// pixels or machine state. Validate a whole batch before displaying it.
export async function desktopFrames({token, session, track, stage, game}, offset, keys, prefix) {
  const response = await fetch(prefix ? '/resume' : '/step', {
    method:'POST', mode:'same-origin', headers:{'X-Recorder':token},
    body:new Uint32Array([session, track, offset, ...keys]), signal:AbortSignal.timeout(30000),
  });
  if (!response.ok) throw Error(`Desktop returned ${response.status}`);
  const bytes = await response.arrayBuffer();
  if (prefix && new Uint8Array(bytes, 0, 32).toHex() !== await digest(prefix))
    throw Error('Desktop replay differed from this run');
  const words = new Float32Array(bytes, prefix ? 32 : 0), frames = [];
  let cursor = 0;
  for (let i = prefix ? offset : 0; i < keys.length; ++i) {
    const n = !stage.actions ? stage.frame.length :
      words[cursor] === 1234567 ? 6 + stride*words[cursor+3] : words[cursor+2];
    if (!Number.isInteger(n) || n < 6 || n > 1023 || cursor+n > words.length) throw Error('Incomplete frame');
    const frame = words.subarray(cursor, cursor+n);
    frames.push(frame);
    cursor += n;
    if (stage.actions ? finished(frame) : ended(game, frame)) break;
  }
  if (cursor !== words.length) throw Error('Unexpected desktop frames');
  return frames;
}
