import {Frustum, Matrix4, Quaternion, Sphere, Vector3} from 'three';
import {openFrame} from '../native/gl.mjs';

// Keep the original projection (including the sky's different near plane)
// and replace just the rigid view. Unity's camera looks along positive Z.
function blockView({canvas, frame, camera, bodies, fields, compile}) {
  const opening = new Matrix4().fromArray(camera).scale(new Vector3(1, 1, -1));
  const draws = frame.commands.filter(c => c[0] === 'draw');
  const transforms = fields.map(([i, name, kind]) => {
    const values = draws[i][7][name];
    const source = new Matrix4().fromArray(values.length === 12 ? [...values,0,0,0,1] : values);
    return {values, source, kind};
  });
  const player = compile();
  const rotation = new Quaternion(), scale = new Vector3(), matrix = new Matrix4(), relative = new Matrix4();
  const pair = new Float32Array(32);
  function draw({entities}) {
    const eye = entities.camera;
    relative.compose(eye.position, rotation.copy(eye.rotation), scale.setScalar(1)).invert().premultiply(opening);
    for (const {values, source, kind} of transforms) {
      if (kind === 'eye' || kind === 'center') {
        const i = kind === 'eye' ? 0 : 12;
        values[i] = eye.position.x; values[i+1] = eye.position.y; values[i+2] = eye.position.z;
      } else {
        matrix.multiplyMatrices(source, relative);
        for (let i = 0; i < values.length; i++) values[i] = matrix.elements[i];
      }
    }
    for (const [id, size, refs] of bodies) {
      const body = entities[id];
      matrix.compose(body.position, rotation.copy(body.rotation), scale.fromArray(size)).toArray(pair);
      matrix.invert().toArray(pair, 16);
      for (const [index, offset] of refs) player.uniformFloat(index, offset, pair);
    }
    player.render();
  }
  draw.canvas = canvas;
  return draw;
}

// Unity's built-in forward renderer, with a translating follow camera.
// Preserve the desktop render targets, shaders, lighting and material inputs.
// Rebuild the visible sets (including each shadow cascade) on every render.
export async function gpuView({gpu, snapshot}) {
  const capture = await openFrame(gpu);
  if (capture.bodies) return blockView(capture);
  const {canvas, frame, camera, batches, model, inverse, vp, compile} = capture;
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
