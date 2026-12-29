import {Vector3, WebGLRenderer} from 'three';
import {prepareGames} from '../unity/native-play.mjs';
import {view} from '../unity/view.mjs';
import {effect, keyCode, saveMiss} from '../unity/play.mjs';
import {worldView} from '../godot/world.mjs';
import {playBuffer} from '../native/openal.mjs';
import {aboveTarget, referee, replay} from './rules.mjs';

const $ = selector => document.querySelector(selector);
const masks = {KeyD:1, KeyA:2, KeyW:4, KeyS:8, ArrowRight:1, ArrowLeft:2, ArrowUp:4, ArrowDown:8,
  Space:16, KeyF:32, KeyQ:64};
const pad = n => String(n).padStart(2, '0');
const delta = n => Math.max(-2048, Math.min(2047, Math.round(n))) & 4095;

export async function play({challenge, cuts}, load) {
  document.title = challenge.title + ' · Game collage';
  $('#brand span').textContent = challenge.title;
  for (let i = 0; i < 96; i++) {
    const star = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    star.setAttribute('href', '#star');
    star.setAttribute('transform', `translate(${i*149%1440} ${i*i*17%277}) scale(${.15+i%7*.075})`);
    star.setAttribute('opacity', .28 + i%5*.13);
    $('#stars').append(star);
  }
  const canvas = $('canvas'), keys = [...document.querySelectorAll('[data-bit]')];
  const renderer = new WebGLRenderer({canvas, alpha:true, antialias:true});
  const open = await prepareGames(cuts, load, {strict:true});
  const voices = new Set(), held = new Map();
  let audio, steps, muted = false, slot, drag, dx = 0, dy = 0, then, elapsed;
  function unlock() {
    if (!muted && window.AudioContext) {
      audio ??= new AudioContext();
      if (audio.state === 'suspended') audio.resume();
    }
  }
  function silence() {
    steps?.stop(); steps = null;
    for (const voice of voices) voice.stop();
    voices.clear();
  }
  function sound(index, pitch, gain) {
    if (!audio || muted || !['playing','watch'].includes(slot.mode)) return;
    const {clips, cut:{stage}} = slot;
    if (!stage.sounds) clips[index] ??= effect(audio, index, stage.durations[index], false);
    if (!clips[index]) return;
    const {node} = playBuffer(audio, clips[index], {pitch, gain});
    voices.add(node);
    node.onended = () => voices.delete(node);
  }
  const slots = [];
  for (const [i, cut] of cuts.entries()) {
    const round = challenge.rounds[i], fps = cut.game === 'blaster';
    const game = open(cut, sound);
    const draw = fps ? await worldView(renderer, cut.stage) : view(renderer, cut.snapshot);
    const clips = [];
    if (fps && window.OfflineAudioContext) {
      const decoder = new OfflineAudioContext(2, 1, 48000);
      await Promise.all(cut.stage.sounds.map(async (s, i) => {
        clips[i] = await decoder.decodeAudioData(Uint8Array.fromBase64(s).buffer).catch(() => null);
      }));
    }
    const tab = document.createElement('button');
    tab.append(document.createElement('b'), round.name);
    tab.title = `Switch to ${round.name} (F1)`;
    tab.onclick = () => switchTo(slots[i]);
    $('#rounds').append(tab);
    // Show at most two seconds of the approach, even for late decisions.
    const intro = Math.max(0, round.at - Math.round(2/game.state.dt));
    for (let tick = 0; tick < intro; tick++) game.step(cut.demo[tick]);
    slots.push({cut, round, fps, game, draw, clips, tab, intro, tape:replay(cut, round), judge:referee(cut, round),
      mode:'watch', attempts:0, cleared:false});
  }
  function buttons() {
    let bits = 0;
    for (const mask of held.values()) bits |= mask;
    return bits;
  }
  function highlight(bits) {
    for (const key of keys) key.classList.toggle('down', !!(key.dataset.bit & bits));
  }
  const marker = $('#marker'), target = new Vector3();
  function paint() {
    const {cut, game, mode, round, attempts, draw} = slot;
    const {tick, dt, entities} = game.state;
    const walk = slot.clips[cut.stage.walk];
    if (audio && !muted && walk && !game.state.pose[8] && (mode === 'playing' || mode === 'watch')) {
      steps ??= playBuffer(audio, walk, {pitch:1, gain:.25, loop:true}).node;
    } else if (steps) { steps.stop(); steps = null; }
    const left = cut.ticks - Math.max(round.at, tick);
    $('#time span').textContent = (left*dt).toFixed(2);
    $('#meter i').style.transform = `scaleX(${left / (cut.ticks - round.at)})`;
    if (!$('#scrub').hidden) {
      $('#seek').value = tick;
      $('#back').disabled = tick === round.at;
      $('#ahead').disabled = tick === slot.limit;
      $('output').textContent = `Frame ${tick}`;
    }
    if (mode === 'watch') highlight(slot.tape[tick-1] ?? 0);
    window.sceneState = {scene:cut.game, tick, mode, attempts, position:entities[0].position,
      completed:slots.filter(s => s.cleared).length, running:mode === 'playing'};
    const w = canvas.clientWidth, h = canvas.clientHeight, scale = Math.min(devicePixelRatio, 1.6);
    if (canvas.width !== Math.floor(w*scale) || canvas.height !== Math.floor(h*scale))
      renderer.setSize(w*scale, h*scale, false);
    const camera = draw(game.state, w/h);
    const {goal} = round;
    marker.hidden = goal.type !== 'land' || !['ready', 'playing'].includes(mode);
    if (!marker.hidden) {
      const near = aboveTarget(entities[0].position, goal);
      target.fromArray(goal.center).project(camera);
      marker.classList.toggle('near', near);
      marker.textContent = near ? (buttons() & 15 ? 'Let go' : 'Hold position') : 'Land here';
      marker.hidden = !near && (target.z > 1 || Math.abs(target.x) > .85 || Math.abs(target.y) > .55);
      marker.style.left = near ? '50%' : `${50 * (1 + target.x)}%`;
      marker.style.top = near ? '38%' : `${50 * (1 - target.y)}%`;
    }
  }
  function show() {
    const {round, mode, fps, attempts} = slot;
    const {name, objective, hint, retry, at} = round;
    const other = slots.find(s => s !== slot);
    const won = slots.every(s => s.cleared);
    const phases = {
      watch:['Failed run', objective, 'Watch what went wrong. Then it’s your turn.', 'Skip replay'],
      fall:['Failed run', round.lost, 'Rewinding to the decision…', 'Skip replay'],
      rewind:['Rewinding', objective, 'Back to the decision…', 'Skip replay'],
      ready:['Your turn', objective, hint, 'Take control'],
      playing:['Live', objective],
      paused:['Paused', objective, 'Rewind to change your move or resume from this frame.', 'Resume'],
      lost:['Try again', round.lost, retry, 'Retry'],
      missed:['Attempt not counted', 'Move not captured', 'Save the inputs to send back, or try another move. Nothing uploads automatically.', 'Retry'],
      won:['Round clear', round.won, won ? 'Both runs saved.' : `Next up: ${other.round.name}`],
      cleared:['Round clear', objective, 'You saved this run.', won ? 'Results' : 'Continue'],
    };
    const [label, headline, tip, action] = phases[mode];
    $('main').dataset.mode = mode;
    $('main').classList.toggle('fps', fps);
    canvas.setAttribute('aria-label', name + ': ' + objective);
    $('#label').textContent = label;
    $('h2').textContent = headline;
    $('p').hidden = !tip;
    $('p').textContent = tip ?? '';
    $('#stamp').textContent = 'Time left';
    $('#tries').textContent = `Attempt ${pad(attempts + (['lost','won','cleared'].includes(mode) ? 0 : 1))}`;
    $('#tries').hidden = ['watch','fall','rewind'].includes(mode);
    $('#play').hidden = !action;
    $('#play span').textContent = action ?? '';
    $('#pause').disabled = mode !== 'playing';
    $('#watch').hidden = mode !== 'ready';
    $('#miss').hidden = mode !== 'missed';
    $('#scrub').hidden = !['lost','paused','missed'].includes(mode) || slot.limit <= at;
    $('#seek').min = at;
    $('#seek').max = slot.limit ?? at;
    $('#crosshair').hidden = !fps;
    $('#turn').hidden = fps;
    $('#roll').textContent = fps ? 'Move' : 'Roll';
    for (const e of document.querySelectorAll('[data-bit="16"],#jumpLabel,.extra')) e.hidden = !fps;
    for (const [i, s] of slots.entries()) {
      s.tab.setAttribute('aria-pressed', s === slot);
      s.tab.classList.toggle('done', s.cleared);
      s.tab.firstChild.textContent = s.cleared ? '✓' : pad(i+1);
    }
    paint();
  }
  function clearInput() {
    drag = null;
    dx = dy = slot.game.state.pending = 0;
    held.clear();
    highlight(0);
  }
  function setMode(mode) {
    clearInput();
    slot.mode = mode;
    then = performance.now();
    elapsed = 0;
    show();
  }
  function switchTo(next) {
    if (slot === next) return;
    silence();
    if (slot?.mode === 'playing') slot.mode = 'paused';
    if (slot?.mode === 'won') slot.mode = 'cleared';
    slot = next;
    setMode(slot.mode);
  }
  function watch() {
    silence();
    slot.game.seek(slot.intro);
    setMode('watch');
  }
  function ready() {
    silence();
    slot.cleared = false;
    const {game, tape, round:{at}} = slot;
    // A replay can be skipped before the recorded approach has finished.
    // Compute the remaining lead-in silently, keeping its exact inputs.
    slot.mode = 'ready';
    while (game.end < at) {
      if (!game.step(tape[game.state.tick])) return setMode('missed');
    }
    game.seek(at);
    slot.limit = at; // Never let the scrubber enter the example's future.
    setMode('ready');
  }
  function start() {
    if (['won','cleared'].includes(slot.mode)) return;
    if (!['ready','paused'].includes(slot.mode)) ready();
    unlock();
    slot.game.materialize();
    delete slot.game.state.missed;
    setMode('playing');
  }
  function pause() {
    silence();
    if (slot.mode === 'playing') setMode('paused');
  }
  function seek(tick) {
    const {game} = slot;
    if (game.state.tick === tick) return;
    game.seek(tick);
    setMode(game.state.over ? 'lost' : 'paused');
  }
  function results() {
    const scores = $('#scores');
    scores.replaceChildren();
    for (const s of slots) {
      const line = document.createElement('div'), name = document.createElement('strong');
      const count = document.createElement('span'), replay = document.createElement('button');
      line.className = 'result';
      name.textContent = s.round.name;
      count.textContent = `${s.attempts} attempt${s.attempts === 1 ? '' : 's'}`;
      replay.textContent = 'Replay';
      replay.setAttribute('aria-label', `Replay ${s.round.name}`);
      replay.onclick = () => {
        $('#results').close();
        slot = s;
        ready();
      };
      line.append(name, count, replay);
      scores.append(line);
    }
    $('#medal').textContent = challenge.title + ' · 2 / 2';
    $('#results').showModal();
    $('#again').focus();
  }
  function nextRound() {
    setMode('cleared');
    const next = slots.find(s => !s.cleared);
    if (next) switchTo(next); else results();
  }
  function advance() {
    const {game, mode, round, tape, judge} = slot;
    const now = performance.now(), {state} = game;
    elapsed += Math.min(.2, (now-then)/1000);
    then = now;
    if (mode === 'won') {
      if (elapsed >= 1) nextRound();
    } else if (mode === 'fall') {
      if (elapsed >= .55) setMode('rewind');
    } else if (mode === 'rewind') {
      if (elapsed >= .8 || matchMedia('(prefers-reduced-motion: reduce)').matches) return ready();
      game.seek(round.at + Math.round((game.end-round.at)*(1-elapsed/.8)**2));
    } else if (mode === 'watch' || mode === 'playing') {
      if (elapsed < state.dt) return;
      while (elapsed >= state.dt) {
        const mask = mode === 'watch' ? tape[state.tick] : (buttons() | delta(dx) << 8 | delta(dy) << 20) >>> 0;
        dx = dy = 0;
        const frame = game.step(mask);
        elapsed -= state.dt;
        if (mode === 'watch') {
          if (state.over || !frame || state.tick === tape.length) return setMode('fall');
        } else {
          slot.limit = state.tick;
          const result = judge(state, frame);
          if (result) {
            if (result !== 'missed') slot.attempts++;
            if (result === 'won') slot.cleared = true;
            return setMode(result);
          }
        }
      }
    } else return;
    paint();
  }
  function frame() {
    if (!document.hidden && !$('#results').open) advance();
    requestAnimationFrame(frame);
  }
  function input(id, bit) {
    if (slot.mode === 'playing') {
      advance();
      if (slot.mode !== 'playing') return;
    }
    if (bit) {
      if (slot.mode !== 'playing') start();
      if (slot.mode !== 'playing') return;
      held.set(id, bit);
      slot.game.state.pending |= bit;
    } else held.delete(id);
    highlight(buttons());
  }
  $('#play').onclick = () => {
    if (slot.mode === 'cleared') nextRound();
    else if (['ready','paused'].includes(slot.mode)) start();
    else ready();
  };
  $('#watch').onclick = () => { unlock(); watch(); };
  $('#retry').onclick = ready;
  $('#pause').onclick = pause;
  $('#sound').onclick = () => {
    muted = !muted;
    if (muted) silence(); else unlock();
    $('#sound').setAttribute('aria-pressed', !muted);
    $('#sound').title = `Turn sound ${muted ? 'on' : 'off'} (M)`;
    $('#waves').setAttribute('d', muted ? 'M16 9l6 6m0-6-6 6' : 'M16 8q4 4 0 8M19 5q7 7 0 14');
  };
  $('#again').onclick = () => {
    $('#results').close();
    for (const s of slots) {
      s.attempts = 0;
      s.cleared = false;
      s.mode = 'watch';
      s.game.seek(s.intro);
    }
    slot = slots[0];
    watch();
  };
  $('#back').onclick = () => seek(slot.game.state.tick - 1);
  $('#ahead').onclick = () => seek(slot.game.state.tick + 1);
  $('#seek').oninput = e => seek(e.target.valueAsNumber);
  $('#seek').onpointerup = e => e.target.blur();
  $('#miss').onclick = () => saveMiss(slot.cut, slot.game.state);
  for (const key of keys) {
    key.onpointerdown = e => {
      if (e.button) return;
      key.setPointerCapture(e.pointerId);
      input(e.pointerId, +key.dataset.bit);
    };
    key.onlostpointercapture = e => input(e.pointerId, 0);
  }
  canvas.onpointerdown = e => {
    if (!slot.fps || e.button || drag) return;
    canvas.setPointerCapture(e.pointerId);
    drag = {id:e.pointerId, x:e.clientX, y:e.clientY};
  };
  canvas.onpointermove = e => {
    if (drag?.id !== e.pointerId) return;
    const pointer = drag, x = e.clientX-drag.x, y = e.clientY-drag.y;
    if (!drag.moved && Math.hypot(x,y) < 3) return;
    if (slot.mode !== 'playing') start();
    if (slot.mode !== 'playing') return;
    drag = pointer;
    drag.moved = true;
    const scale = slot.cut.stage.sensitivity * Math.PI / Math.min(canvas.clientWidth, 1000);
    dx += x*scale; dy += y*scale;
    drag.x = e.clientX; drag.y = e.clientY;
  };
  canvas.onpointerup = e => {
    if (drag?.id === e.pointerId && !drag.moved) {
      input(e.pointerId, 32);
      input(e.pointerId, 0);
    }
  };
  canvas.onlostpointercapture = () => { drag = null; };
  window.addEventListener('keydown', e => {
    if (e.metaKey || e.ctrlKey || e.altKey || $('#results').open) return;
    const code = keyCode(e), bit = masks[code];
    if (e.target === $('#seek') && code.startsWith('Arrow')) return;
    if (code === 'Enter' && e.target.matches?.('button:focus-visible')) return;
    if (e.repeat) {
      if (bit || code === 'F1' || code === 'Enter') e.preventDefault();
      return;
    }
    if (bit && (slot.fps || bit < 16)) input(code, bit);
    else if (code === 'F1') switchTo(slots.find(s => s !== slot));
    else if (code === 'KeyR') ready();
    else if (code === 'KeyM') $('#sound').click();
    else if (code === 'KeyP' || code === 'Space') {
      if (slot.mode === 'paused') start(); else pause();
    } else if (code === 'Enter' && !$('#play').hidden) $('#play').click();
    else if (code === 'Comma' && !$('#scrub').hidden) $('#back').click();
    else if (code === 'Period' && !$('#scrub').hidden) $('#ahead').click();
    else return;
    e.preventDefault();
  });
  window.addEventListener('keyup', e => {
    const code = keyCode(e);
    if (held.has(code)) input(code, 0);
  });
  window.addEventListener('blur', pause);
  window.addEventListener('resize', paint);
  switchTo(slots[0]);
  // verify-take replays the exported module without touching the live score.
  window.openCut = () => open(slot.cut);
  requestAnimationFrame(frame);
}
