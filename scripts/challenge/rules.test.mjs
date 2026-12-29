import test from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {prepareGames} from '../unity/native-play.mjs';
import {referee, replay} from './rules.mjs';

test('the failed replay branches after exactly the recorded approach', () => {
  const cut = {demo:[2, 9, 5, 10, 6]};
  const failed = replay(cut, {at:2, replay:[[1, 20], [2, 4]]});
  assert.deepEqual(failed, [2, 9, 20, 4, 4]);
  assert.deepEqual(cut.demo, [2, 9, 5, 10, 6]);
});

test('landing needs consecutive frames on the destination, including after rewind', () => {
  const goal = {type:'land', center:[-6, 2.5, 3], radius:2, tolerance:.1, hold:3};
  const judge = referee({game:'blaster', ticks:6}, {at:2, goal});
  function visit(tick, x = -6, y = 2.5, z = 3) {
    const entities = [{position:{x, y, z}}];
    return judge({tick, entities}, {0:1234568, 3:100, 10:y});
  }
  for (let i = 1; i <= 5; i++) assert.equal(visit(i), undefined);
  assert.equal(visit(6), 'won');
  visit(4, -6, 3.5); // Still airborne on the new branch.
  visit(5);
  assert.equal(visit(6), 'lost');
  visit(4, -4.5, 2.5, 4.5); // Inside the bounding box, outside the circle.
  visit(5);
  assert.equal(visit(6), 'lost');
  visit(4, -4);
  visit(5);
  assert.equal(visit(6), 'won');
});

test('a missing move or death cannot count as a win, even on the last tick', () => {
  const judge = referee({game:'native', ticks:350}, {goal:{type:'survive'}});
  assert.equal(judge({tick:349}, {3:1}), undefined);
  assert.equal(judge({tick:349}, undefined), 'missed');
  assert.equal(judge({tick:350}, {3:-1}), 'lost');
  assert.equal(judge({tick:350}, {3:1}), 'won');
});

test('strict play keeps the last good frame and the exact failed input after a rewind', async () => {
  // Write the new position before trapping. Reusing this guest, or even
  // just its live pose, would show a move the game never completed.
  const wasm = execFileSync('wat2wasm', ['-', '--output=-'], {input:`(module
    (import "host" "miss" (func $miss (param i32)))
    (memory (export "memory") 1)
    (global (export "io") i32 (i32.const 0))
    (global (export "wakes") i32 (i32.const 0))
    (global $tick (mut f32) (f32.const 35))
    (func (export "step")
      (global.set $tick (f32.add (global.get $tick) (f32.const 1)))
      (f32.store (i32.const 4) (f32.const 1234568))
      (f32.store (i32.const 8) (global.get $tick))
      (f32.store (i32.const 12) (f32.const 39))
      (f32.store (i32.const 16) (f32.const 100))
      (f32.store (i32.const 40) (f32.convert_i32_u (i32.load (i32.const 0))))
      (if (i32.and (i32.load (i32.const 0)) (i32.const 32)) (then (call $miss (i32.const 42))))))`});
  const cut = {game:'blaster', ticks:3, snapshot:{tick:0, inputs:[], dt:1/60},
    stage:{actions:[], enemies:4, frame:[1234568,35,39,100]}};
  const open = await prepareGames([cut], () => wasm, {strict:true});
  const game = open(cut, () => {});
  game.step(4);
  game.step(1);
  game.seek(1);
  assert.equal(game.step(0x80000024), undefined);
  assert.deepEqual(game.state.missed, [4, 0x80000024]);
  assert.equal(game.state.pose[9], 4);
  assert.equal(game.end, 1);
  game.step(2);
  assert.equal(game.state.tick, 2);
  assert.deepEqual(game.recording(2), [4, 2]);
});

test('pickup and drone objectives finish on the observed change, not the timeout', () => {
  const grow = referee({game:'native', ticks:350}, {goal:{type:'grow', radius:1.5}});
  const score = referee({game:'blaster', ticks:240}, {goal:{type:'score', count:2}});
  const live = {0:1234568, 3:100, 10:2};
  assert.equal(score({tick:40, score:1}, live), undefined);
  assert.equal(score({tick:41, score:2}, live), 'won');
  assert.equal(score({tick:240, score:1}, live), 'lost');
  assert.equal(grow({tick:310, entities:[{radius:.75}, {radius:2}]}, {3:1}), undefined);
  assert.equal(grow({tick:311, entities:[{radius:1.875}]}, {3:1}), 'won');
  assert.equal(grow({tick:350, entities:[{radius:.75}]}, {3:1}), 'lost');
});
