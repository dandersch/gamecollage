import PhysX from 'physx-js-webidl';
import {createPhysics} from './physics.mjs';
import {restore} from './runtime.mjs';
import {view} from './view.mjs';

export async function play(cut, wasmBinary, save) {
  const $ = selector => document.querySelector(selector);
  const keys = [...document.querySelectorAll('[data-bit]')];
  const masks = {KeyD:1, KeyA:2, KeyW:4, KeyS:8, ArrowRight:1, ArrowLeft:2, ArrowUp:4, ArrowDown:8};
  const held = new Map();
  const starts = [cut.snapshot, cut.extra];
  if (cut.saved) {
    starts.push(cut.saved);
    const button = document.createElement('button');
    button.textContent = 'Saved'; $('#cuts').append(button);
  }
  const buttons = [...$('#cuts').children];
  for (let i = 0; i < 75; i++) {
    const star = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    star.setAttribute('href','#star');
    star.setAttribute('transform',`translate(${i*149%1440} ${i*i*17%205}) scale(${.17+i%7*.08})`);
    star.setAttribute('opacity', .25 + i%5*.13);
    $('#stars').append(star);
  }
  const physics = createPhysics(await PhysX({wasmBinary, locateFile: name => name}));
  const draw = view($('canvas'), cut.snapshot);
  let game, running = false, start, then, elapsed, audio;
  function sound(index) {
    if (!audio || !running) return;
    const tone = audio.createOscillator(), gain = audio.createGain(), t = audio.currentTime;
    const pitch = [0, 0, 155, 270, 570, 680, 410, 245][index];
    tone.frequency.setValueAtTime(pitch, t);
    tone.frequency.exponentialRampToValueAtTime(index >= 4 && index <= 6 ? pitch*2 : 48, t+.19);
    gain.gain.setValueAtTime(.12,t);
    gain.gain.exponentialRampToValueAtTime(.001,t+.32);
    tone.connect(gain).connect(audio.destination); tone.start(); tone.stop(t+.33);
  }
  function refresh() {
    const state = game.state;
    const objects = Object.values(state.entities);
    const player = objects.find(e => e.scripts.PlayerController);
    const fields = player.scripts.PlayerController;
    const wave = state.entities[fields.spawnManager].scripts.SpawnManager.WaveNumber;
    $('#number').textContent = String(wave).padStart(2,'0');
    $('output').textContent = [fields.hasPowerUp && `Power · ${Math.ceil(fields.powerupTime)}s`,
      fields.hasPotion && `Giant · ${Math.ceil(fields.potionTime)}s`].filter(Boolean).join('   ');
    $('section').hidden = running;
    $('#pause').disabled = !running;
    $('#save').disabled = !!state.over;
    const atCut = state.tick === start.tick;
    if (!running) {
      $('#play').textContent = state.over ? 'Try again' : atCut ? 'Play' : 'Resume';
      $('p').textContent = state.over ? `You fell on wave ${wave}` : !atCut ? 'Paused' :
        start === cut.extra ? 'Grab the gold diamond to launch your rival.' :
        start === cut.saved ? 'Continue from your saved moment.' : 'Knock the red balls off the platform. Stay on it.';
    }
    window.sceneState = {scene: 'dont-fall', tick: state.tick, atCut, position: player.position, wave, running, over: !!state.over};
    draw(state);
  }
  function mask() {
    let bits = 0;
    for (const bit of held.values()) bits |= bit;
    for (const key of keys) key.classList.toggle('down', !!(key.dataset.bit & bits));
    return bits;
  }
  function pause() {
    running = false;
    held.clear(); mask(); refresh();
  }
  function select(snapshot) {
    game?.dispose();
    start = snapshot;
    game = restore({...cut, snapshot}, physics, sound);
    buttons.forEach((button, i) => button.setAttribute('aria-pressed', starts[i] === start));
    pause();
  }
  function resume() {
    if (running) return;
    if (game.state.over) select(start);
    if (window.AudioContext) {
      audio ??= new AudioContext();
      audio.resume();
    }
    running = true; then = performance.now(); elapsed = 0;
    refresh();
  }
  function frame(now) {
    if (running) {
      elapsed += Math.max(0, Math.min(.2, (now - then)/1000)); then = now;
      const bits = mask();
      while (elapsed >= game.state.dt && !game.state.over) {
        game.step(bits); elapsed -= game.state.dt;
      }
      if (game.state.over) pause(); else refresh();
    }
    requestAnimationFrame(frame);
  }
  buttons.forEach((button, i) => button.onclick = () => select(starts[i]));
  $('#play').disabled = false;
  $('#play').onclick = resume;
  $('#pause').onclick = pause;
  $('#retry').onclick = () => select(start);
  $('#save').onclick = () => {
    pause();
    save({...cut, saved:game.state});
  };
  for (const button of keys) {
    button.onpointerdown = event => {
      button.setPointerCapture(event.pointerId);
      resume(); held.set(event.pointerId, +button.dataset.bit); mask();
    };
    button.onlostpointercapture = event => { held.delete(event.pointerId); mask(); };
  }
  function keyCode({code, key}) {
    if (code) return code;
    if (key === ' ') return 'Space';
    return key.length === 1 ? 'Key' + key.toUpperCase() : key;
  }
  window.addEventListener('keydown', event => {
    if (event.metaKey || event.ctrlKey || event.altKey || event.repeat) return;
    const code = keyCode(event), bit = masks[code];
    if (bit) { resume(); held.set(code, bit); mask(); }
    else if (code === 'Space') running ? pause() : resume();
    else if (code === 'KeyR') select(start);
    else if (code === 'KeyM') $('#save').click();
    else return;
    event.preventDefault();
  });
  window.addEventListener('keyup', event => { held.delete(keyCode(event)); mask(); });
  window.addEventListener('blur', pause);
  window.addEventListener('resize', refresh);
  select(starts.at(cut.saved ? -1 : 0));
  requestAnimationFrame(frame);
  // Same solver and module as play, in a separate scene for reference checks.
  window.openCut = (snapshot = start) => restore({...cut, snapshot}, physics);
}
