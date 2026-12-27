import {Frustum, Matrix4, Quaternion, Sphere, Vector3} from 'three';
import {openFrame} from '../native/gl.mjs';

// Unity's built-in forward renderer, with a translating follow camera.
// Preserve the desktop render targets, shaders, lighting and material inputs.
// Rebuild the visible sets (including each shadow cascade) on every render.
export async function gpuView({gpu, snapshot}) {
  const {canvas, frame, camera, batches, model, inverse, vp, compile} = await openFrame(gpu);
  const rotation = new Quaternion(), shift = new Vector3();
  const objects = new Map();
  const bindings = new Map();
  let i = 0;
  for (const cmd of frame.commands) {
    if (cmd[0] !== 'draw') continue;
    const ids = batches[i++];
    if (!ids) continue;
    const u = {...cmd[7]}, normal = new Float32Array(u[inverse].length);
    const frustum = new Frustum().setFromProjectionMatrix(new Matrix4().fromArray(u[vp]));
    const group = ids.map(id => {
      if (!objects.has(id)) objects.set(id, {bounds:new Sphere(), world:new Matrix4(), inverse:new Matrix4()});
      return objects.get(id);
    });
    bindings.set(cmd, submit => {
      for (const object of group) {
        if (!object.visible || !frustum.intersectsSphere(object.bounds)) continue;
        u[model] = object.world.elements;
        for (let j = 0; j < normal.length; j++) normal[j] = object.inverse.elements[j];
        u[inverse] = normal;
        submit(u);
      }
    });
  }
  const player = compile(bindings);
  function draw({entities}) {
    // Move the world relative to the opening eye. All camera and shadow
    // passes can then keep their original uniforms, including cascade splits.
    shift.subVectors(snapshot.entities[camera].position, entities[camera].position);
    for (const [id, object] of objects) {
      const e = entities[id];
      object.visible = e?.active;
      if (!object.visible) continue;
      const {world, bounds} = object;
      bounds.center.addVectors(e.position, shift);
      bounds.radius = .5 * Math.hypot(e.scale.x, e.scale.y, e.scale.z);
      world.compose(bounds.center, rotation.copy(e.rotation), e.scale);
      object.inverse.copy(world).invert();
    }
    player.render();
  }
  draw.canvas = canvas;
  return draw;
}
