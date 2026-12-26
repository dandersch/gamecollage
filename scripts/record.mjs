// Authoring only. A native desktop process supplies observations, not
// pixels. The offline player and the recorder share drawing and controls.
import {mount} from './unity/play.mjs';
import {initialize} from './unity/native-play.mjs';
import {fallen} from './unity/native-step.mjs';
import {lost, stride} from './godot/step.mjs';

export async function play(data) {
  const job = document.querySelector('#job');
  const build = document.querySelector('#export-clip');
  const headers = {'X-Recorder':data.token};
  const session = crypto.getRandomValues(new Uint32Array(1))[0];
  let timer;
  async function progress() {
    clearTimeout(timer);
    try {
      const response = await fetch('/progress', {mode:'same-origin', headers});
      if (!response.ok) throw Error('Recorder unavailable');
      const {id, ranges, current, phase, seconds} = await response.json();
      job.hidden = !id;
      if (!id) return;
      const prefix = 'Frames ' + data.cuts.map((_, i) => `${ranges[2*i]}–${ranges[2*i+1]}`).join(' + ');
      const download = job.querySelector('button');
      download.hidden = phase !== 'ready';
      build.disabled = phase !== 'ready' && phase !== 'failed';
      const label = job.querySelector('span');
      if (phase === 'ready') {
        label.textContent = prefix + (data.paired || data.cuts.length > 1 ? ' · Both games' : ' · Playable clip');
        download.onclick = async () => {
          const res = await fetch('/result/' + id, {mode:'same-origin', headers});
          if (!res.ok) return progress();
          const link = document.createElement('a');
          link.href = URL.createObjectURL(await res.blob());
          link.download = `collage-${ranges.join('-')}.html`;
          link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 10000);
        };
      } else if (phase === 'failed') {
        label.textContent = `${prefix} failed verification. Try a shorter range.`;
      } else {
        label.textContent = `${data.cuts.length > 1 ? `Game ${current}/2` : prefix} · ${phase} · ${seconds}s`;
        timer = setTimeout(progress, 2500);
      }
    } catch {
      job.hidden = false;
      job.querySelector('span').textContent = 'Reconnecting to the desktop…';
      timer = setTimeout(progress, 5000);
    }
  }
  if (data.compiler) progress();
  const observers = data.cuts.map(initialize);
  await mount(data.cuts, null, ({stage, snapshot, ticks, track, game}, sound) => {
    const state = structuredClone(snapshot);
    const frames = [new Float32Array(stage.frame)], tape = [];
    let disposed = false;
    function show(tick, audio) {
      state.tick = tick;
      const frame = frames[tick];
      observers[track](state, frame, stage, audio);
      const done = stage.actions ? lost(frame) || state.score === stage.enemies : game === 'native' && fallen(frame);
      state.over = done || tick === ticks ? 'End of take' : null;
    }
    show(0);
    async function record(buttons, hold, count) {
      const keys = new Uint32Array(Math.min(count, ticks-state.tick)).fill(hold);
      keys[0] = (buttons | state.pending) >>> 0;
      state.pending = 0;
      try {
        await send(keys, sound);
      } catch (error) {
        console.error(error);
        state.over = 'Desktop disconnected. Save your inputs or restart.';
      }
    }
    async function send(keys, audio) {
      const response = await fetch('/step', {method:'POST', mode:'same-origin', headers,
        body:new Uint32Array([session, track, state.tick, ...keys]),
        signal:AbortSignal.timeout(30000)});
      if (!response.ok) throw Error(`Recorder returned ${response.status}`);
      const words = new Float32Array(await response.arrayBuffer());
      if (disposed) return;
      let cursor = 0;
      for (const key of keys) {
        const n = !stage.actions ? stage.frame.length :
          words[cursor] === 1234567 ? 6 + stride*words[cursor+3] : words[cursor+2];
        if (!Number.isInteger(n) || n < 6 || n > 1023 || cursor+n > words.length) throw Error('Incomplete frame');
        tape.length = state.tick;
        frames.length = state.tick + 1;
        tape.push(key);
        frames.push(words.subarray(cursor, cursor+n));
        cursor += n;
        show(state.tick+1, audio);
        if (state.over) break;
      }
    }
    return {state, record, wakes:{value:0}, get end() { return tape.length; },
      seek(tick) { state.pending = 0; show(tick); },
      recording:to => tape.slice(0, to),
      async load(file) {
        // Only replay bounded button batches. Treat observations as a check,
        // never as state to install in the desktop process.
        if (file.size > 128*1024) throw Error('Choose an input recording under 128 KiB.');
        const input = JSON.parse(await file.text());
        const {from, to, keys, observations} = input;
        if (input.game !== game) throw Error('These inputs belong to a different game.');
        if (!Array.isArray(keys) || !Number.isInteger(from) ||
            from < 0 || from >= to || to !== keys.length || to > ticks ||
            keys.some(k => k !== (k >>> 0))) throw Error('Invalid input recording.');
        for (let i = 0; i < to && !disposed && !state.over; i += 12) await send(keys.slice(i, i+12));
        if (disposed) return;
        if (state.tick !== to || (observations !== undefined && observations !== await this.digest(from, to)))
          throw Error('Desktop replay differed from the recording. Check the game version.');
        this.trim = {from, to};
      },
      compile:data.compiler && (async ranges => {
        build.disabled = true;
        try {
          const response = await fetch('/compile', {method:'POST', mode:'same-origin', headers,
            body:new Uint32Array([session, ...ranges])});
          if (!response.ok) throw Error('Build rejected');
          await progress();
        } catch {
          job.hidden = false;
          job.querySelector('button').hidden = true;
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
