import {WebGLRenderer} from 'three';
import {view} from './view.mjs';
import {runner} from './runner.mjs';
import {capturedView} from './graphics.mjs';
import {unityView} from './world.mjs';
import {gpuView} from './gpu.mjs';
import {litView} from './lighting.mjs';
import {bowling} from './bowling.mjs';
import {colliders} from './colliders.mjs';
import {landing} from './rocket.mjs';
import {arena} from '../godot/arena.mjs';
import {worldView} from '../godot/world.mjs';
import {playBuffer} from '../native/openal.mjs';

function title(cut) {
  return cut.stage?.title?.replace(/^Starter Kit /, '') ??
    ({blaster:'Sky Raid', squash:'Sky Stomp', bowling:'Bowling 3D', rocket:'RocketSlam', kapara:'Kapara'})[cut.game] ?? "Don't Fall";
}

export function keyCode({code, key}) {
  if (code) return code;
  if (key === ' ') return 'Space';
  return key.length === 1 ? 'Key' + key.toUpperCase() : key;
}

function downloadInputs(tape) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify(tape)], {type:'application/json'}));
  link.download = tape.origin ? `${tape.game}-move-${tape.origin}-${tape.keys.length}.json` : `${tape.game}-${tape.from}-${tape.to}.json`;
  link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}

export function saveMiss({game, stage:{origin, recording}}, state) {
  const tape = {game, keys:state.missed};
  if (recording) Object.assign(tape, {origin, recording});
  // A later cut has no inputs before its checkpoint. Never offer the
  // relative branch as a standalone recording starting at frame zero.
  if (!origin) {
    tape.to = tape.keys.length;
    tape.from = Math.max(0, tape.to - Math.round(2/state.dt));
  }
  downloadInputs(tape);
}

// The release clips have no separate redistribution grants. Excite a few
// damped modes instead, keeping distinct timbres for the game's clip IDs.
export function effect(audio, id, length, wood) {
  const rate = 24000, duration = Math.min(length, wood ? .25 : .65);
  const clip = audio.createBuffer(1, Math.max(1, Math.ceil(rate * duration)), rate);
  const samples = clip.getChannelData(0);
  const hz = wood ? 390 + id*44 : 220 * 2**(id/6);
  let seed = id+1;
  for (let i = 0; i < samples.length; i++) {
    const t = i / rate, u = i / samples.length;
    const phase = 2*Math.PI*hz*t * (wood ? 1 : 1 + .38*u);
    seed = (Math.imul(seed,1664525) + 1013904223) >>> 0;
    const noise = (seed / 2147483648 - 1)*Math.exp(-t*175);
    const decay = Math.exp(-u*6);
    samples[i] = wood ? .13*(noise + decay*(Math.sin(phase) + .55*Math.sin(phase*2.71))) :
      .19*decay*(Math.sin(phase) + .4*Math.sin(phase*1.5));
  }
  return clip;
}

