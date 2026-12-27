import {Frustum, Matrix4, Quaternion, Sphere, Vector3} from 'three';
import {openFrame} from '../native/gl.mjs';

// Keep the original projection (including the sky's different near plane)
// and replace just the rigid view. Unity's camera looks along positive Z.
function blockView({canvas, frame, camera, bodies, fields, compile}) {
  const opening = new Matrix4().fromArray(camera).scale(new Vector3(1, 1, -1));
  const draws = frame.commands.filter(c => c[0] === 'draw');
  const moving = new Map();
  const transforms = fields.map(([i, name, kind]) => {
    // A moving sky must not reuse the opening frame's clipped vertices.
    moving.set(draws[i], submit => submit(draws[i][7]));
    const values = draws[i][7][name];
    const source = new Matrix4().fromArray(values.length === 12 ? [...values,0,0,0,1] : values);
    if (kind === 'center' && values.every((x, j) => Math.abs(x-opening.elements[j]) < .00001)) kind = 'camera';
    return {values, source, kind};
  });
  const player = compile(moving);
  const parts = bodies.map(([id, local, refs]) => ({id, refs,
    local:local.length === 3 ? new Matrix4().makeScale(...local) : new Matrix4().fromArray(local)}));
  const rotation = new Quaternion(), unit = new Vector3(1,1,1), matrix = new Matrix4(), relative = new Matrix4();
  const pose = new Matrix4();
  const pair = new Float32Array(32);
  function draw({entities}) {
    const eye = entities.camera;
    pose.compose(eye.position, rotation.copy(eye.rotation), unit);
    relative.copy(pose).invert().premultiply(opening);
    for (const {values, source, kind} of transforms) {
      if (kind === 'camera') {
        pose.toArray(values);
      } else if (kind === 'eye' || kind === 'center') {
        const i = kind === 'eye' ? 0 : 12;
        values[i] = eye.position.x; values[i+1] = eye.position.y; values[i+2] = eye.position.z;
      } else {
        matrix.multiplyMatrices(source, relative);
        for (let i = 0; i < values.length; i++) values[i] = matrix.elements[i];
      }
    }
    for (const {id, local, refs} of parts) {
      const body = entities[id];
      if (body.active) {
        matrix.compose(body.position, rotation.copy(body.rotation), unit).multiply(local).toArray(pair);
        matrix.invert().toArray(pair, 16);
      } else pair.fill(0);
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
