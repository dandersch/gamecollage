import PhysX from 'physx-js-webidl';
import {createPhysics} from './physics.mjs';
import {restore} from './runtime.mjs';
import {mount} from './play.mjs';

export async function play(data, wasmBinary, save) {
  const physics = createPhysics(await PhysX({wasmBinary, locateFile: name => name}));
  await mount(data, save, (cut, sound) => restore(cut, physics, sound));
}
