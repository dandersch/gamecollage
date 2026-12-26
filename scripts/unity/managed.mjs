import PhysX from 'physx-js-webidl';
import {createPhysics} from './physics.mjs';
import {restore} from './runtime.mjs';
import {mount} from './play.mjs';

export async function play(data, load, save) {
  const wasmBinary = new Uint8Array(await load('shared'));
  const physics = createPhysics(await PhysX({wasmBinary, locateFile: name => name}));
  await mount(data, save, (cut, sound) => restore(cut, physics, sound));
}