export async function mount(data, save, restore) {
  const $ = selector => document.querySelector(selector);
  const keys = [...document.querySelectorAll('[data-bit]')];
  const masks = {KeyD:1, KeyA:2, KeyW:4, KeyS:8, ArrowRight:1, ArrowLeft:2, ArrowUp:4, ArrowDown:8};
  const held = new Map();
  for (let i = 0; i < 75; i++) {
    const star = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    star.setAttribute('href','#star');
    star.setAttribute('transform',`translate(${i*149%1440} ${i*i*17%205}) scale(${.17+i%7*.08})`);
    star.setAttribute('opacity', .25 + i%5*.13);
    $('#stars').append(star);
  }
  let canvas = $('canvas');
  const renderer = new WebGLRenderer({canvas, alpha:true, antialias:true});
  const slots = [data].flat().map(cut => ({cut, start:cut.saved ?? cut.snapshot}));
  for (const slot of slots) if (slot.cut.world || slot.cut.graphics || slot.cut.gpu || slot.cut.lighting) {
    slot.original = slot.cut.world ? await unityView(renderer, slot.cut.world, slot.cut.stage.player) :
      slot.cut.lighting ? await litView(renderer, slot.cut) :
      slot.cut.gpu ? await gpuView(slot.cut) : await capturedView(renderer, slot.cut);
    slot.draw = slot.original;
  }
  let slot, cut, game, start, racing, steering, rocket, squash, fps, movement, world, vector, mouse, running = false, then, elapsed, audio, steps;
  const nextSlot = () => slots.length > 1 && slots[(slots.indexOf(slot)+1) % slots.length];
  for (const slot of slots) if (slot.cut.stage?.mesh || slot.cut.stage?.gpu) {
    slot.remix = await worldView(renderer, slot.cut.stage);
    if (window.OfflineAudioContext) {
      const decoder = new OfflineAudioContext(2, 1, 48000);
      slot.clips = await Promise.all(slot.cut.stage.sounds.map(s =>
        decoder.decodeAudioData(Uint8Array.fromBase64(s).buffer).catch(() => null)));
    }
  }
  const voices = new Set(), loops = new Map();
  function sound(owner, index, speed, level) {
    if (!audio || !running || owner !== slot) return;
    if (cut.stage?.sounds || cut.stage?.durations) {
      slot.clips ??= [];
      const clip = cut.stage.sounds ? slot.clips[index] : slot.clips[index] ??= effect(audio, index, cut.stage.durations[index], cut.game === 'bowling');
      if (!clip) return;
      const {node} = playBuffer(audio, clip, {pitch:speed, gain:level});
      voices.add(node);
      node.onended = () => voices.delete(node);
      return;
    }
    const tone = audio.createOscillator(), gain = audio.createGain(), t = audio.currentTime;
    const pitch = [0, 0, 155, 270, 570, 680, 410, 245][index];
    tone.frequency.setValueAtTime(pitch, t);
    tone.frequency.exponentialRampToValueAtTime(index >= 4 && index <= 6 ? pitch*2 : 48, t+.19);
    gain.gain.setValueAtTime(.12,t);
    gain.gain.exponentialRampToValueAtTime(.001,t+.32);
    tone.connect(gain).connect(audio.destination); tone.start(); tone.stop(t+.33);
  }
  function estimated(game) {
    return game && (game.trim?.to ?? game.state.tick) > game.strictEnd;
  }
  function refresh() {
    const state = game.state;
    const objects = Object.values(state.entities);
    const player = objects.find(e => e.controlled || e.scripts.PlayerController || e.scripts.PlayerMovement);
    const atCut = state.tick === start.tick;
    const info = {scene:cut.game, tick:state.tick, atCut, position:player?.position, running, over:!!state.over};
    if (window.Clip) {
      // A collision can destroy the player on the last tick.
      const p = info.position;
      info.position = p ? [p.x, p.y, p.z] : [];
      info.stopped = info.over;
    }
    let hint;
    if (world) {
      info.wakes = game.wakes.value;
      info.score = state.score;
      const seconds = ((cut.ticks-state.tick)*state.dt).toFixed(1);
      $('#number').textContent = (cut.stage.counter ? `${state.score} · ` : '') + `${seconds}s`;
      const action = cut.stage.actions[4][0]?.replaceAll('_', ' ').toLowerCase();
      hint = state.over || 'Move with WASD or arrows.' + (mouse ? ' Drag to look around.' : '') +
        (action ? ` Press Space to ${action}.` : '');
      const channels = state.channels;
      for (let i = 0; i < channels.length; i += 3) {
        const index = channels[i];
        const clip = running && !game.repairing && cut.stage.loops[index] && slot.clips?.[index];
        let voice = loops.get(i);
        if (voice && voice.node.buffer !== clip) {
          voice.node.stop();
          loops.delete(i);
          voice = null;
        }
        if (!clip || !audio) continue;
        const pitch = channels[i+1], gain = 10**(channels[i+2]/20);
        if (!voice) loops.set(i, playBuffer(audio, clip, {pitch, gain, loop:true}));
        else {
          voice.node.playbackRate.value = pitch;
          voice.volume.gain.value = gain;
        }
      }
    } else if (fps) {
      info.wakes = game.wakes.value;
      info.health = state.health;
      info.score = state.score;
      info.weapon = state.pose[4];
      info.aim = [state.pose[12], state.pose[13]];
      $('#number').textContent = `${state.score} / ${cut.stage.enemies}`;
      $('#health').textContent = `${Math.max(0, state.health)} HP`;
      $('#clock').textContent = `${Math.ceil((cut.ticks-state.tick)*state.dt)}s`;
      hint = state.over || (start === cut.extra ? 'Under fire! Take out the drone ahead.' : 'Clear four drones. Drag to aim, tap to fire.');
      const walk = slot.clips?.[cut.stage.walk];
      if (audio && running && !game.repairing && !state.pose[8] && walk) {
        steps ??= playBuffer(audio, walk, {pitch:1, gain:.25, loop:true}).node;
      } else if (steps) { steps.stop(); steps = null; }
    } else if (squash) {
      info.wakes = game.wakes.value;
      info.score = state.score;
      info.spawned = state.spawned;
      info.live = objects.length;
      const seconds = Math.ceil((cut.ticks - state.tick) * state.dt);
      $('#number').textContent = `${state.score} · ${seconds}s`;
      hint = state.over || (start === cut.extra ? 'Jump now to land on the incoming bot.' : 'Jump on the red bots. Survive 30 seconds.');
    } else if (rocket) {
      const f = state.flight;
      info.wakes = game.wakes.value;
      info.altitude = Math.max(0, f[12]);
      info.speed = f[18] ? f[21] : -f[6];
      info.landing = f[18];
      $('#number').textContent = `${info.altitude.toFixed(1)} m`;
      $('#speed').textContent = `${info.speed.toFixed(1)} m/s`;
      $('#fuel').textContent = `${Math.round(f[13]*100)}%`;
      $('#phase').textContent = f[18] === 3 ? 'Failed' : f[18] === 2 ? 'Landed' : f[18] === 1 ?
        `Settling · ${f[20].toFixed(1)}s` : f[16] === 2 ? 'Brake now' : f[14] ? 'Burning' : 'Coasting';
      hint = state.over || (start === cut.extra ? 'Hold thrust now. One frame later is too late.' :
        `Hold thrust to land below ${cut.stage.speedLimit} m/s.`);
    } else if (vector || cut.stage?.keys) {
      info.wakes = game.wakes.value;
      $('#number').textContent = `${((cut.ticks-state.tick)*state.dt).toFixed(2)}s`;
      hint = state.over || (vector ? `Move with WASD or arrows.${cut.stage.button ? ' Hold Space for action.' : ''}` :
        `Steer left with ${keys[0].textContent} or ←, right with ${keys[1].textContent} or →.`);
    } else if (steering) {
      info.wakes = game.wakes.value;
      info.down = state.down ?? 0;
      $('#number').textContent = `${info.down} / 10`;
      hint = state.over || 'Tap left or right to curve the ball. Hold for more spin.';
    } else if (racing) {
      info.score = objects.find(e => e.scripts.GameData).scripts.GameData.score;
      $('#number').textContent = info.score.toFixed(0);
      hint = state.over === 'won' ? 'Course complete!' : state.over ? `Run ended at ${info.score.toFixed(0)}` :
        start === cut.extra ? 'Drift left, then tap right at the bend.' : 'Tap left or right to slip through the gaps.';
    } else if (cut.game === 'native') {
      $('#number').textContent = ((cut.ticks - state.tick) * state.dt).toFixed(2);
      info.wakes = game.wakes.value;
      hint = state.over || (start === cut.extra ? 'Two new rivals. Stay on the island!' : 'Keep the marked ball on the island.');
    } else {
      const fields = player.scripts.PlayerController;
      info.wave = state.entities[fields.spawnManager].scripts.SpawnManager.WaveNumber;
      $('#number').textContent = String(info.wave).padStart(2,'0');
      $('output').textContent = [fields.hasPowerUp && `Power · ${Math.ceil(fields.powerupTime)}s`,
        fields.hasPotion && `Giant · ${Math.ceil(fields.potionTime)}s`].filter(Boolean).join('   ');
      hint = state.over ? `You fell on wave ${info.wave}` : start === cut.extra ?
        'Grab the gold diamond to launch your rival.' : 'Knock the red balls off the platform. Stay on it.';
    }
    const trim = game.trim;
    if (atCut && !state.over && (cut.snapshot.delta || cut.stage?.origin !== undefined)) {
      hint = `Play this ${((cut.ticks-start.tick)*state.dt).toFixed(2)} s clip or watch and take control.`;
    }
    $('section').hidden = running && !game.repairing;
    $('#pause').disabled = !running;
    const inputsOnly = game.record || estimated(game);
    $('#save').disabled = !!game.repairing || !!game.busy || (inputsOnly ? !game.recording || !game.end ||
      (!!game.record && running) : !!state.over && !trim);
    const label = inputsOnly ? 'Save inputs' : trim ? 'Save clip' : 'Save moment';
    $('#save').setAttribute('aria-label', label);
    $('#save').title = (inputsOnly ? 'Save input recording' : 'Download playable HTML') + (cut.stage?.keys?.includes('m') ? '' : ' (M)');
    $('#save span').textContent = label;
    $('.actions').hidden = !!trim;
    $('#range').hidden = !trim;
    $('#play').disabled = !!game.repairing || !!game.busy;
    $('#takeover').hidden = !running || !game.watching || !!game.repairing;
    $('#miss').hidden = !state.missed || !!game.repairing;
    const guessed = state.tick > game.strictEnd;
    const notice = guessed ? {tick:game.strictEnd, estimated:true, message:'Estimated play'} : state.recovery;
    $('#recovery').hidden = !running || !!game.repairing || !notice || (!guessed && (state.tick-notice.tick)*state.dt > 2);
    $('#recovery').classList.toggle('estimated', guessed);
    if (notice) {
      info.recovery = notice;
      if ($('#recovery').textContent !== notice.message) $('#recovery').textContent = notice.message;
    }
    $('#load').hidden = !(game.load || game.learn) || !!game.end || !!game.busy || !!game.repairing;
    $('#load').textContent = game.learn ? 'Train move' : 'Load inputs';
    $('#watch').hidden = !cut.demo || start === cut.saved || !!state.over || !!game.repairing || !!game.loading ||
      (!atCut && !game.watching) || !!window.Clip;
    $('#timeline').hidden = running || !!game.repairing || !!game.busy || !game.seek || game.end === start.tick || !!window.Clip;
    if (!$('#timeline').hidden) {
      const seek = $('#seek');
      seek.min = start.tick;
      seek.max = game.end;
      seek.value = state.tick;
      $('#prev').disabled = atCut;
      $('#next').disabled = state.tick === game.end;
      $('#timeline b').textContent = `Frame ${state.tick}`;
      $('#timeline small').textContent = `${(state.tick*state.dt).toFixed(2)} s`;
      $('#trim').textContent = trim ? 'Done' : 'Trim';
      $('#trim').setAttribute('aria-pressed', !!trim);
      if (trim) {
        const percent = tick => (tick-start.tick) / (game.end-start.tick) * 100 + '%';
        seek.style.setProperty('--in', percent(trim.from));
        seek.style.setProperty('--out', percent(trim.to));
        $('#mark-in b').textContent = trim.from;
        $('#mark-out b').textContent = trim.to;
        $('#mark-in').disabled = state.tick >= trim.to;
        $('#mark-out').disabled = state.tick <= trim.from;
        // In the recorder a single build spans both timelines. Only its
        // progress handler can re-enable the button after a switch or scrub.
        if (!game.compile) $('#export-clip').disabled = !!estimated(game) && !game.recording;
        $('#export-clip').textContent = estimated(game) ? 'Save inputs' : game.compile && slots.length > 1 ?
          (slots.every(s => s.game?.trim) ? 'Build both' : 'Trim next game') :
          `${game.compile ? 'Build' : 'Save'} ${((trim.to-trim.from)*state.dt).toFixed(2)} s`;
      } else seek.removeAttribute('style');
    }
    if (game.repairing) {
      info.repairing = true;
      $('p').hidden = false;
      $('p').textContent = `New path at frame ${state.tick + 1}. Your place is saved.`;
      $('#play').textContent = `${game.repairing} · ${game.seconds}s`;
    } else if (!running) {
      const rewound = game.seek && state.tick < game.end;
      $('#play').textContent = state.over ? 'Try again' : rewound || game.watching ? 'Play from here' : atCut ? 'Play' : 'Resume';
      $('#watch').textContent = atCut ? 'Watch run' : 'Keep watching';
      // The collage already shows the objective and controls below the game.
      $('p').hidden = !!trim || (!!window.Clip && atCut && !state.over) || (!$('#timeline').hidden && !state.over);
      $('p').textContent = state.over ? hint : !atCut ? 'Paused' :
        start === cut.saved ? 'Continue from your saved moment.' : hint;
      if (notice && !trim && !state.over && (notice.paused || (state.tick-notice.tick)*state.dt <= 2)) {
        $('p').hidden = false;
        $('p').textContent = notice.message;
      }
      if (guessed || estimated(game)) {
        $('p').hidden = false;
        $('p').textContent = (state.over && !trim ? `${hint} · ` : '') +
          (estimated(game) ? `Estimated play · Save playable frames up to ${game.strictEnd}` : 'Estimated preview');
      }
      if (game.learn && (game.loading || game.loadError)) {
        if (game.loading) $('#play').textContent = 'Training move…';
        $('p').hidden = false;
        $('p').textContent = game.loadError ?? 'Checking the original inputs and rebuilding missing paths.';
      } else if (game.load && !state.over) {
        $('#play').textContent = game.loading ? 'Replaying inputs…' : game.busy ? 'Saving frame…' :
          atCut ? 'Record' : rewound ? 'Record from here' : 'Resume';
        if (atCut) {
          const paired = slots.length > 1;
          const finish = !game.compile ? 'save inputs' : !paired ? 'build a playable clip' :
            slots.some(s => s !== slot && s.game?.trim) ? 'build both games' : 'repeat in the other game';
          $('p').textContent = game.loadError ?? `Record a run. Press ${movement || rocket ? 'P' : 'Space'} to pause, then trim and ${finish}.`;
        }
      }
    }
    window.sceneState = info;
    const dpr = Math.min(devicePixelRatio, 1.6);
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!slot.draw.canvas && (canvas.width !== Math.floor(w*dpr) || canvas.height !== Math.floor(h*dpr)))
      renderer.setSize(w*dpr, h*dpr, false);
    slot.draw(state, w/h);
  }
  function mask() {
    let bits = 0;
    for (const bit of held.values()) bits |= bit;
    for (const key of keys) key.classList.toggle('down', !!(key.dataset.bit & bits));
    return bits;
  }
  function pause() {
    running = false;
    if (document.pointerLockElement) document.exitPointerLock();
    drag = null; dx = dy = 0;
    steps?.stop(); steps = null;
    for (const voice of loops.values()) voice.node.stop();
    loops.clear();
    for (const voice of voices) voice.stop();
    voices.clear();
    held.clear(); mask(); refresh();
  }
  function select(snapshot) {
    $('#export').hidePopover();
    if (game) game.dispose();
    slot.start = start = snapshot;
    slot.game = game = restore({...cut, snapshot}, sound.bind(null, slot));
    for (const button of $('#cuts').children) button.setAttribute('aria-pressed', cut[button.dataset.start] === start);
    pause();
  }
  function showView(original) {
    if (!original) slot.remix ??= vector ? colliders(renderer, cut.stage) :
      squash ? arena(renderer, cut.stage) : cut.game === 'bowling' ? bowling(renderer, cut.stage) :
      rocket ? landing(renderer, cut.stage) : (racing ? runner : view)(renderer, cut.snapshot);
    slot.draw = original ? slot.original : slot.remix;
    const next = slot.draw.canvas ?? renderer.domElement;
    if (next !== canvas) {
      next.setAttribute('aria-label', canvas.getAttribute('aria-label'));
      canvas.replaceWith(next);
      canvas = next;
    }
    canvas.onpointerdown = pointerDown;
    canvas.onpointermove = pointerMove;
    canvas.onpointerup = pointerUp;
    canvas.onlostpointercapture = e => { if (drag?.id === e.pointerId) drag = null; };
    $('main').classList.toggle('original', original && racing);
    $('main').classList.toggle('sampled', original && !!cut.lighting);
    $('#look').hidden = !slot.original || !!cut.stage?.rigid;
    if (vector) {
      const view = cut.gpu ? 'Shaders' : cut.world?.measured ? 'Primitives' : 'Meshes';
      canvas.setAttribute('aria-label', `${title(cut)} · ${original ? view : 'Physics'}`);
      $('#look').textContent = original ? 'Physics' : view;
    } else $('#look').textContent = original ? 'Remix' : cut.lighting ? 'Unity light' : 'Original';
  }
  function switchTo(next) {
    // Park the live PhysX scene, including its warm contact caches.
    $('#export').hidePopover();
    slot = next;
    ({cut, game, start} = slot);
    racing = cut.game === 'kapara';
    steering = cut.game === 'bowling' || !!cut.stage?.keys;
    rocket = cut.game === 'rocket';
    squash = cut.game === 'squash';
    fps = cut.game === 'blaster';
    world = cut.stage?.slots !== undefined;
    vector = !!cut.stage?.layout;
    movement = vector || !!cut.stage?.actions;
    mouse = fps || !!cut.stage?.firstPerson;
    showView(!!slot.original && slot.draw === slot.original);
    $('main').classList.toggle('runner', racing || steering || rocket);
    $('main').classList.toggle('rocket', rocket);
    $('#flight').hidden = !rocket;
    $('main').classList.toggle('steering', steering);
    $('main').classList.toggle('squash', movement);
    $('main').classList.toggle('blaster', fps);
    $('main').classList.toggle('world', world || vector);
    $('main').classList.toggle('mouse', mouse);
    const name = title(cut), split = rocket ? 6 : racing ? 3 : name.lastIndexOf(' ') + 1;
    const accent = document.createElement('em');
    accent.textContent = name.slice(split);
    $('h1').replaceChildren(name.slice(0, split), accent);
    document.title = $('h1').textContent + ' · Game collage';
    if (!vector) canvas.setAttribute('aria-label', rocket ? 'Rocket descending toward the pad' : world || steering ? name : fps ? 'Floating islands. Drag to aim, tap to fire.' : squash ? 'Rooftop arena' : racing ? 'Obstacle course' : 'Three-dimensional arena');
    $('.wave span').textContent = rocket ? 'ALTITUDE' : world || vector || cut.stage?.keys ? (cut.stage.counter ? 'SCORE · TIME' : 'TIME LEFT') : fps ? 'DRONES' : squash ? 'STOMPS · TIME' : steering ? 'PINS DOWN' : racing ? 'SCORE' : cut.game === 'native' ? 'SECONDS LEFT' : 'WAVE';
    $('output').hidden = racing || steering || rocket || movement;
    $('output').replaceChildren();
    $('#swap').hidden = slots.length === 1;
    const other = nextSlot();
    $('#swap span').textContent = other ? title(other.cut) : '';
    $('#swap').setAttribute('aria-label', $('#swap span').textContent);
    $('#pause').title = movement || rocket ? 'Pause (P)' : 'Pause (Space)';
    $('#retry').title = cut.stage?.keys?.includes('r') ? 'Restart' : 'Restart (R)';
    const reversed = squash || cut.stage?.reversed;
    masks.KeyA = masks.ArrowLeft = reversed ? 1 : 2;
    masks.KeyD = masks.ArrowRight = reversed ? 2 : 1;
    const action = rocket ? 'thrust' : vector ? cut.stage.button && 'action' :
      world ? cut.stage.actions[4][0] : movement && 'jump';
    masks.Space = rocket ? 4 : action ? 16 : 0;
    $('#jump button').dataset.bit = rocket ? 4 : 16;
    $('.keys div').hidden = rocket;
    masks.ShiftLeft = masks.ShiftRight = world && cut.stage.actions[5]?.length ? 32 : 0;
    masks.KeyF = fps ? 32 : 0;
    masks.KeyQ = fps ? 64 : 0;
    keys[0].dataset.bit = masks.KeyA;
    keys[1].dataset.bit = masks.KeyD;
    keys[0].textContent = cut.stage?.keys?.[reversed ? 1 : 0].toUpperCase() ?? 'A';
    keys[1].textContent = cut.stage?.keys?.[reversed ? 0 : 1].toUpperCase() ?? 'D';
    $('.keys span').textContent = movement ? 'Move' : racing || cut.stage?.keys ? 'Steer' : steering ? 'Curve' : 'Turn';
    $('#vertical').hidden = racing || steering || rocket;
    $('#vertical span').hidden = movement;
    for (const [id, name] of [['jump', action], ['shift', world && cut.stage.actions[5]?.[0]]]) {
      const group = $('#' + id);
      group.hidden = !name;
      if (!name) continue;
      const label = name[0].toUpperCase() + name.slice(1).replaceAll('_', ' ');
      const button = group.querySelector('button');
      group.querySelector('span').textContent = button.dataset.arrow = label;
      button.setAttribute('aria-label', label);
    }
    $('#combat').hidden = $('#crosshair').hidden = $('#vitals').hidden = !fps;
    $('#lock').hidden = !mouse || !canvas.requestPointerLock;
    $('#lock').title = (fps ? 'Aim with the mouse, click to fire.' : 'Look around with the mouse.') + ' Esc releases the pointer.';
    for (const [i, label] of ['left', 'right', 'back', 'forward'].entries()) {
      keys[i].setAttribute('aria-label', `${movement ? 'Move' : i < 2 ? 'Turn' : 'Roll'} ${label}`);
    }
    $('#cuts').replaceChildren();
    const clipped = cut.snapshot.delta || cut.stage?.origin !== undefined;
    $('#cuts').hidden = !save || ((steering || vector || clipped) && !cut.saved) || !!window.Clip;
    for (const [name, label] of [['snapshot', clipped ? 'Clip start' : rocket ? 'Approach' : movement || cut.stage?.keys ? 'Opening' : steering ? 'Release' : racing ? 'First gates' : cut.game === 'native' ? 'Native · Second hit' : 'First clash'],
      ['extra', rocket ? 'Last chance' : world ? 'Halfway' : fps ? 'Under fire' : squash ? 'Surrounded' : racing ? 'Slalom' : cut.game === 'native' ? 'Wave 2' : 'Power play'], ['saved', 'Saved']]) {
      if (!cut[name]) continue;
      const button = document.createElement('button');
      button.textContent = label; button.dataset.start = name;
      button.onclick = () => select(cut[name]);
      button.setAttribute('aria-pressed', cut[name] === start);
      $('#cuts').append(button);
    }
    if (game) pause(); else select(start);
  }
  function resume(watch = false) {
    if (running || game.repairing || game.busy) return;
    $('#export').hidePopover();
    game.trim = null;
    if (game.state.over) select(start);
    // Restoring the selected frame must not consume play time.
    game.materialize?.();
    if (game.state.recovery?.paused) delete game.state.recovery;
    game.watching = watch;
    if (window.AudioContext) {
      audio ??= new AudioContext();
      audio.resume();
    }
    running = true; then = performance.now(); elapsed = 0;
    refresh();
  }
  // Pointer motion belongs to exactly one physics step, even when multiple
  // frames have to be simulated between two browser paints.
  let drag, dx = 0, dy = 0;
  const delta = n => Math.max(-2048, Math.min(2047, Math.round(n))) & 4095;
  function advance() {
    if (game.repairing || game.busy) return;
    const now = performance.now();
    elapsed += Math.min(.2, (now - then)/1000); then = now;
    const bits = mask();
    while (elapsed >= game.state.dt && !game.state.over) {
      const buttons = mouse ? (bits | delta(dx) << 8 | delta(dy) << 20) >>> 0 : bits;
      dx = dy = 0;
      if (game.record) {
        // At most one round trip per paint. Inputs arriving in flight
        // are latched for the next batch, including sub-tick presses.
        const pending = game, count = Math.min(12, Math.floor(elapsed/game.state.dt));
        elapsed -= count*game.state.dt;
        pending.busy = true;
        pending.record(buttons, bits, count, game.watching && cut.demo).then(() => {
          pending.busy = false;
          if (pending !== game) return;
          if (pending.state.over || pending.state.recovery?.paused) pause(); else if (!running) refresh();
        });
        break;
      }
      const result = game.step(game.watching ? cut.demo[game.state.tick - cut.snapshot.tick] : buttons);
      elapsed -= game.state.dt;
      if (result instanceof Promise) {
        const pending = game;
        pending.repairing = document.querySelector(`meta[name=trainer][data-game="${cut.game}"]`) ? 'Rebuilding' : 'Recovering';
        pending.seconds = 0;
        const timer = setInterval(() => {
          ++pending.seconds;
          if (game === pending) refresh();
        }, 1000);
        refresh();
        result.catch(error => {
          console.error(error);
          pending.seek(pending.state.tick);
          pending.state.recovery = {paused:true, message:'Could not recover · Rewind and try another move'};
        }).finally(() => {
          clearInterval(timer);
          pending.repairing = false;
          if (pending.state.recovery?.paused) pending.watching = false;
          if (game !== pending) return;
          then = performance.now(); elapsed = 0;
          if (game.state.over || game.state.recovery?.paused) pause(); else refresh();
        });
        break;
      }
    }
  }
  // Steering taps can be shorter than one rendered frame at 100 Hz.
  function input(id, bit) {
    if (game.loading) return;
    if (running) advance();
    if (bit) {
      if (game.repairing) return;
      game.watching = false;
      resume();
      held.set(id, bit);
      if (steering || rocket || (squash && bit === 16)) game.state.pending = bit;
      if (fps || world || vector) game.state.pending |= bit;
    } else held.delete(id);
    mask();
  }
  function frame() {
    if (running && !game.repairing) {
      advance();
      if (game.state.over) pause(); else refresh();
    }
    requestAnimationFrame(frame);
  }
  $('#swap').onclick = () => switchTo(nextSlot());
  $('#look').onclick = () => {
    showView(slot.draw !== slot.original);
    refresh();
  };
  $('#play').onclick = () => resume();
  $('#watch').onclick = () => resume(true);
  $('#takeover').onclick = () => { game.watching = false; refresh(); };
  $('#lock').onclick = async () => {
    try { await canvas.requestPointerLock(); resume(); game.watching = false; }
    catch { $('#lock').hidden = true; }
  };
  document.addEventListener('pointerlockchange', () => {
    if (!document.pointerLockElement && mouse && running) pause();
  });
  function pointerDown(e) {
    if (!mouse || e.button || game.repairing) return;
    if (document.pointerLockElement) return fps && input(e.pointerId, 32);
    if (drag) return;
    canvas.setPointerCapture(e.pointerId);
    drag = {id:e.pointerId, x:e.clientX, y:e.clientY, moved:false};
  }
  function pointerMove(e) {
    if (!mouse || game.repairing) return;
    if (document.pointerLockElement) {
      dx += e.movementX; dy += e.movementY;
    } else if (drag?.id === e.pointerId) {
      const x = e.clientX - drag.x, y = e.clientY - drag.y;
      if (!drag.moved && Math.hypot(x,y) < 3) return;
      if (!drag.moved) { resume(); game.watching = false; }
      drag.moved = true;
      const speed = (fps ? cut.stage.sensitivity * Math.PI : 1000) / Math.min(canvas.clientWidth, 1000);
      dx += x*speed; dy += y*speed;
      drag.x = e.clientX; drag.y = e.clientY;
    }
  }
  function pointerUp(e) {
    if (!fps) return;
    if (drag?.id === e.pointerId && !drag.moved) input(e.pointerId, 32);
    input(e.pointerId, 0);
  }
  function seek(tick) {
    $('#export').hidePopover();
    game.seek(tick);
    refresh();
  }
  $('#seek').oninput = event => seek(event.target.valueAsNumber);
  $('#seek').onpointerup = event => event.target.blur();
  $('#prev').onclick = () => seek(game.state.tick - 1);
  $('#next').onclick = () => seek(game.state.tick + 1);
  $('#trim').onclick = () => {
    game.trim = game.trim ? null : {from:game.state.tick < game.end ? game.state.tick : start.tick, to:game.end};
    refresh();
  };
  $('#mark-in').onclick = () => { game.trim.from = game.state.tick; refresh(); };
  $('#mark-out').onclick = () => { game.trim.to = game.state.tick; refresh(); };
  $('#export-clip').onclick = () => {
    if (!game.compile) return $('#save').click();
    const next = slots.find(s => !s.game?.trim);
    if (next) return switchTo(next);
    game.compile(slots.flatMap(({game:{trim}}) => [trim.from, trim.to]));
  };
  $('#pause').onclick = pause;
  $('#retry').onclick = () => select(start);
  async function capture({cut, game, start}) {
    if (game?.trim) {
      const {from, to} = game.trim;
      return {...cut, extra:undefined, saved:undefined, ...await game.clip(from, to)};
    }
    // The second game may not have been opened yet. Snapshot its selected
    // starting point without disturbing the current view or either timeline.
    game ??= restore({...cut, snapshot:start});
    return {...cut, saved:game.freeze ? await game.freeze() : game.state};
  }
  async function download(both) {
    if ($('#save').disabled) return;
    if (estimated(game)) { pause(); return $('#recipe').click(); }
    if (game.record) return $('#recipe').click();
    $('#export').hidePopover();
    pause();
    if (both) save(await Promise.all([slot, nextSlot()].map(capture)));
    else save(await capture(slot));
  }
  $('#single').onclick = () => download(false);
  $('#pair').onclick = () => download(true);
  $('#load').onclick = () => $('#file').click();
  $('#file').onchange = async event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file || running || $('#load').hidden) return;
    const pending = game, target = slot;
    pending.busy = pending.loading = true;
    delete pending.loadError;
    refresh();
    try {
      if (pending.learn) await pending.learn(file);
      else await pending.load(file);
    } catch (error) {
      if (target.game !== pending) return;
      pending.dispose();
      target.game = restore({...target.cut, snapshot:target.start}, sound.bind(null, target));
      target.game.loadError = error.constructor === Error ? error.message : 'Could not load this input recording.';
      if (slot === target) game = target.game;
    } finally {
      pending.busy = pending.loading = false;
      if (slot === target) refresh();
    }
  };
  $('#recipe').onclick = $('#miss').onclick = async event => {
    $('#export').hidePopover();
    if (event.target === $('#miss')) return saveMiss(cut, game.state);
    const {from, to} = game.trim ?? {from:0, to:estimated(game) ? game.state.tick : game.end};
    const tape = {game:cut.game, from, to, keys:game.recording(to)};
    if (game.digest) tape.observations = await game.digest(from, to);
    downloadInputs(tape);
  };
  $('#save').onclick = () => {
    if ((slots.length === 1 && !(game.trim && game.recording)) || game.record || estimated(game) || !game.freeze || window.Clip) return download(false);
    pause();
    const other = nextSlot();
    const selection = ({game, start}) => game?.trim ? `${game.trim.from}–${game.trim.to}` : game?.state.tick ?? start.tick;
    const current = `${$('h1').textContent} · ${selection(slot)}`;
    $('#single span').textContent = game.trim ? 'Save playable clip' : 'Save this moment';
    $('#single small').textContent = current;
    $('#pair').hidden = !other;
    if (other) {
      $('#pair strong').textContent = slots.length > 2 ? 'Save this game and the next' : 'Save both games';
      const name = $('#swap span').textContent;
      const ended = other.game?.state.over && !other.game.trim;
      $('#pair').disabled = !!ended || !!other.game?.repairing || !!other.game?.busy || !!other.game?.record || !!estimated(other.game);
      $('#pair small').textContent = estimated(other.game) ? `Rewind ${name} to frame ${other.game.strictEnd} or earlier` :
        other.game?.record ? `${name} is running on desktop` : ended ? `Rewind ${name} first` :
        other.game?.repairing ? `Waiting for ${name} to rebuild` : `${current}  /  ${name} · ${selection(other)}`;
    }
    $('#recipe').hidden = !(game.trim && game.recording);
    if (!$('#recipe').hidden) $('#recipe small').textContent = `JSON for native extraction · Includes inputs from frame 0 to ${game.trim.to}`;
    $('#export').showPopover({source:$('#save')});
  };
  if (window.Clip) {
    window.saveMoment = () => $('#save').click();
    $('#save').hidden = true;
    $('#cuts').hidden = true;
  }
  for (const button of keys) {
    button.onpointerdown = event => {
      button.setPointerCapture(event.pointerId);
      input(event.pointerId, +button.dataset.bit);
    };
    button.onlostpointercapture = event => input(event.pointerId, 0);
  }
  window.addEventListener('keydown', event => {
    if (event.metaKey || event.ctrlKey || event.altKey || event.repeat) return;
    const code = keyCode(event);
    const bit = cut.stage?.keys && code.startsWith('Key') ?
      [2, 1][cut.stage.keys.indexOf(code.slice(3).toLowerCase())] : masks[code];
    if (event.target === $('#seek') && code.startsWith('Arrow')) return;
    if (code === 'Comma' && !$('#timeline').hidden) $('#prev').click();
    else if (code === 'Period' && !$('#timeline').hidden) $('#next').click();
    else if (bit && (rocket ? bit === 4 : !(racing || steering) || bit <= 2)) input(code, bit);
    else if (code === 'F1' && slots.length > 1) $('#swap').click();
    else if (code === 'Space' || ((movement || rocket) && code === 'KeyP')) running ? pause() : resume();
    else if (code === 'KeyR') select(start);
    else if (code === 'KeyM') download(false);
    else return;
    event.preventDefault();
  });
  window.addEventListener('keyup', event => input(keyCode(event), 0));
  // The collage freezes the clock on switch. Leave the game running so
  // returning to this frame doesn't require a second Play gesture.
  window.addEventListener('blur', () => {
    if (!window.Clip) return pause();
    held.clear(); mask();
  });
  window.addEventListener('resize', refresh);
  switchTo(slots[0]);
  requestAnimationFrame(frame);
  // Same solver and module as play, in a separate scene for reference checks.
  window.openCut = (snapshot = start) => {
    const test = restore({...cut, snapshot});
    if (slot.original || fps || world || vector) test.render = (w, h) => {
      if (!slot.draw.canvas) renderer.setSize(w, h, false);
      slot.draw(test.state, w/h);
      const image = canvas.toDataURL();
      refresh();
      return image;
    };
    return test;
  };
}
