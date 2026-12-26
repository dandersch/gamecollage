// Authoring only. A native desktop process supplies observations, not
// pixels. The offline player and the recorder share drawing and controls.
import {mount} from '../unity/play.mjs';
import {lost, observe, stride} from './step.mjs';

export async function play(data) {
  const job = document.querySelector('#job');
  const build = document.querySelector('#export-clip');
  const headers = {'X-Recorder':data.token};
  let timer;
  async function progress() {
    clearTimeout(timer);
    try {
      const response = await fetch('/progress', {mode:'same-origin', headers});
      if (!response.ok) throw Error('Recorder unavailable');
      const {id, start, end, phase, seconds} = await response.json();
      if (!id) return;
      job.hidden = false;
      const prefix = `Frames ${start}–${end}`;
      const download = job.querySelector('button');
      download.hidden = phase !== 'ready';
      build.disabled = phase !== 'ready' && phase !== 'failed';
      const label = job.querySelector('span');
      if (phase === 'ready') {
        label.textContent = prefix + (data.paired ? ' · Both games' : ' · Playable clip');
        download.onclick = async () => {
          const res = await fetch('/result/' + id, {mode:'same-origin', headers});
          if (!res.ok) return progress();
          const link = document.createElement('a');
          link.href = URL.createObjectURL(await res.blob());
          link.download = `collage-${start}-${end}.html`;
          link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 10000);
        };
      } else if (phase === 'failed') {
        label.textContent = `${prefix} failed verification. Try a shorter range.`;
      } else {
        label.textContent = `${prefix} · ${phase} · ${seconds}s`;
        timer = setTimeout(progress, 2500);
      }
    } catch {
      job.hidden = false;
      job.querySelector('span').textContent = 'Reconnecting to the desktop…';
      timer = setTimeout(progress, 5000);
    }
  }
  if (data.compiler) progress();
  await mount(data, null, ({stage, snapshot, ticks, token}, sound) => {
    const session = crypto.getRandomValues(new Uint32Array(1))[0];
    const state = {...snapshot};
    const frames = [new Float32Array(stage.frame)], tape = [];
    let disposed = false;
    function show(tick, audio) {
      state.tick = tick;
      const frame = frames[tick];
      observe(state, frame, stage, audio);
      state.over = lost(frame) || state.score === stage.enemies || tick === ticks ? 'End of take' : null;
    }
    show(0);
    async function record(buttons, hold, count) {
      const at = state.tick;
      const keys = new Uint32Array(Math.min(count, ticks-at)).fill(hold);
      keys[0] = (buttons | state.pending) >>> 0;
      state.pending = 0;
      try {
        const response = await fetch('/step', {method:'POST', mode:'same-origin',
          headers:{'X-Recorder':token}, body:new Uint32Array([session, at, ...keys]),
          signal:AbortSignal.timeout(30000)});
        if (!response.ok) throw Error(`Recorder returned ${response.status}`);
        const words = new Float32Array(await response.arrayBuffer());
        if (disposed) return;
        let cursor = 0;
        for (const key of keys) {
          const n = words[cursor] === 1234567 ? 6 + stride*words[cursor+3] : words[cursor+2];
          if (!Number.isInteger(n) || n < 6 || n > 1023 || cursor+n > words.length) throw Error('Incomplete frame');
          tape.length = state.tick;
          frames.length = state.tick + 1;
          tape.push(key);
          frames.push(words.subarray(cursor, cursor+n));
          cursor += n;
          show(state.tick+1, sound);
          if (state.over) break;
        }
      } catch (error) {
        console.error(error);
        state.over = 'Desktop disconnected. Save your inputs or restart.';
      }
    }
    return {state, record, wakes:{value:0}, get end() { return tape.length; },
      seek(tick) { state.pending = 0; show(tick); },
      recording:to => tape.slice(0, to),
      compile:data.compiler && (async ({from, to}) => {
        build.disabled = true;
        try {
          const response = await fetch('/compile', {method:'POST', mode:'same-origin', headers,
            body:new Uint32Array([session, from, to])});
          if (!response.ok) throw Error('Build rejected');
          await progress();
        } catch {
          job.hidden = false;
          job.querySelector('span').textContent = 'Could not start this build. Check the desktop recorder.';
          build.disabled = false;
        }
      }),
      async digest(from, to) {
        const bytes = await new Blob(frames.slice(from+1, to+1)).arrayBuffer();
        const hash = await crypto.subtle.digest('SHA-256', bytes);
        return new Uint8Array(hash).toHex();
      },
      dispose() { disposed = true; }};
  });
}
